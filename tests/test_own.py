"""설계 11장: 내가 한 말을 다듬어 카드로 넣기 ("kind": "own")."""

import json
import sqlite3
from datetime import date, timedelta

import pytest

from smalltalk import briefing, cards, cards_cli, cli, review
from smalltalk.config import Config
from smalltalk.db import connect, migrations
from test_review import R, doc

CFG = Config()
CC = CFG.cards
RC = CFG.review
DAY = date(2026, 12, 14)

WEDDING_CHUNK = {"text": "made it to ___", "kind": "sentence_frame",
                 "example": "Eventually, my dad made it to the wedding.",
                 "cue_ko": "우여곡절 끝에 결국 어딘가에 참석했다고 말할 때"}


def own_item(original="Eventually my dad came to the wedding",
             corrected="Eventually, my dad made it to the wedding.", chunks=None, **over):
    it = {"new": {"source": "chat", "kind": "own", "original_text": original,
                  "said_on": "2026-12-14"},
          "corrected_text": corrected,
          "chunks": [dict(WEDDING_CHUNK)] if chunks is None else chunks}
    it.update(over)
    return it


def own_doc(**kw):
    return {"version": 1, "items": [own_item(**kw)]}


def stuck_item_doc(i):
    t = f"went for a walk {i}"
    return {"new": {"source": "chat", "original_text": f"I go walk {i}"},
            "retry": {"gave_up": True}, "corrected_text": f"I {t}.",
            "chunks": [{"text": t, "kind": "other", "example": f"I {t}.",
                        "cue_ko": f"산책 이야기 번호 {i} 를 할 때"}]}


@pytest.fixture
def conn(tmp_path):
    return connect(tmp_path / "a.db")


def item(conn, iid):
    return conn.execute("SELECT * FROM stuck_item WHERE id = ?", (iid,)).fetchone()


# ---------- 마이그레이션 ----------

