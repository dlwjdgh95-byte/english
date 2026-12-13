"""3단계 복습 기록: review apply, 이력 다시 계산, review log.

card 의 일정 열(step, due_on, last_reviewed_on, lapses, status)은 review_log 의 캐시다.
기록이 바뀐 카드는 승인 상태에서부터 기록을 (날짜, 출처) 순으로 다시 적용해 새로 쓴다.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from . import schedule as S
from .cards import ApplyResult, CardError
from .config import ReviewConfig

REVIEW_KEYS = {"card", "date", "result", "source", "note"}
DAY_KEYS = {"date", "kind", "review_minutes", "note"}
DAY_KINDS = ("full", "review_only")
ACTIVE = ("new", "learning", "graduated")


def _d(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None


def _md(d: date | str | None) -> str:
    if d is None:
        return "-"
    return (d if isinstance(d, str) else d.isoformat())[5:]


def step_label(step: int | None, cfg: ReviewConfig) -> str:
    if step is None:
        return "-"
    if step > S.n_steps(cfg):
        return "졸업"
    return f"{S.interval(cfg, step)}일"


# ---------- 상태 읽기 ----------

def state_from_row(r: sqlite3.Row) -> S.CardState:
    return S.CardState(step=r["step"], due=_d(r["due_on"]), last_reviewed=_d(r["last_reviewed_on"]),
                       lapses=r["lapses"], status=r["status"], approved_on=_d(r["approved_on"]))


def active_cards(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """승인된 카드(새 카드, 진행 중, 졸업) + 덩어리. item_kind: 출처 항목 종류 (stuck, own)."""
    return conn.execute(
        "SELECT k.*, c.text, c.kind, c.example, COALESCE(i.kind, 'stuck') AS item_kind"
        " FROM card k JOIN chunk c ON c.id = k.chunk_id"
        " LEFT JOIN stuck_item i ON i.id = c.source_item_id"
        " WHERE k.status IN ('new','learning','graduated') AND k.step IS NOT NULL"
        " ORDER BY k.id").fetchall()


def load_states(conn: sqlite3.Connection) -> list[tuple[int, S.CardState]]:
    return [(r["id"], state_from_row(r)) for r in active_cards(conn)]


def due_count(conn: sqlite3.Connection, today: date) -> int:
    return conn.execute("SELECT COUNT(*) FROM card WHERE status IN ('new','learning')"
                        " AND due_on IS NOT NULL AND due_on <= ?", (today.isoformat(),)).fetchone()[0]


def problem_cards(conn: sqlite3.Connection, cfg: ReviewConfig) -> dict[int, list[str]]:
    """승인한 카드 중 문제 카드와 그 이유 (누적 실패, 연속 힌트). 이번 승인 이후 기록만 본다."""
    out: dict[int, list[str]] = {}
    k = max(cfg.leech_hint_streak, 0)
    for r in active_cards(conn):
        recent = [x[0] for x in conn.execute(
            "SELECT result FROM review_log WHERE card_id = ? AND source = 'review' AND counted = 1"
            " AND reviewed_on >= ? ORDER BY reviewed_on DESC LIMIT ?",
            (r["id"], r["approved_on"], k))]
        reasons = S.problem_reasons(r["lapses"], recent, cfg)
        if reasons:
            out[r["id"]] = reasons
    return out


def conversation_used(conn: sqlite3.Connection) -> set[int]:
    """이번 승인 이후 잡담에서 쓴 기록(conversation)이 있는 카드."""
    return {r[0] for r in conn.execute(
        "SELECT DISTINCT l.card_id FROM review_log l JOIN card k ON k.id = l.card_id"
        " WHERE l.source = 'conversation' AND l.reviewed_on >= k.approved_on")}


# ---------- 다시 계산 ----------

def recompute_card(conn: sqlite3.Connection, card_id: int, cfg: ReviewConfig) -> None:
    """기록을 처음부터 다시 적용해 카드 일정과 기록의 계산 열을 새로 쓴다. 규칙 위반이면 CardError."""
    card = conn.execute("SELECT status, approved_on FROM card WHERE id = ?", (card_id,)).fetchone()
    if card is None or card["status"] not in ACTIVE or not card["approved_on"]:
        return
    approved = date.fromisoformat(card["approved_on"])
    # 버렸다가 다시 승인한 카드는 새 승인일 이전 기록을 일정에 쓰지 않는다
    rows = conn.execute("SELECT id, reviewed_on, source, result FROM review_log"
                        " WHERE card_id = ? AND reviewed_on >= ?",
                        (card_id, card["approved_on"])).fetchall()
    entries = {S.Entry(date.fromisoformat(r["reviewed_on"]), r["source"], r["result"]): r["id"]
               for r in rows}
    try:
        state, outs = S.replay(approved, list(entries), cfg)
    except S.ScheduleError as e:
        raise CardError(f"카드 #{card_id}: {e}") from None
    for e, o in outs:
        conn.execute(
            "UPDATE review_log SET step_before = ?, step_after = ?, scheduled_interval_d = ?,"
            " tolerance_d = ?, due_on = ?, elapsed_d = ?, late_d = ?, timing = ?, counted = ?"
            " WHERE id = ?",
            (o.step_before, o.step_after, o.scheduled_interval_d, o.tolerance_d,
             o.due_on.isoformat() if o.due_on else None, o.elapsed_d, o.late_d, o.timing,
             int(o.counted), entries[e]))
    conn.execute(
        "UPDATE card SET step = ?, due_on = ?, last_reviewed_on = ?, lapses = ?, status = ?,"
        " updated_at = datetime('now') WHERE id = ?",
        (state.step, state.due.isoformat() if state.due else None,
         state.last_reviewed.isoformat() if state.last_reviewed else None, state.lapses,
         state.status, card_id))


def recompute_all(conn: sqlite3.Connection, cfg: ReviewConfig) -> int:
    """설정을 바꾼 뒤: 승인한 모든 카드의 일정을 다시 계산한다. 하나라도 규칙에 어긋나면 저장 안 함."""
    ids = [r[0] for r in conn.execute("SELECT id FROM card WHERE status IN"
                                      " ('new','learning','graduated') ORDER BY id")]
    conn.execute("SAVEPOINT recompute")
    try:
        for cid in ids:
            recompute_card(conn, cid, cfg)
    except CardError:
        conn.execute("ROLLBACK TO recompute")
        conn.execute("RELEASE recompute")
        raise
    conn.execute("RELEASE recompute")
    conn.commit()
    return len(ids)


def start_schedule(conn: sqlite3.Connection, card_id: int, cfg: ReviewConfig) -> None:
    """승인 직후: 1단계, 다음 복습은 승인 다음 날 (승인일 이후 기록이 있으면 그것까지 반영)."""
    recompute_card(conn, card_id, cfg)


def clear_schedule(conn: sqlite3.Connection, card_id: int) -> None:
    """버린 카드: 일정 캐시를 지운다. 복습 기록은 이력으로 남긴다."""
    conn.execute("UPDATE card SET step = NULL, due_on = NULL, last_reviewed_on = NULL, lapses = 0"
                 " WHERE id = ?", (card_id,))


# ---------- review apply ----------

def _parse_day(v: Any, path: str, today: date, errors: list[str]) -> date | None:
    if v is None:
        return today
    if not isinstance(v, str):
        errors.append(f"{path}: YYYY-MM-DD 문자열이어야 합니다")
        return None
    try:
        d = date.fromisoformat(v)
    except ValueError:
        errors.append(f"{path}: 날짜 형식이 아닙니다 ({v})")
        return None
    if d > today:
        errors.append(f"{path}: 미래 날짜입니다 ({v}, 오늘 {today})")
        return None
    return d


def _unknown(d: dict, allowed: set[str], path: str, errors: list[str]) -> None:
    for k in d:
        if k not in allowed:
            errors.append(f"{path}.{k}: 알 수 없는 항목입니다")


def apply_reviews(conn: sqlite3.Connection, doc: Any, today: date, cfg: ReviewConfig,
                  dry_run: bool = False) -> ApplyResult:
    """복습 결과 문서를 한 번에 저장한다. 오류가 하나라도 있으면 아무것도 저장하지 않는다."""
    errors: list[str] = []
    lines: list[str] = []
    if not isinstance(doc, dict):
        return ApplyResult(False, errors=["문서는 JSON 객체여야 합니다"])
    _unknown(doc, {"version", "reviews", "days"}, "$", errors)
    if doc.get("version", 1) != 1:
        errors.append("$.version: 1 만 지원합니다")
    reviews = doc.get("reviews", [])
    days = doc.get("days", [])
    if not isinstance(reviews, list) or not isinstance(days, list):
        return ApplyResult(False, errors=errors + ["$.reviews 와 $.days 는 목록이어야 합니다"])

    # 1. 형식 검사
    parsed: dict[tuple[int, date, str], dict] = {}
    for i, r in enumerate(reviews):
        path = f"reviews[{i}]"
        if not isinstance(r, dict):
            errors.append(f"{path}: 객체여야 합니다")
            continue
        _unknown(r, REVIEW_KEYS, path, errors)
        cid = r.get("card")
        if not isinstance(cid, int) or isinstance(cid, bool):
            errors.append(f"{path}.card: 카드 번호(정수)가 필요합니다")
            continue
        source = r.get("source", "review")
        if source not in S.SOURCES:
            errors.append(f"{path}.source: {', '.join(S.SOURCES)} 중 하나입니다")
            continue
        result = r.get("result", "pass" if source == "conversation" else None)
        if result not in S.RESULTS:
            errors.append(f"{path}.result: pass, hint, fail 중 하나가 필요합니다")
            continue
        if source == "conversation" and result != "pass":
            errors.append(f"{path}.result: 대화에서 쓴 기록(conversation)은 pass 만 됩니다")
            continue
        note = r.get("note")
        if note is not None and not isinstance(note, str):
            errors.append(f"{path}.note: 문자열이어야 합니다")
            continue
        day = _parse_day(r.get("date"), f"{path}.date", today, errors)
        if day is None:
            continue
        card = conn.execute("SELECT status, approved_on FROM card WHERE id = ?", (cid,)).fetchone()
        if card is None:
            errors.append(f"{path}.card: 카드 #{cid} 이 없습니다")
            continue
        if card["status"] not in ACTIVE:
            what = "초안" if card["status"] == "draft" else "버린 카드"
            errors.append(f"{path}.card: 카드 #{cid} 은 {what}입니다 (승인한 카드만 복습합니다)")
            continue
        if day < date.fromisoformat(card["approved_on"]):
            errors.append(f"{path}.date: 카드 #{cid} 승인일({card['approved_on']}) 이전입니다")
            continue
        key = (cid, day, source)
        if key in parsed and parsed[key]["result"] != result:
            errors.append(f"{path}: 같은 카드·날짜·출처가 문서 안에 다른 결과로 두 번 있습니다")
            continue
        parsed[key] = {"result": result, "note": note, "has_note": "note" in r, "path": path}

    day_docs: dict[date, dict] = {}
    for i, dd in enumerate(days):
        path = f"days[{i}]"
        if not isinstance(dd, dict):
            errors.append(f"{path}: 객체여야 합니다")
            continue
        _unknown(dd, DAY_KEYS, path, errors)
        if "date" not in dd:
            errors.append(f"{path}.date: 필요합니다")
            continue
        day = _parse_day(dd["date"], f"{path}.date", today, errors)
        if day is None:
            continue
        kind = dd.get("kind")
        if kind is not None and kind not in DAY_KINDS:
            errors.append(f"{path}.kind: full 또는 review_only 입니다")
            continue
        mins = dd.get("review_minutes")
        if mins is not None and (isinstance(mins, bool) or not isinstance(mins, (int, float))
                                 or mins < 0):
            errors.append(f"{path}.review_minutes: 0 이상의 숫자여야 합니다")
            continue
        day_docs[day] = dd
    if errors:
        return ApplyResult(False, errors=errors)

    # 2. 저장과 다시 계산 (SAVEPOINT 안에서)
    conn.execute("SAVEPOINT review_apply")
    marks: dict[tuple, str] = {}
    try:
        for (cid, day, source), p in parsed.items():
            old = conn.execute("SELECT id, result, note FROM review_log WHERE card_id = ?"
                               " AND reviewed_on = ? AND source = ?",
                               (cid, day.isoformat(), source)).fetchone()
            note = p["note"] if p["has_note"] else (old["note"] if old else None)
            if old is None:
                conn.execute("INSERT INTO review_log (card_id, reviewed_on, result, source, note)"
                             " VALUES (?,?,?,?,?)", (cid, day.isoformat(), p["result"], source, note))
                marks[(cid, day, source)] = "새 기록"
            elif (old["result"], old["note"]) != (p["result"], note):
                conn.execute("UPDATE review_log SET result = ?, note = ? WHERE id = ?",
                             (p["result"], note, old["id"]))
                marks[(cid, day, source)] = "수정" if old["result"] != p["result"] else "메모 수정"
            else:
                marks[(cid, day, source)] = "변화 없음"
        for cid in sorted({k[0] for k in parsed}):
            try:
                recompute_card(conn, cid, cfg)
            except CardError as e:
                errors.append(str(e))
        day_marks = []
        for day in sorted({k[1] for k in parsed} | set(day_docs)):
            dd = day_docs.get(day, {})
            old = conn.execute("SELECT * FROM practice_day WHERE day = ?",
                               (day.isoformat(),)).fetchone()
            kind = dd.get("kind") or (old["kind"] if old else "full")
            mins = dd["review_minutes"] if "review_minutes" in dd else (
                old["review_minutes"] if old else None)
            note = dd["note"] if "note" in dd else (old["note"] if old else None)
            if old is None:
                conn.execute("INSERT INTO practice_day (day, kind, review_minutes, note)"
                             " VALUES (?,?,?,?)", (day.isoformat(), kind, mins, note))
                day_marks.append(f"세션 {day.isoformat()} ({kind}) 기록")
            elif (old["kind"], old["review_minutes"], old["note"]) != (kind, mins, note):
                conn.execute("UPDATE practice_day SET kind = ?, review_minutes = ?, note = ?"
                             " WHERE day = ?", (kind, mins, note, day.isoformat()))
                day_marks.append(f"세션 {day.isoformat()} ({kind}) 수정")
    except sqlite3.Error as e:
        errors.append(f"$: 저장 중 오류 ({e})")

    if not errors:
        for (cid, day, source), mark in sorted(marks.items(), key=lambda x: (x[0][1], x[0][0])):
            lines.append(_entry_line(conn, cid, day, source, mark, cfg))
        lines.extend(day_marks)
    if errors or dry_run:
        conn.execute("ROLLBACK TO review_apply")
        conn.execute("RELEASE review_apply")
        return ApplyResult(not errors, lines, errors)
    conn.execute("RELEASE review_apply")
    conn.commit()
    return ApplyResult(True, lines, errors)


def _entry_line(conn, cid: int, day: date, source: str, mark: str, cfg: ReviewConfig) -> str:
    r = conn.execute("SELECT l.*, c.text FROM review_log l JOIN card k ON k.id = l.card_id"
                     " JOIN chunk c ON c.id = k.chunk_id WHERE l.card_id = ? AND l.reviewed_on = ?"
                     " AND l.source = ?", (cid, day.isoformat(), source)).fetchone()
    head = (f"카드 #{cid} {_md(day)} {S.SOURCE_KO[source]} {S.RESULT_KO[r['result']]}"
            f' "{r["text"]}"')
    return f"{head}: {describe_row(r, conn, cfg)}  [{mark}]"


def describe_row(r: sqlite3.Row, conn: sqlite3.Connection, cfg: ReviewConfig) -> str:
    """기록 한 줄의 일정 변화 설명."""
    if r["timing"] is None and r["step_before"] is not None and r["step_before"] > S.n_steps(cfg):
        if r["source"] == "conversation":
            return "졸업 카드, 기록만"
        if not r["counted"]:
            return "졸업 유지 (힌트는 변화 없음)"
        if r["result"] == "pass":
            return "졸업 유지"
        return f"{step_label(r['step_after'], cfg)} 단계로 되돌림"
    if r["step_before"] is None:
        return "계산 안 됨 (승인 이전 기록)"
    timing = S.TIMING_KO[r["timing"]]
    if not r["counted"]:
        return (f"기록만, 일정 그대로 ({timing}: 경과 {r['elapsed_d']}일 <"
                f" {r['scheduled_interval_d']}일 간격의 {cfg.early_credit_ratio:g})")
    after = step_label(r["step_after"], cfg)
    n = S.n_steps(cfg)
    held = (r["result"] == "pass" and r["step_before"] == n and r["step_after"] == n)
    if r["step_after"] is not None and r["step_after"] > n:
        nxt = "졸업"
    elif held:
        nxt = f"{after} 간격 유지 (졸업 보류: 잡담에서 쓴 기록 없음)"
    else:
        nxt = f"{after} 간격"
    extra = ""
    if r["timing"] == "deviated":
        extra = f", 마지노선 {S.beyond_tolerance(r['late_d'], r['tolerance_d'])}일 초과"
    elif r["timing"] == "tolerated":
        extra = f", {r['late_d']}일 늦음"
    return (f"{step_label(r['step_before'], cfg)} → {nxt}"
            f" (경과 {r['elapsed_d']}일, {timing}{extra})")


# ---------- review log ----------

def log_rows(conn: sqlite3.Connection, card: int | None = None) -> list[sqlite3.Row]:
    where, args = ("WHERE l.card_id = ?", (card,)) if card is not None else ("", ())
    return conn.execute(
        "SELECT l.*, c.text, k.cue_ko FROM review_log l JOIN card k ON k.id = l.card_id"
        f" JOIN chunk c ON c.id = k.chunk_id {where}"
        " ORDER BY l.reviewed_on, l.card_id, l.source", args).fetchall()
