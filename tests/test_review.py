"""3단계 복습 기록: review apply, 다시 계산, 승인·버리기 연동, 마이그레이션."""

import json
import sqlite3
from datetime import date, timedelta

import pytest

from smalltalk import cards, cli, review
from smalltalk.config import Config
from smalltalk.db import connect, migrations

CFG = Config()
RC = CFG.review
D = date


def make_card(conn, text, approved_on=None, cue=None):
    """초안 카드를 바로 만들고, approved_on 이 있으면 승인한다."""
    cur = conn.execute("INSERT INTO chunk (text, norm_text, is_slot, kind, example) VALUES (?,?,0,'other',?)",
                       (text, text.lower(), text))
    cid = conn.execute("INSERT INTO card (chunk_id, cue_ko) VALUES (?, ?)",
                       (cur.lastrowid, cue or f"{text} 를 말하고 싶을 때")).lastrowid
    conn.commit()
    if approved_on:
        big = Config()  # 테스트 준비용: 하루 상한과 밀린 복습 제한을 끈다
        big.cards.max_new_per_day = 999
        big.review.max_reviews_per_session = 10**6
        cards.approve_cards(conn, [cid], approved_on, big.cards, big.review)
    return cid


def snapshot(conn):
    return [[tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")]
            for t in ("card", "review_log", "practice_day")]


def card(conn, cid):
    return conn.execute("SELECT * FROM card WHERE id = ?", (cid,)).fetchone()


def doc(*reviews, days=None):
    d = {"version": 1, "reviews": list(reviews)}
    if days is not None:
        d["days"] = days
    return d


def R(cid, day, result="pass", **kw):
    return {"card": cid, "date": day, "result": result, **kw}


@pytest.fixture
def conn(tmp_path):
    return connect(tmp_path / "a.db")


def test_approve_sets_schedule(conn):
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    c = card(conn, cid)
    assert (c["status"], c["step"], c["due_on"], c["lapses"]) == ("new", 1, "2026-12-14", 0)


def test_apply_pass_next_day(conn):
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    res = review.apply_reviews(conn, doc(R(cid, "2026-12-14")), D(2026, 12, 14), RC)
    assert res.ok, res.errors
    c = card(conn, cid)
    assert (c["status"], c["step"], c["due_on"], c["last_reviewed_on"]) == (
        "learning", 2, "2026-12-17", "2026-12-14")
    log = review.log_rows(conn, cid)[0]
    assert (log["timing"], log["elapsed_d"], log["late_d"], log["counted"]) == ("on_time", 1, 0, 1)
    assert conn.execute("SELECT kind FROM practice_day WHERE day = '2026-12-14'").fetchone()[0] == "full"
    assert "1일 → 3일 간격" in res.lines[0] and "정시" in res.lines[0]


def test_date_and_source_default(conn):
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    assert review.apply_reviews(conn, doc({"card": cid, "result": "hint"}), D(2026, 12, 14), RC).ok
    log = review.log_rows(conn, cid)[0]
    assert (log["reviewed_on"], log["source"]) == ("2026-12-14", "review")
    conv = {"card": cid, "date": "2026-12-14", "source": "conversation"}  # 결과 생략 = pass
    assert review.apply_reviews(conn, doc(conv), D(2026, 12, 14), RC).ok


def test_accept_apply_twice_is_idempotent_and_update_changes(conn):
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    d = doc(R(cid, "2026-12-14"), days=[{"date": "2026-12-14", "kind": "review_only",
                                         "review_minutes": 3}])
    assert review.apply_reviews(conn, d, D(2026, 12, 14), RC).ok
    before = snapshot(conn)
    res = review.apply_reviews(conn, d, D(2026, 12, 14), RC)
    assert res.ok and all("변화 없음" in l for l in res.lines)
    assert snapshot(conn) == before
    # 같은 키, 다른 결과 → 수정
    res = review.apply_reviews(conn, doc(R(cid, "2026-12-14", "fail")), D(2026, 12, 14), RC)
    assert res.ok and "[수정]" in res.lines[0]
    c = card(conn, cid)
    assert (c["step"], c["lapses"], c["due_on"]) == (1, 1, "2026-12-15")
    assert conn.execute("SELECT COUNT(*) FROM review_log").fetchone()[0] == 1
    # days 에 없는 값은 유지
    assert tuple(conn.execute("SELECT kind, review_minutes FROM practice_day").fetchone()) == (
        "review_only", 3)


def test_accept_out_of_order_apply_equals_in_order(tmp_path):
    entries = [R(1, "2026-12-14"), R(1, "2026-12-15", "hint"), R(1, "2026-12-16"),
               R(2, "2026-12-15", "fail"), R(2, "2026-12-16"),
               {"card": 1, "date": "2026-12-19", "source": "conversation"}, R(2, "2026-12-20")]
    today = D(2026, 12, 20)
    a = connect(tmp_path / "a.db")
    b = connect(tmp_path / "b.db")
    for c in (a, b):
        make_card(c, "went for a walk", D(2026, 12, 13))
        make_card(c, "it depends on ___", D(2026, 12, 13))
    assert review.apply_reviews(a, doc(*entries), today, RC).ok
    # 12/15 결과를 12/16 결과보다 나중에, 하나씩 거꾸로
    for e in reversed(entries):
        assert review.apply_reviews(b, doc(e), today, RC).ok
    qc = "SELECT id, status, approved_on, step, due_on, last_reviewed_on, lapses FROM card ORDER BY id"
    assert [tuple(r) for r in a.execute(qc)] == [tuple(r) for r in b.execute(qc)]
    cols = "card_id, reviewed_on, result, source, step_before, step_after, scheduled_interval_d," \
           " tolerance_d, due_on, elapsed_d, late_d, timing, counted"
    q = f"SELECT {cols} FROM review_log ORDER BY card_id, reviewed_on, source"
    assert [tuple(r) for r in a.execute(q)] == [tuple(r) for r in b.execute(q)]
    st = card(a, 1)
    assert st["step"] == 3  # pass(→3일) hint(early, 기록만) pass(12/16 경과 2 ≥ 1.5 → 7일), 대화(기록만)


@pytest.mark.parametrize("bad,msg", [
    (lambda c: doc(R(c["new"], "2026-12-15")), "미래"),
    (lambda c: doc(R(c["new"], "2026-12-12")), "승인일"),
    (lambda c: doc(R(c["draft"], "2026-12-14")), "초안"),
    (lambda c: doc(R(c["gone"], "2026-12-14")), "버린 카드"),
    (lambda c: doc(R(999, "2026-12-14")), "없습니다"),
    (lambda c: doc(R(c["new"], "2026-12-14", "great")), "result"),
    (lambda c: doc(R(c["new"], "2026-12-14", source="spot_check")), "졸업한 카드에만"),
    (lambda c: doc(R(c["new"], "2026-12-14", "fail", source="conversation")), "pass"),
    (lambda c: doc(R(c["new"], "2026-12-14", extra=1)), "알 수 없는"),
    (lambda c: {"version": 1, "reviews": [], "bogus": []}, "알 수 없는"),
    (lambda c: doc(R(c["new"], "14/12/2026")), "날짜"),
    (lambda c: doc(days=[{"date": "2026-12-14", "kind": "short"}]), "full"),
    (lambda c: doc(R(c["new"], "2026-12-14"), R(c["new"], "2026-12-14", "fail")), "두 번"),
])
def test_validation_errors_leave_db_unchanged(conn, bad, msg):
    ids = {"new": make_card(conn, "went for a walk", D(2026, 12, 13)),
           "draft": make_card(conn, "it depends on ___"),
           "gone": make_card(conn, "No way!", D(2026, 12, 13))}
    cards.discard_cards(conn, [ids["gone"]])
    good = R(ids["new"], "2026-12-14")
    before = snapshot(conn)
    d = bad(ids)
    d.setdefault("reviews", []).insert(0, good)  # 맞는 항목이 함께 있어도 하나도 저장 안 함
    res = review.apply_reviews(conn, d, D(2026, 12, 14), RC)
    assert not res.ok and any(msg in e for e in res.errors), res.errors
    assert snapshot(conn) == before


def test_rule_error_found_by_replay_rolls_back(conn):
    """졸업 뒤 날짜의 일반 복습은 다시 계산하는 중에 걸린다."""
    cid = make_card(conn, "went for a walk", D(2026, 1, 1))
    steps = [R(cid, "2026-01-02"), R(cid, "2026-01-05"), R(cid, "2026-01-12"),
             R(cid, "2026-01-26"), R(cid, "2026-02-25"),
             {"card": cid, "date": "2026-02-01", "source": "conversation"}]
    assert review.apply_reviews(conn, doc(*steps), D(2026, 3, 1), RC).ok
    assert card(conn, cid)["status"] == "graduated" and card(conn, cid)["due_on"] is None
    before = snapshot(conn)
    res = review.apply_reviews(conn, doc(R(cid, "2026-02-28")), D(2026, 3, 1), RC)
    assert not res.ok and "spot_check" in res.errors[0]
    assert snapshot(conn) == before
    res = review.apply_reviews(conn, doc(R(cid, "2026-02-28", "fail", source="spot_check")),
                               D(2026, 3, 1), RC)
    assert res.ok, res.errors
    c = card(conn, cid)
    assert (c["status"], c["step"], c["due_on"], c["lapses"]) == ("learning", 4, "2026-03-14", 1)


def test_dry_run(conn):
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    before = snapshot(conn)
    res = review.apply_reviews(conn, doc(R(cid, "2026-12-14")), D(2026, 12, 14), RC, dry_run=True)
    assert res.ok and res.lines and snapshot(conn) == before


def test_discard_approved_card_clears_schedule(conn):
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    review.apply_reviews(conn, doc(R(cid, "2026-12-14")), D(2026, 12, 14), RC)
    assert cards.discard_cards(conn, [cid]) == 1
    c = card(conn, cid)
    assert (c["status"], c["step"], c["due_on"]) == ("discarded", None, None)
    assert review.due_count(conn, D(2027, 1, 1)) == 0
    assert review.load_states(conn) == []


def test_approve_blocked_by_review_backlog(conn):
    for i in range(9):
        make_card(conn, f"chunk number {i}", D(2026, 12, 1) - timedelta(days=i))
    draft = make_card(conn, "it depends on ___")
    with pytest.raises(cards.CardError, match="한 세션 분량"):
        cards.approve_cards(conn, [draft], D(2026, 12, 14), CFG.cards, RC)
    assert card(conn, draft)["status"] == "draft"
    assert cards.remaining_new_cards(conn, D(2026, 12, 14), CFG.cards, RC) == 0


def test_migration_backfills_approved_cards(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    for v, sql in migrations():
        if v <= 2:
            raw.executescript(sql)
    raw.execute("PRAGMA user_version = 2")
    raw.execute("INSERT INTO chunk (text, norm_text, is_slot, kind, example)"
                " VALUES ('went for a walk','went for a walk',0,'other','I went for a walk.')")
    raw.execute("INSERT INTO chunk (text, norm_text, is_slot, kind, example)"
                " VALUES ('No way!','no way!',0,'reaction','No way!')")
    raw.execute("INSERT INTO card (chunk_id, cue_ko, status, approved_on) VALUES (1,'산책',"
                " 'new','2026-12-10')")
    raw.execute("INSERT INTO card (chunk_id, cue_ko) VALUES (2,'놀람')")
    raw.commit()
    raw.close()
    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
    a, b = card(conn, 1), card(conn, 2)
    assert (a["step"], a["due_on"], a["lapses"]) == (1, "2026-12-11", 0)
    assert (b["step"], b["due_on"]) == (None, None)
    connect(path)  # 다시 열어도 문제없다


def test_cli_review_and_status(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("SMALLTALK_HOME", str(tmp_path / "home"))
    conn = connect(tmp_path / "home" / "smalltalk.db")
    today = date.today()
    cid = make_card(conn, "went for a walk", today - timedelta(days=1))
    conn.close()
    assert cli.main(["status"]) == 0
    assert "오늘 복습: 1장" in capsys.readouterr().out
    f = tmp_path / "r.json"
    f.write_text(json.dumps(doc(R(cid, today.isoformat(), note="잘 나옴"))), encoding="utf-8-sig")
    assert cli.main(["review", "apply", str(f), "--dry-run"]) == 0
    assert "확인만" in capsys.readouterr().out
    assert cli.main(["review", "apply", str(f)]) == 0
    assert "적용했습니다" in capsys.readouterr().out
    assert cli.main(["review", "apply", str(f)]) == 0
    assert "변화 없음" in capsys.readouterr().out
    assert cli.main(["review", "log", "--card", str(cid)]) == 0
    out = capsys.readouterr().out
    assert "went for a walk" in out and "잘 나옴" in out
    assert cli.main(["review", "log", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["timing"] == "on_time"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(doc(R(cid, "2999-01-01"))), encoding="utf-8")
    assert cli.main(["review", "apply", str(bad)]) == 2
    assert "미래" in capsys.readouterr().out


def test_recompute_all_after_config_change(conn):
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    review.apply_reviews(conn, doc(R(cid, "2026-12-14")), D(2026, 12, 14), RC)
    other = Config().review
    other.intervals_d = [1, 2, 5, 10, 20]
    assert review.recompute_all(conn, other) == 1
    assert card(conn, cid)["due_on"] == "2026-12-16"
    assert review.log_rows(conn, cid)[0]["scheduled_interval_d"] == 1


LADDER = ["2026-01-02", "2026-01-05", "2026-01-12", "2026-01-26"]  # 30일 단계까지, 예정 2/25


def test_30day_pass_without_conversation_held_with_wording(conn):
    cid = make_card(conn, "went for a walk", D(2026, 1, 1))
    assert review.apply_reviews(conn, doc(*[R(cid, d) for d in LADDER]), D(2026, 2, 1), RC).ok
    res = review.apply_reviews(conn, doc(R(cid, "2026-02-25")), D(2026, 2, 25), RC)
    assert res.ok, res.errors
    c = card(conn, cid)
    assert (c["status"], c["step"], c["due_on"]) == ("learning", 5, "2026-03-27")
    assert "졸업 보류" in res.lines[0] and "잡담" in res.lines[0]


def test_graduation_out_of_order_apply_equals_in_order(tmp_path):
    """30일 단계 통과를 먼저 넣고, 그보다 이른 날짜의 대화 기록을 나중에 넣어도 졸업."""
    conv = {"card": 1, "date": "2026-02-05", "source": "conversation"}  # 기록만
    entries = [R(1, d) for d in LADDER] + [R(1, "2026-02-25"), conv]
    a, b = connect(tmp_path / "a.db"), connect(tmp_path / "b.db")
    for c in (a, b):
        make_card(c, "went for a walk", D(2026, 1, 1))
    assert review.apply_reviews(a, doc(*entries), D(2026, 3, 1), RC).ok
    assert review.apply_reviews(b, doc(*entries[:-1]), D(2026, 3, 1), RC).ok
    assert card(b, 1)["status"] == "learning"
    assert review.apply_reviews(b, doc(conv), D(2026, 3, 1), RC).ok
    qc = "SELECT status, step, due_on, last_reviewed_on, lapses FROM card"
    assert tuple(a.execute(qc).fetchone()) == tuple(b.execute(qc).fetchone())
    assert card(b, 1)["status"] == "graduated"
    q = "SELECT reviewed_on, source, step_before, step_after, counted FROM review_log ORDER BY 1, 2"
    assert [tuple(r) for r in a.execute(q)] == [tuple(r) for r in b.execute(q)]


def test_conversation_after_graduation_is_log_only(conn):
    cid = make_card(conn, "went for a walk", D(2026, 1, 1))
    entries = [R(cid, d) for d in LADDER] + [R(cid, "2026-02-25"),
                                             {"card": cid, "date": "2026-02-25", "source": "conversation"}]
    assert review.apply_reviews(conn, doc(*entries), D(2026, 3, 1), RC).ok
    assert card(conn, cid)["status"] == "graduated"  # 같은 날 복습 뒤 잡담 사용도 인정
    res = review.apply_reviews(conn, doc({"card": cid, "date": "2026-03-01", "source": "conversation"}),
                               D(2026, 3, 1), RC)
    assert res.ok and "졸업 카드, 기록만" in res.lines[0]
    assert card(conn, cid)["status"] == "graduated"


def test_accept_three_hints_in_a_row_marks_problem_card(conn):
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    other = make_card(conn, "No way!", D(2026, 12, 13))
    hints = [R(cid, d, "hint") for d in ("2026-12-14", "2026-12-15", "2026-12-16")]
    assert review.apply_reviews(conn, doc(*hints[:2], R(other, "2026-12-14", "hint")),
                                D(2026, 12, 16), RC).ok
    assert review.problem_cards(conn, RC) == {}
    assert review.apply_reviews(conn, doc(hints[2]), D(2026, 12, 16), RC).ok
    assert review.problem_cards(conn, RC) == {cid: ["hint_streak"]}
    # 대화 기록은 힌트 연속을 끊지 않고, 복습 통과는 끊는다
    assert review.apply_reviews(conn, doc({"card": cid, "date": "2026-12-16", "source": "conversation"}),
                                D(2026, 12, 16), RC).ok
    assert cid in review.problem_cards(conn, RC)
    assert review.apply_reviews(conn, doc(R(cid, "2026-12-17")), D(2026, 12, 17), RC).ok
    assert review.problem_cards(conn, RC) == {}


def test_problem_card_by_lapses(conn):
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    fails = [R(cid, d, "fail") for d in ("2026-12-14", "2026-12-15", "2026-12-16")]
    assert review.apply_reviews(conn, doc(*fails, R(cid, "2026-12-17")), D(2026, 12, 17), RC).ok
    assert review.problem_cards(conn, RC) == {cid: ["lapses"]}  # 통과해도 누적 실패는 남음


def test_days_only_doc_records_chat_only_session(conn):
    res = review.apply_reviews(conn, {"version": 1, "days": [{"date": "2026-12-14", "kind": "full"}]},
                               D(2026, 12, 14), RC)
    assert res.ok, res.errors
    assert [tuple(r) for r in conn.execute("SELECT day, kind FROM practice_day")] == [
        ("2026-12-14", "full")]


# ---------- sync ----------

def _home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SMALLTALK_HOME", str(home))
    return home, connect(home / "smalltalk.db")


def test_sync_without_doc_backs_up_rotates_and_exports(tmp_path, capsys, monkeypatch):
    home, conn = _home(tmp_path, monkeypatch)
    make_card(conn, "went for a walk", date.today() - timedelta(days=1))
    conn.close()
    bdir = home / "backup"
    bdir.mkdir()
    for i in range(1, 9):
        (bdir / f"smalltalk-2020-01-0{i}.db").write_bytes(b"")
    assert cli.main(["sync"]) == 0
    out = capsys.readouterr().out
    files = sorted(p.name for p in bdir.iterdir())
    assert len(files) == 7 and files[-1] == f"smalltalk-{date.today().isoformat()}.db"
    assert "smalltalk-2020-01-01.db" not in files and "smalltalk-2020-01-02.db" not in files
    b = sqlite3.connect(bdir / files[-1])
    assert b.execute("SELECT COUNT(*) FROM card").fetchone()[0] == 1
    b.close()
    full = (home / "review-plan.md").read_text(encoding="utf-8")
    compact = (home / "review-plan-compact.md").read_text(encoding="utf-8")
    assert "전체 목록" in full and "기억용 축약본" in compact
    assert str(home / "review-plan.md") in out and str(home / "review-plan-compact.md") in out
    assert cli.main(["sync"]) == 0  # 같은 날 다시: 덮어씀
    assert len(list(bdir.iterdir())) == 7


def test_sync_with_valid_doc_applies_then_exports(tmp_path, capsys, monkeypatch):
    home, conn = _home(tmp_path, monkeypatch)
    today = date.today()
    cid = make_card(conn, "went for a walk", today - timedelta(days=1))
    conn.close()
    f = tmp_path / "r.json"
    f.write_text(json.dumps(doc(R(cid, today.isoformat()))), encoding="utf-8")
    assert cli.main(["sync", str(f)]) == 0
    assert "적용했습니다" in capsys.readouterr().out
    conn = connect(home / "smalltalk.db")
    assert conn.execute("SELECT COUNT(*) FROM review_log").fetchone()[0] == 1
    assert "| 3일 |" in (home / "review-plan.md").read_text(encoding="utf-8")
    assert (home / "review-plan-compact.md").exists()
    # 백업은 적용 전 상태
    b = sqlite3.connect(home / "backup" / f"smalltalk-{today.isoformat()}.db")
    assert b.execute("SELECT COUNT(*) FROM review_log").fetchone()[0] == 0
    b.close()


def test_sync_with_invalid_doc_exits_2_without_export(tmp_path, capsys, monkeypatch):
    home, conn = _home(tmp_path, monkeypatch)
    cid = make_card(conn, "went for a walk", date.today() - timedelta(days=1))
    conn.close()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(doc(R(cid, "2999-01-01"))), encoding="utf-8")
    assert cli.main(["sync", str(bad)]) == 2
    assert "미래" in capsys.readouterr().out
    assert not (home / "review-plan.md").exists() and not (home / "review-plan-compact.md").exists()
    assert len(list((home / "backup").iterdir())) == 1