def test_migration_004_adds_kind_default_stuck(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    for v, sql in migrations():
        if v <= 3:
            raw.executescript(sql)
    raw.execute("PRAGMA user_version = 3")
    raw.execute("INSERT INTO stuck_item (source, said_on, selected_on, original_text)"
                " VALUES ('chat','2026-12-10','2026-12-10','I go walk')")
    raw.commit()
    raw.close()
    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
    assert item(conn, 1)["kind"] == "stuck"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE stuck_item SET kind = 'other' WHERE id = 1")
    connect(path)  # 다시 열어도 문제없다


# ---------- apply ----------

def test_own_without_retry_saves_correction_and_chunk(conn):
    res = cards.apply_doc(conn, own_doc(), DAY, CC)
    assert res.ok, res.errors
    assert len(res.draft_ids) == 1
    it = item(conn, 1)
    assert it["kind"] == "own" and it["status"] == "corrected"
    assert it["original_text"] == "Eventually my dad came to the wedding"
    assert it["corrected_text"] == "Eventually, my dad made it to the wedding."
    assert it["retry_text"] is None and it["retry_outcome"] is None  # 지어내지 않는다
    assert any("내 문장" in l for l in res.lines)
    ch = conn.execute("SELECT * FROM chunk").fetchone()
    assert ch["source_item_id"] == 1 and ch["example"] == WEDDING_CHUNK["example"]
    # 같은 문서를 다시 넣어도 결과가 같다
    assert cards.apply_doc(conn, own_doc(), DAY, CC).ok
    assert conn.execute("SELECT COUNT(*) FROM stuck_item").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM card").fetchone()[0] == 1


def test_own_with_retry_stores_it(conn):
    res = cards.apply_doc(conn, own_doc(retry={"text": "My dad made it to the wedding"}), DAY, CC)
    assert res.ok, res.errors
    it = item(conn, 1)
    assert (it["retry_outcome"], it["retry_text"]) == ("said", "My dad made it to the wedding")


def test_own_requires_corrected_text(conn):
    d = own_doc(chunks=[])
    del d["items"][0]["corrected_text"]
    res = cards.apply_doc(conn, d, DAY, CC)
    assert not res.ok and any("교정문" in e for e in res.errors)
    assert conn.execute("SELECT COUNT(*) FROM stuck_item").fetchone()[0] == 0


def test_own_item_can_get_chunks_later_by_number(conn):
    assert cards.apply_doc(conn, own_doc(chunks=[]), DAY, CC).ok
    it = item(conn, 1)
    assert it["status"] == "corrected"
    assert [r["id"] for r in cards.item_rows(conn)] == [1]  # 덩어리가 아직 없어 진행 중
    res = cards.apply_doc(conn, {"items": [{"item": 1, "chunks": [dict(WEDDING_CHUNK)]}]}, DAY, CC)
    assert res.ok, res.errors
    assert res.draft_ids == [1]
    assert cards.item_rows(conn) == []


def test_own_kind_rules(conn):
    # 알 수 없는 종류
    d = own_doc()
    d["items"][0]["new"]["kind"] = "mine"
    res = cards.apply_doc(conn, d, DAY, CC)
    assert not res.ok and any("kind" in e for e in res.errors)
    # 이미 있는 항목(item)에 종류를 붙일 수 없다
    res = cards.apply_doc(conn, {"items": [{"item": 1, "kind": "own"}]}, DAY, CC)
    assert not res.ok and any("new" in e and "kind" in e for e in res.errors)
    # 다시 넣을 때 종류가 바뀌면 오류
    assert cards.apply_doc(conn, own_doc(), DAY, CC).ok
    d = own_doc(retry={"gave_up": True})
    d["items"][0]["new"]["kind"] = "stuck"
    res = cards.apply_doc(conn, d, DAY, CC)
    assert not res.ok and any("종류" in e for e in res.errors)
    assert item(conn, 1)["kind"] == "own"


def test_stuck_gate_kept_for_new_chat_item(conn):
    d = own_doc()
    del d["items"][0]["new"]["kind"]  # 기본: 막힌 문장
    res = cards.apply_doc(conn, d, DAY, CC)
    assert not res.ok and any("다시 말하기 기록이 없습니다" in e for e in res.errors)


def test_own_chunk_validation_unchanged(conn):
    whole = {"text": "Eventually, my dad made it to the wedding last summer", "kind": "other",
             "example": "Eventually, my dad made it to the wedding last summer.",
             "cue_ko": "우여곡절 끝에 결국 어딘가에 참석했다고 말할 때"}
    res = cards.apply_doc(conn, own_doc(chunks=[whole]), DAY, CC)
    assert not res.ok and any("2~8단어" in e for e in res.errors)
    leak = dict(WEDDING_CHUNK, cue_ko="결국 made it 했다고 말할 때")
    assert not cards.apply_doc(conn, own_doc(chunks=[leak]), DAY, CC).ok
    bad_ex = dict(WEDDING_CHUNK, example="My dad came to the wedding.")
    assert not cards.apply_doc(conn, own_doc(chunks=[bad_ex]), DAY, CC).ok
    three = [dict(WEDDING_CHUNK, text=t, example=f"I {t}.") for t in ("made it", "came over", "got there")]
    res = cards.apply_doc(conn, own_doc(chunks=three), DAY, CC)
    assert not res.ok and any("2개까지" in e for e in res.errors)
    assert conn.execute("SELECT COUNT(*) FROM stuck_item").fetchone()[0] == 0


def test_shared_daily_limits(conn, monkeypatch):
    monkeypatch.setattr(CC, "max_new_per_day", 3)  # 상한 검사용 (기본은 5)
    items = [stuck_item_doc(i) for i in range(3)]
    items += [own_item(original=f"my dad came {i}", corrected=f"My dad made it to party {i}.",
                       chunks=[] if i else None) for i in range(2)]
    res = cards.apply_doc(conn, {"items": items}, DAY, CC)
    assert res.ok, res.errors
    # 고르기 5개 상한은 두 종류 합쳐서
    res = cards.apply_doc(conn, own_doc(original="one more", chunks=[]), DAY, CC)
    assert not res.ok and any("5개까지" in e for e in res.errors)
    assert cards.apply_doc(conn, own_doc(original="one more", chunks=[]), DAY + timedelta(days=1), CC).ok
    # 새 카드 3장 상한도 합쳐서
    drafts = [r["id"] for r in cards.card_rows(conn, "draft")]
    assert len(drafts) == 4
    with pytest.raises(cards.CardError, match="3장까지"):
        cards.approve_cards(conn, drafts, DAY, CC)


# ---------- 표시 ----------

def _mixed(conn):
    """막힌 문장 카드 2장(#1, #2) 뒤에 내 문장 카드(#3)."""
    assert cards.apply_doc(conn, {"items": [stuck_item_doc(0), stuck_item_doc(1)]}, DAY, CC).ok
    assert cards.apply_doc(conn, own_doc(), DAY, CC).ok


def test_card_rows_and_status_own_first(conn):
    _mixed(conn)
    rows = cards.card_rows(conn, "draft")
    assert [r["id"] for r in rows] == [3, 1, 2]
    assert [r["item_kind"] for r in rows] == ["own", "stuck", "stuck"]
    assert [r["id"] for r in cards.card_rows(conn, "all")] == [1, 2, 3]
    s = cards.status_summary(conn, DAY, CC, RC)
    assert s["draft_cards"] == [3, 1, 2] and s["own_draft_cards"] == [3]


def _run(conn, *argv, today=DAY):
    return cards_cli.run(cli.build_parser().parse_args(list(argv)), conn, CFG, today)


def test_cli_display(conn, capsys):
    _mixed(conn)
    assert _run(conn, "card", "list") == 0
    out = capsys.readouterr().out
    assert out.index("카드 #3") < out.index("카드 #1")
    assert "카드 #3  [sentence_frame] draft  출처 #3  내 문장" in out
    assert out.count("내 문장") == 1
    assert _run(conn, "card", "list", "--json") == 0
    js = json.loads(capsys.readouterr().out)
    assert [(c["id"], c["item_kind"], c["kind_ko"]) for c in js] == [
        (3, "own", "내 문장"), (1, "stuck", "막힌 문장"), (2, "stuck", "막힌 문장")]
    assert _run(conn, "status") == 0
    out = capsys.readouterr().out
    assert "카드 초안: #3, #1, #2" in out and "내 문장 카드 #3 을 먼저" in out
    assert cards.apply_doc(conn, own_doc(original="my dad came 2", corrected="My dad made it to dinner.",
                                         chunks=[]), DAY, CC).ok
    assert _run(conn, "stuck", "show") == 0
    out = capsys.readouterr().out
    assert "#4  [내 문장, 채팅, 2026-12-14]" in out
    assert _run(conn, "stuck", "show", "--json") == 0
    js = json.loads(capsys.readouterr().out)
    assert js[0]["kind"] == "own" and js[0]["kind_ko"] == "내 문장"


def test_status_without_own_drafts_has_no_note(conn, capsys):
    assert cards.apply_doc(conn, {"items": [stuck_item_doc(0)]}, DAY, CC).ok
    assert _run(conn, "status") == 0
    out = capsys.readouterr().out
    assert "카드 초안: #1" in out and "내 문장" not in out


# ---------- plan export, today, week ----------

def _approved_mixed(conn):
    _mixed(conn)
    cards.approve_cards(conn, [3, 1], DAY, CC, RC)


def test_plan_export_full_and_compact(conn):
    _approved_mixed(conn)
    full = briefing.plan_export(conn, DAY + timedelta(days=1), CFG, full=True)
    rows = [l for l in full.splitlines() if l.startswith("#")]
    own = [l for l in rows if l.startswith("#3 |")][0]
    stuck = [l for l in rows if l.startswith("#1 |")][0]
    assert own.endswith("| 잡담 아직, 내 문장 | Eventually, my dad made it to the wedding.")
    assert stuck.endswith("| 잡담 아직") and "내 문장" not in stuck
    assert "덩어리를 채점한 뒤 내 문장 전체를 한 번 소리 내어" in full
    compact = briefing.plan_export(conn, DAY + timedelta(days=1), CFG)
    own_c = [l for l in compact.splitlines() if l.startswith("#3 |")][0]
    assert own_c.endswith("| 잡담 아직, 내 문장")
    assert "Eventually, my dad" not in compact
    assert len(compact.encode("utf-8")) <= briefing.PLAN_MAX_BYTES


def test_plan_export_compact_size_with_many_own_cards(conn):
    big = Config()
    big.cards.max_new_per_day = big.cards.max_selected_per_day = 999
    big.review.max_reviews_per_session = 10**6
    for i in range(60):
        d = own_doc(original=f"my dad came number {i}",
                    corrected=f"Eventually, my dad made it to the very long wedding number {i}.",
                    chunks=[dict(WEDDING_CHUNK, text=f"made it to the very long ___ {i}",
                                 example=f"Eventually, my dad made it to the very long wedding {i}.")])
        res = cards.apply_doc(conn, d, DAY - timedelta(days=i % 5), big.cards)
        assert res.ok, res.errors
        cards.approve_cards(conn, res.draft_ids, DAY - timedelta(days=i % 5), big.cards, big.review)
    compact = briefing.plan_export(conn, DAY, CFG)
    assert len(compact.encode("utf-8")) <= briefing.PLAN_MAX_BYTES
    assert "내 문장" in compact and "very long wedding" not in compact


def test_today_marks_own_cards(conn):
    _approved_mixed(conn)
    t = briefing.today_data(conn, DAY + timedelta(days=1), CFG)
    by = {d["card"]: d for d in t["due"]}
    assert by[3]["own"] is True and by[3]["example"] == "Eventually, my dad made it to the wedding."
    assert by[1]["own"] is False
    text = briefing.today_text(t, CFG)
    line = [l for l in text.splitlines() if "#3 made it to ___" in l][0]
    assert "[내 문장]" in line
    assert "내 문장: Eventually, my dad made it to the wedding." in text
    assert text.count("[내 문장]") == 1


def test_week_pass_rate_by_kind(conn):
    w = briefing.week_data(conn, DAY, CFG)  # 자료 없음
    assert w["pass_by_item_kind_all_time"] == [
        {"kind": "stuck", "label": "막힌 문장", "n": 0, "pass": 0, "rate": None},
        {"kind": "own", "label": "내 문장", "n": 0, "pass": 0, "rate": None}]
    assert "카드 종류별 통과율 (전체 기간, 복습만): 막힌 문장 - (n=0), 내 문장 - (n=0)" in \
        briefing.week_text(w, CFG)
    _approved_mixed(conn)
    assert review.apply_reviews(conn, doc(R(3, "2026-12-15"), R(1, "2026-12-15", "fail"),
                                          {"card": 3, "date": "2026-12-16", "source": "conversation"}),
                                DAY + timedelta(days=2), RC).ok
    w = briefing.week_data(conn, DAY + timedelta(days=2), CFG)
    by = {k["kind"]: k for k in w["pass_by_item_kind_all_time"]}
    assert (by["own"]["n"], by["own"]["pass"], by["own"]["rate"]) == (1, 1, 1.0)  # 대화 기록은 빼고
    assert (by["stuck"]["n"], by["stuck"]["pass"]) == (1, 0)
    assert "막힌 문장 0% (n=1), 내 문장 100% (n=1)" in briefing.week_text(w, CFG)
