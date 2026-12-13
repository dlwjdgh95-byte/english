"""2단계: 막힌 문장 고르기, prompt 먼저 교정, 덩어리와 카드.

생성(교정문, 덩어리, 단서)은 대화 속 Claude 가 하고, 이 모듈은 저장과 검증만 한다.
사람 확인 두 곳(문장 고르기, 카드 승인)은 전용 함수로만 통과한다.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .chunks import KINDS, is_slot, normalize_chunk, validate_chunk, validate_cue
from .config import CardsConfig, ReviewConfig
from .report import render_utterance

ITEM_KEYS = {"item", "new", "intended_meaning_ko", "retry", "corrected_text", "note", "chunks"}
NEW_KEYS = {"source", "original_text", "said_on", "session", "kind"}
ITEM_KINDS = ("stuck", "own")  # 막힌 문장, 내 문장 (설계 11장)
KIND_KO = {"stuck": "막힌 문장", "own": "내 문장"}
RETRY_KEYS = {"text", "gave_up"}
CHUNK_KEYS = {"text", "kind", "example", "cue_ko"}
CARD_KEYS = {"card", "cue_ko", "text", "example", "kind"}


class CardError(Exception):
    """사용자에게 그대로 보여줄 오류."""


@dataclass
class ApplyResult:
    ok: bool
    lines: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    draft_ids: list[int] = field(default_factory=list)


# ---------- 조회 ----------

def latest_session(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM session WHERE kind IN ('ai','human')"
                       " ORDER BY started_at DESC, id DESC LIMIT 1").fetchone()
    return row[0] if row else None


def selected_today(conn: sqlite3.Connection, today: date) -> int:
    return conn.execute("SELECT COUNT(*) FROM stuck_item WHERE selected_on = ?"
                        " AND status != 'dropped'", (today.isoformat(),)).fetchone()[0]


def approved_today(conn: sqlite3.Connection, today: date) -> int:
    return conn.execute("SELECT COUNT(*) FROM card WHERE approved_on = ?",
                        (today.isoformat(),)).fetchone()[0]


def list_candidates(conn: sqlite3.Connection, sid: int) -> list[dict[str, Any]]:
    """막힘 후보가 있는 문장 + 이미 고른 문장. 점수 순."""
    utts = {u["id"]: u for u in conn.execute(
        "SELECT * FROM utterance WHERE session_id = ? ORDER BY idx", (sid,))}
    by_idx = {u["idx"]: u for u in utts.values()}
    events: dict[int, list] = {}
    for e in conn.execute("SELECT * FROM stuck_event WHERE session_id = ?", (sid,)):
        events.setdefault(e["utterance_id"], []).append(e)
    items = {r["utterance_id"]: r["id"] for r in conn.execute(
        "SELECT id, utterance_id FROM stuck_item WHERE session_id = ? AND status != 'dropped'",
        (sid,))}
    from .report import TYPE_LABEL

    out = []
    for uid, u in utts.items():
        evs = events.get(uid, [])
        if not evs and uid not in items:
            continue
        ko = [json.loads(e["evidence_json"]).get("ko_text") for e in evs
              if e["type"] == "code_switch"]
        prev = by_idx.get(u["idx"] - 1)
        out.append({
            "idx": u["idx"], "start_s": u["start_s"],
            "score": round(sum(e["severity"] for e in evs), 2),
            "types": sorted({TYPE_LABEL[e["type"]] for e in evs}),
            "text": u["text"],
            "rendered": render_utterance(json.loads(u["words_json"]), evs),
            "prev_text": prev["text"] if prev and prev["turn_idx"] == u["turn_idx"] else None,
            "ko_text": next((k for k in ko if k), None),
            "item_id": items.get(uid),
        })
    out.sort(key=lambda c: (-c["score"], c["start_s"]))
    return out


def item_rows(conn: sqlite3.Connection, ids: list[int] | None = None) -> list[sqlite3.Row]:
    if ids:
        q = ",".join("?" for _ in ids)
        return conn.execute(f"SELECT * FROM stuck_item WHERE id IN ({q}) ORDER BY id", ids).fetchall()
    return conn.execute(
        "SELECT i.* FROM stuck_item i WHERE i.status IN ('selected','retried')"
        " OR (i.status = 'corrected' AND NOT EXISTS (SELECT 1 FROM chunk c WHERE c.source_item_id = i.id))"
        " ORDER BY i.id").fetchall()


# ---------- 사람 확인 1: 고르기 ----------

def _sync_events(conn: sqlite3.Connection, utterance_id: int | None, status: str,
                 meaning: str | None = None, corrected: str | None = None) -> None:
    if utterance_id is None:
        return
    conn.execute("UPDATE stuck_event SET status = ?, intended_meaning_ko = COALESCE(?, intended_meaning_ko),"
                 " corrected_text = COALESCE(?, corrected_text) WHERE utterance_id = ?",
                 (status, meaning, corrected, utterance_id))


def _check_limit(conn: sqlite3.Connection, today: date, adding: int, cfg: CardsConfig) -> None:
    have = selected_today(conn, today)
    if have + adding > cfg.max_selected_per_day:
        raise CardError(f"오늘은 문장을 {cfg.max_selected_per_day}개까지 고를 수 있습니다"
                        f" (이미 {have}개, 이번에 {adding}개).")


def select_utterances(conn: sqlite3.Connection, sid: int, idxs: list[int], today: date,
                      cfg: CardsConfig) -> tuple[list[int], list[str]]:
    rows = []
    notes = []
    for idx in idxs:
        u = conn.execute("SELECT * FROM utterance WHERE session_id = ? AND idx = ?",
                         (sid, idx)).fetchone()
        if u is None:
            raise CardError(f"세션 #{sid} 에 {idx}번 문장이 없습니다.")
        existing = conn.execute("SELECT id, status FROM stuck_item WHERE utterance_id = ?",
                                (u["id"],)).fetchone()
        if existing and existing["status"] != "dropped":
            notes.append(f"[{idx}] 은 이미 골랐습니다 (#{existing['id']}).")
            continue
        rows.append((u, existing))
    _check_limit(conn, today, len(rows), cfg)
    session = conn.execute("SELECT started_at FROM session WHERE id = ?", (sid,)).fetchone()
    said_on = session["started_at"][:10]
    created = []
    with conn:
        for u, existing in rows:
            evs = conn.execute("SELECT * FROM stuck_event WHERE utterance_id = ?", (u["id"],)).fetchall()
            text = render_utterance(json.loads(u["words_json"]), evs)
            if existing:  # 버렸던 문장을 다시 고름
                conn.execute("UPDATE stuck_item SET status = 'selected', selected_on = ?,"
                             " updated_at = datetime('now') WHERE id = ?",
                             (today.isoformat(), existing["id"]))
                created.append(existing["id"])
            else:
                cur = conn.execute(
                    "INSERT INTO stuck_item (source, session_id, utterance_id, said_on, selected_on,"
                    " original_text) VALUES ('audio', ?, ?, ?, ?, ?)",
                    (sid, u["id"], said_on, today.isoformat(), text))
                created.append(cur.lastrowid)
            _sync_events(conn, u["id"], "selected")
    return created, notes


def add_item(conn: sqlite3.Connection, source: str, text: str, today: date, cfg: CardsConfig,
             said_on: str | None = None, session_id: int | None = None) -> int:
    if source not in ("chat", "manual"):
        raise CardError("source 는 chat 또는 manual 입니다.")
    if not text.strip():
        raise CardError("문장이 비어 있습니다.")
    _check_limit(conn, today, 1, cfg)
    with conn:
        cur = conn.execute(
            "INSERT INTO stuck_item (source, session_id, said_on, selected_on, original_text)"
            " VALUES (?, ?, ?, ?, ?)",
            (source, session_id, said_on or today.isoformat(), today.isoformat(), text.strip()))
    return cur.lastrowid


def drop_items(conn: sqlite3.Connection, ids: list[int]) -> int:
    n = 0
    with conn:
        for r in item_rows(conn, ids):
            conn.execute("UPDATE stuck_item SET status = 'dropped', updated_at = datetime('now')"
                         " WHERE id = ?", (r["id"],))
            _sync_events(conn, r["utterance_id"], "dismissed")
            n += 1
    return n


# ---------- apply: Claude 가 만든 교정·덩어리·단서 저장 ----------

def _unknown(d: dict, allowed: set[str], path: str, errors: list[str]) -> None:
    for k in d:
        if k not in allowed:
            errors.append(f"{path}.{k}: 알 수 없는 항목입니다" + (
                " (카드 승인은 card approve 로만 합니다)" if k == "status" else ""))


def _upsert_chunk(conn, ch: dict, item_id: int | None, path: str, errors: list[str],
                  lines: list[str], drafts: list[int], cfg: CardsConfig) -> None:
    text = (ch.get("text") or "").strip()
    kind = ch.get("kind", "")
    example = (ch.get("example") or "").strip()
    cue = (ch.get("cue_ko") or "").strip()
    errs = validate_chunk(text, kind, example, cfg.chunk_max_words)
    errs += validate_cue(cue, text) if cue else ["단서(cue_ko)가 필요합니다"]
    if errs:
        errors.extend(f"{path}: {e}" for e in errs)
        return
    key = normalize_chunk(text)
    row = conn.execute("SELECT c.id, k.id AS card_id, k.status FROM chunk c"
                       " LEFT JOIN card k ON k.chunk_id = c.id WHERE c.norm_text = ?", (key,)).fetchone()
    if row is None:
        cur = conn.execute("INSERT INTO chunk (text, norm_text, is_slot, kind, example, source_item_id)"
                           " VALUES (?,?,?,?,?,?)", (text, key, int(is_slot(text)), kind, example, item_id))
        card = conn.execute("INSERT INTO card (chunk_id, cue_ko) VALUES (?, ?)", (cur.lastrowid, cue))
        drafts.append(card.lastrowid)
        lines.append(f'  덩어리 "{text}" → 카드 초안 #{card.lastrowid}')
    elif row["status"] in ("draft", "discarded"):
        conn.execute("UPDATE chunk SET text = ?, kind = ?, example = ?, is_slot = ? WHERE id = ?",
                     (text, kind, example, int(is_slot(text)), row["id"]))
        conn.execute("UPDATE card SET cue_ko = ?, status = 'draft', updated_at = datetime('now')"
                     " WHERE id = ?", (cue, row["card_id"]))
        drafts.append(row["card_id"])
        lines.append(f'  덩어리 "{text}" → 카드 초안 #{row["card_id"]} (갱신)')
    else:
        lines.append(f'  주의: 이미 있는 덩어리 #{row["id"]} (카드 #{row["card_id"]}, {row["status"]})')


def apply_doc(conn: sqlite3.Connection, doc: Any, today: date, cfg: CardsConfig,
              dry_run: bool = False) -> ApplyResult:
    errors: list[str] = []
    lines: list[str] = []
    drafts: list[int] = []
    if not isinstance(doc, dict):
        return ApplyResult(False, errors=["문서는 JSON 객체여야 합니다"])
    _unknown(doc, {"version", "items", "cards"}, "$", errors)
    if doc.get("version", 1) != 1:
        errors.append("$.version: 1 만 지원합니다")
    conn.execute("SAVEPOINT apply")
    try:
        new_count = 0
        for i, it in enumerate(doc.get("items", [])):
            path = f"items[{i}]"
            if not isinstance(it, dict):
                errors.append(f"{path}: 객체여야 합니다")
                continue
            if "kind" in it:
                errors.append(f"{path}.kind: 종류(kind)는 new 안에만 씁니다."
                              " 이미 있는 항목의 종류는 바꿀 수 없습니다")
                it = {k: v for k, v in it.items() if k != "kind"}
            _unknown(it, ITEM_KEYS, path, errors)
            if ("item" in it) == ("new" in it):
                errors.append(f"{path}: item 또는 new 중 하나만 있어야 합니다")
                continue
            if "new" in it:
                nw = it["new"]
                _unknown(nw, NEW_KEYS, f"{path}.new", errors)
                if nw.get("source") not in ("chat", "manual"):
                    errors.append(f"{path}.new.source: chat 또는 manual 입니다")
                    continue
                if not (nw.get("original_text") or "").strip():
                    errors.append(f"{path}.new.original_text: 필요합니다")
                    continue
                kind = nw.get("kind", "stuck")
                if kind not in ITEM_KINDS:
                    errors.append(f"{path}.new.kind: stuck(막힌 문장) 또는 own(내 문장) 입니다")
                    continue
                dup = conn.execute("SELECT id, kind FROM stuck_item WHERE source = ? AND original_text = ?"
                                   " AND said_on = ?", (nw["source"], nw["original_text"].strip(),
                                                        nw.get("said_on", today.isoformat()))).fetchone()
                if dup:
                    if dup["kind"] != kind:
                        errors.append(f"{path}.new.kind: #{dup['id']} 은 이미 {KIND_KO[dup['kind']]}"
                                      f"({dup['kind']}) 항목입니다. 종류는 바꿀 수 없습니다")
                        continue
                    item_id = dup["id"]
                else:
                    new_count += 1
                    cur = conn.execute(
                        "INSERT INTO stuck_item (source, session_id, said_on, selected_on, original_text,"
                        " kind) VALUES (?,?,?,?,?,?)", (nw["source"], nw.get("session"),
                                                         nw.get("said_on", today.isoformat()),
                                                         today.isoformat(), nw["original_text"].strip(),
                                                         kind))
                    item_id = cur.lastrowid
                label = f"{nw['source']}, 내 문장" if kind == "own" else nw["source"]
                lines.append(f"#{item_id} 새 항목({label})")
            else:
                item_id = it["item"]
                lines.append(f"#{item_id}")
            row = conn.execute("SELECT * FROM stuck_item WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                errors.append(f"{path}.item: #{item_id} 항목이 없습니다")
                continue
            if row["status"] == "dropped":
                errors.append(f"{path}.item: #{item_id} 은 버린 항목입니다")
                continue
            meaning = it.get("intended_meaning_ko", row["intended_meaning_ko"])
            retry_text, outcome = row["retry_text"], row["retry_outcome"]
            if "retry" in it:
                r = it["retry"]
                _unknown(r, RETRY_KEYS, f"{path}.retry", errors)
                if r.get("gave_up"):
                    outcome, retry_text = "gave_up", (r.get("text") or None)
                elif (r.get("text") or "").strip():
                    outcome, retry_text = "said", r["text"].strip()
                else:
                    errors.append(f"{path}.retry: text 또는 gave_up 이 필요합니다")
            corrected = it.get("corrected_text", row["corrected_text"])
            own = row["kind"] == "own"
            if own and not (corrected or "").strip():
                errors.append(f"{path}.corrected_text: 내 문장(own)은 교정문(다듬은 문장)이"
                              " 필요합니다")
                continue
            if corrected and outcome is None and not own:  # 내 문장은 다시 말하기가 선택 (설계 11장)
                errors.append(f"{path}.corrected_text: 다시 말하기 기록이 없습니다."
                              " retry.text 또는 retry.gave_up 을 먼저 넣으세요.")
                continue
            chunks = it.get("chunks", [])
            if chunks and not corrected:
                errors.append(f"{path}.chunks: 교정문(corrected_text) 없이 덩어리를 만들 수 없습니다")
                continue
            if len(chunks) > cfg.max_chunks_per_item:
                errors.append(f"{path}.chunks: 문장당 덩어리는 {cfg.max_chunks_per_item}개까지입니다")
                continue
            status = "corrected" if corrected else ("retried" if outcome else row["status"])
            conn.execute(
                "UPDATE stuck_item SET intended_meaning_ko = ?, retry_text = ?, retry_outcome = ?,"
                " corrected_text = ?, note = COALESCE(?, note), status = ?, updated_at = datetime('now')"
                " WHERE id = ?", (meaning, retry_text, outcome, corrected, it.get("note"), status, item_id))
            if corrected:
                _sync_events(conn, row["utterance_id"], "resolved", meaning, corrected)
                lines[-1] += " 교정 저장"
            elif outcome:
                lines[-1] += " 다시 말하기 저장"
            for j, ch in enumerate(chunks):
                if not isinstance(ch, dict):
                    errors.append(f"{path}.chunks[{j}]: 객체여야 합니다")
                    continue
                _unknown(ch, CHUNK_KEYS, f"{path}.chunks[{j}]", errors)
                _upsert_chunk(conn, ch, item_id, f"{path}.chunks[{j}]", errors, lines, drafts, cfg)
        if new_count:
            try:
                _check_limit(conn, today, 0, cfg)
            except CardError as e:
                errors.append(f"$.items: {e}")
        for i, c in enumerate(doc.get("cards", [])):
            path = f"cards[{i}]"
            _unknown(c, CARD_KEYS, path, errors)
            row = conn.execute("SELECT k.*, c.text, c.kind, c.example, c.id AS cid FROM card k"
                               " JOIN chunk c ON c.id = k.chunk_id WHERE k.id = ?",
                               (c.get("card"),)).fetchone()
            if row is None:
                errors.append(f"{path}.card: 카드 #{c.get('card')} 이 없습니다")
                continue
            text = c.get("text", row["text"])
            kind = c.get("kind", row["kind"])
            example = c.get("example", row["example"])
            cue = c.get("cue_ko", row["cue_ko"])
            errs = validate_chunk(text, kind, example, cfg.chunk_max_words) + validate_cue(cue, text)
            if errs:
                errors.extend(f"{path}: {e}" for e in errs)
                continue
            conn.execute("UPDATE chunk SET text = ?, norm_text = ?, kind = ?, example = ?, is_slot = ?"
                         " WHERE id = ?", (text, normalize_chunk(text), kind, example,
                                           int(is_slot(text)), row["cid"]))
            conn.execute("UPDATE card SET cue_ko = ?, updated_at = datetime('now') WHERE id = ?",
                         (cue, row["id"]))
            lines.append(f"카드 #{row['id']} 수정")
    except sqlite3.IntegrityError as e:
        errors.append(f"$: 저장 중 충돌 ({e})")
    if errors or dry_run:
        conn.execute("ROLLBACK TO apply")
        conn.execute("RELEASE apply")
        return ApplyResult(not errors, lines, errors, drafts)
    conn.execute("RELEASE apply")
    conn.commit()
    return ApplyResult(True, lines, errors, drafts)


# ---------- 사람 확인 2: 카드 승인 ----------

def card_rows(conn: sqlite3.Connection, status: str = "draft") -> list[sqlite3.Row]:
    """카드와 덩어리. item_kind: 출처 항목의 종류 (출처가 없으면 stuck).

    초안은 내 문장 먼저, 그다음 번호 순 (설계 11장: 내 문장을 먼저 승인).
    """
    where = "" if status == "all" else "WHERE k.status = ?"
    args = () if status == "all" else (status,)
    order = "(COALESCE(i.kind, 'stuck') = 'own') DESC, k.id" if status == "draft" else "k.id"
    return conn.execute(
        "SELECT k.*, c.text, c.kind, c.example, c.source_item_id,"
        " COALESCE(i.kind, 'stuck') AS item_kind FROM card k"
        " JOIN chunk c ON c.id = k.chunk_id LEFT JOIN stuck_item i ON i.id = c.source_item_id"
        f" {where} ORDER BY {order}", args).fetchall()


def approve_cards(conn: sqlite3.Connection, ids: list[int], today: date,
                  cfg: CardsConfig, rcfg: ReviewConfig | None = None) -> tuple[list[int], list[str]]:
    """사람 확인 2. 승인하면 1단계, 다음 복습은 승인 다음 날 (설계 4-1)."""
    from . import review

    rcfg = rcfg or ReviewConfig()
    notes, ok = [], []
    for cid in ids:
        r = conn.execute("SELECT status FROM card WHERE id = ?", (cid,)).fetchone()
        if r is None:
            notes.append(f"카드 #{cid} 이 없습니다.")
        elif r["status"] != "draft":
            notes.append(f"카드 #{cid} 은 초안이 아닙니다 ({r['status']}).")
        else:
            ok.append(cid)
    if ok:
        due = review.due_count(conn, today)
        if due > rcfg.max_reviews_per_session:
            raise CardError(f"오늘 복습할 카드가 {due}장으로 한 세션 분량({rcfg.max_reviews_per_session}장)을"
                            " 넘어서 새 카드는 승인하지 않습니다. 밀린 복습을 먼저 줄여 주세요"
                            " (smalltalk today). 초안은 그대로 남아 있습니다.")
    have = approved_today(conn, today)
    if have + len(ok) > cfg.max_new_per_day:
        raise CardError(f"오늘은 새 카드를 {cfg.max_new_per_day}장까지 승인할 수 있습니다"
                        f" (이미 {have}장, 이번에 {len(ok)}장). 남은 초안은 내일 승인하세요.")
    with conn:
        for cid in ok:
            conn.execute("UPDATE card SET status = 'new', approved_on = ?, updated_at = datetime('now')"
                         " WHERE id = ?", (today.isoformat(), cid))
            review.start_schedule(conn, cid, rcfg)
    return ok, notes


def remaining_new_cards(conn: sqlite3.Connection, today: date, cfg: CardsConfig,
                        rcfg: ReviewConfig | None = None) -> int:
    """오늘 더 승인할 수 있는 새 카드 수 (복습이 한 세션 분량을 넘으면 0)."""
    from . import review
    from .schedule import new_card_allowance

    return new_card_allowance(review.due_count(conn, today), approved_today(conn, today),
                              cfg.max_new_per_day, rcfg or ReviewConfig())


def discard_cards(conn: sqlite3.Connection, ids: list[int]) -> int:
    """카드 버리기. 승인한 카드도 버릴 수 있고, 일정은 지운다 (복습 기록은 이력으로 남음)."""
    from . import review

    q = ",".join("?" for _ in ids)
    with conn:
        targets = [r["id"] for r in conn.execute(
            f"SELECT id FROM card WHERE id IN ({q}) AND status != 'discarded'", ids)]
        for cid in targets:
            conn.execute("UPDATE card SET status = 'discarded', updated_at = datetime('now')"
                         " WHERE id = ?", (cid,))
            review.clear_schedule(conn, cid)
    return len(targets)


def edit_card(conn: sqlite3.Connection, cid: int, cfg: CardsConfig, text: str | None = None,
              example: str | None = None, kind: str | None = None) -> None:
    res = apply_doc(conn, {"cards": [{k: v for k, v in
                                      {"card": cid, "text": text, "example": example,
                                       "kind": kind}.items() if v is not None}]},
                    date.today(), cfg)
    if not res.ok:
        raise CardError("\n".join(res.errors))


# ---------- 내보내기와 현황 ----------

def export_rows(conn: sqlite3.Connection, today: date, days: int, limit: int) -> list[sqlite3.Row]:
    since = (today - timedelta(days=days)).isoformat()
    return conn.execute(
        "SELECT k.id, k.cue_ko, k.approved_on, k.status, c.text, c.kind, c.example FROM card k"
        " JOIN chunk c ON c.id = k.chunk_id WHERE k.status NOT IN ('draft','discarded')"
        " AND k.approved_on >= ? ORDER BY k.approved_on DESC, k.id DESC LIMIT ?",
        (since, limit)).fetchall()


def export_memory(rows: list[sqlite3.Row], today: date) -> str:
    lines = ["<!-- smalltalk:chunks:start -->",
             f"## 최근 승인된 덩어리 (smalltalk 도구에서 내보냄, {today.isoformat()}, {len(rows)}개)",
             "이 구간은 도구 출력으로 통째로 바꿉니다. 손으로 고치지 않습니다."]
    for r in rows:
        ex = "" if r["example"].strip() == r["text"].strip() else f" | 예: {r['example']}"
        lines.append(f"- {r['text']} | {r['cue_ko']}{ex} ({r['approved_on'][5:]})")
    lines.append("<!-- smalltalk:chunks:end -->")
    return "\n".join(lines)


def status_summary(conn: sqlite3.Connection, today: date, cfg: CardsConfig,
                   rcfg: ReviewConfig | None = None) -> dict[str, Any]:
    from . import review

    unpicked = conn.execute(
        "SELECT s.id, s.started_at, COUNT(e.id) AS n FROM session s"
        " JOIN stuck_event e ON e.session_id = s.id"
        " WHERE s.kind IN ('ai','human') AND NOT EXISTS"
        " (SELECT 1 FROM stuck_item i WHERE i.session_id = s.id)"
        " GROUP BY s.id ORDER BY s.started_at").fetchall()
    drafts = card_rows(conn, "draft")
    return {
        "today": today.isoformat(),
        "unpicked_sessions": [dict(r) for r in unpicked],
        "open_items": [r["id"] for r in item_rows(conn)],
        "draft_cards": [r["id"] for r in drafts],
        "own_draft_cards": [r["id"] for r in drafts if r["item_kind"] == "own"],
        "remaining_select": cfg.max_selected_per_day - selected_today(conn, today),
        "remaining_new_cards": remaining_new_cards(conn, today, cfg, rcfg),
        "due_reviews": review.due_count(conn, today),
    }


__all__ = ["KINDS", "CardError", "apply_doc", "approve_cards", "select_utterances"]
