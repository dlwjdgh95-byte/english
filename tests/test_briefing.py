"""today, plan export, week."""

import json
from datetime import date, timedelta

from smalltalk import briefing, cli, review
from smalltalk.config import Config
from smalltalk.db import connect
from test_review import R, doc, make_card

CFG = Config()
RC = CFG.review
D = date


def test_empty_db_today_plan_week(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("SMALLTALK_HOME", str(tmp_path / "home"))
    conn = connect(tmp_path / "a.db")
    t = briefing.today_data(conn, D(2026, 12, 14), CFG)
    assert t["due_total"] == 0 and t["deadline"] is None and t["new_card_allowance"] == 5
    text = briefing.today_text(t, CFG)
    assert "아직 세션 기록이 없습니다" in text and "승인한 카드가 없습니다" in text
    plan = briefing.plan_export(conn, D(2026, 12, 14), CFG)
    assert plan.startswith(briefing.PLAN_START) and plan.endswith(briefing.PLAN_END)
    assert "예정된 카드가 없습니다" in plan
    w = briefing.week_data(conn, D(2026, 12, 14), CFG)
    assert w["session_days"] == 0 and len(w["missed_days"]) == 7 and w["on_time_rate"] is None
    assert "졸업 카드 없음" in briefing.week_text(w, CFG)
    for cmd in (["today"], ["today", "--json"], ["plan", "export"], ["week"], ["week", "--json"],
                ["review", "log"]):
        assert cli.main(cmd) == 0
    capsys.readouterr()
    assert cli.main(["today", "--date", "12/14"]) == 2


def test_today_briefing_deviation_cause_and_deadline(tmp_path):
    conn = connect(tmp_path / "a.db")
    walk = make_card(conn, "went for a walk", D(2026, 12, 13))
    dep = make_card(conn, "it depends on ___", D(2026, 12, 13))
    later = make_card(conn, "No way!", D(2026, 12, 15))
    assert review.apply_reviews(conn, doc(R(walk, "2026-12-14"), R(dep, "2026-12-14", "fail"),
                                          R(dep, "2026-12-15")), D(2026, 12, 15), RC).ok
    # walk: 3일, 예정 12/17. dep: 12/15 통과 → 3일, 예정 12/18. later: 1일, 예정 12/16
    t = briefing.today_data(conn, D(2026, 12, 19), CFG)
    assert t["last_session"] == "2026-12-15" and t["days_since"] == 4
    assert t["missed_days"] == ["2026-12-16", "2026-12-17", "2026-12-18"]
    by = {d["card"]: d for d in t["due"]}
    assert by[later]["timing"] == "deviated" and by[later]["beyond_d"] == 2
    assert by[later]["missed_days"] == ["2026-12-16", "2026-12-17", "2026-12-18"]
    assert by[walk]["timing"] == "tolerated" and by[walk]["late_d"] == 2
    assert by[dep]["timing"] == "tolerated" and by[dep]["elapsed_d"] == 4
    assert t["due_counts"] == {"on_time": 0, "tolerated": 2, "deviated": 1}
    assert t["selected"][0] == later  # 상대 지연 3/1 이 가장 큼
    assert t["use_in_chat"][0] in ("went for a walk", "it depends on ___")
    assert t["deadline"] is None  # 오늘 모두 복습하면 남는 카드 없음
    text = briefing.today_text(t, CFG)
    assert "이탈 1" in text and "원인: 12-16, 12-17, 12-18 세션 없음" in text
    assert "계획 1일 간격, 실제 경과 4일" in text
    # 오늘 복습 전 기준: 내일(12/16) 시점에서 마지노선
    t2 = briefing.today_data(conn, D(2026, 12, 15), CFG)
    assert t2["deadline"] == {"date": "2026-12-17", "count": 1, "cards": [later]}
    assert "마지노선은 12-17입니다. 이날을 넘기면 1장이 이탈합니다" in briefing.today_text(t2, CFG)


def test_today_selection_cap_and_new_card_throttle(tmp_path):
    conn = connect(tmp_path / "a.db")
    for i in range(11):
        make_card(conn, f"chunk number {i}", D(2026, 12, 1) + timedelta(days=i % 4))
    t = briefing.today_data(conn, D(2026, 12, 10), CFG)
    assert t["due_total"] == 11 and len(t["selected"]) == 8 and len(t["carried_over"]) == 3
    assert t["new_card_allowance"] == 0 and t["new_card_blocked_by_backlog"]
    lates = {d["card"]: d["late_d"] for d in t["due"]}
    assert min(lates[c] for c in t["selected"]) >= max(lates[c] for c in t["carried_over"])
    assert len(t["use_in_chat"]) == 3
    text = briefing.today_text(t, CFG)
    assert "3장은 다음 세션으로 미룹니다" in text and "오늘 0장까지" in text
    assert text.count("[미룸]") == 3


ROW_PREFIX = tuple(f"#{i}" for i in range(1, 10))


def plan_rows(plan):
    return [l for l in plan.splitlines() if l.startswith(ROW_PREFIX)]


def many_cards(conn, n=80):
    long_cue = "아주 긴 한국어 상황 설명이 붙은 단서로 계획 블록 크기를 시험하는 문장입니다 " * 3
    for i in range(n):
        make_card(conn, f"a fairly long chunk of words number {i}", D(2026, 12, 1) + timedelta(days=i % 10),
                  cue=long_cue + str(i))
    return long_cue


def test_plan_export_compact_under_4kb_states_complete_through_date(tmp_path):
    conn = connect(tmp_path / "a.db")
    many_cards(conn)
    today = D(2026, 12, 12)
    plan = briefing.plan_export(conn, today, CFG)
    assert len(plan.encode("utf-8")) <= briefing.PLAN_MAX_BYTES
    assert plan.startswith(briefing.PLAN_START) and plan.endswith(briefing.PLAN_END)
    assert "기억용 축약본" in plan and "14일 예정 수" in plan and "규칙: 간격 1·3·7·14·30일" in plan
    rows = plan_rows(plan)
    assert 0 < len(rows) <= RC.plan_max_rows
    dues = [l.split(" | ")[5] for l in rows]
    assert dues == sorted(dues)  # 예정일 순
    line = [l for l in plan.splitlines() if l.startswith("이 목록은 ")][0]
    # 크기 한도로 잘렸으면: 적힌 날짜까지 예정인 카드는 빠짐없이 들어 있다
    through = line.split("이 목록은 ", 1)[1].split(" 예정분까지", 1)[0]
    shown = {int(l.split(" | ")[0][1:]) for l in rows}
    want = {r[0] for r in conn.execute("SELECT id FROM card WHERE due_on <= ?", (f"2026-{through}",))}
    assert want <= shown
    dropped = 80 - len(rows)
    assert f"그 뒤 예정 {dropped}장은 생략" in line
    horizon_n = conn.execute("SELECT COUNT(*) FROM card WHERE due_on <= '2026-12-19'").fetchone()[0]
    assert f"크기 한도로 뺀 카드 {horizon_n - len(rows)}장" in line and horizon_n > len(rows)
    # 행 수 상한만으로 자르는 경우
    small = Config()
    small.review.plan_max_rows = 2
    assert len(plan_rows(briefing.plan_export(conn, today, small))) == 2


def test_plan_export_full_lists_every_active_card_untruncated(tmp_path):
    conn = connect(tmp_path / "a.db")
    long_cue = many_cards(conn)
    grad = make_card(conn, "graduated chunk", D(2026, 1, 1))
    conn.execute("UPDATE card SET status = 'graduated', step = 6, due_on = NULL WHERE id = ?", (grad,))
    conn.commit()
    plan = briefing.plan_export(conn, D(2026, 12, 12), CFG, full=True)
    assert len(plan.encode("utf-8")) > briefing.PLAN_MAX_BYTES  # 크기 한도 없음
    assert "전체 목록" in plan and "파일 review-plan.md 용" in plan and "생략" not in plan
    rows = plan_rows(plan)
    assert len(rows) == 80
    keys = [(l.split(" | ")[5], int(l.split(" | ")[0][1:])) for l in rows]
    assert keys == sorted(keys)  # 예정일, 번호 순
    assert f"| {long_cue}0 |" in plan  # 단서를 자르지 않음
    assert "graduated chunk" not in plan and "졸업 1장" in plan


def test_plan_export_rules_digest_and_markers(tmp_path):
    conn = connect(tmp_path / "a.db")
    walk = make_card(conn, "went for a walk", D(2026, 12, 13), cue="어제 공원에서 산책했다고 말할 때")
    far = make_card(conn, "No way!", D(2026, 12, 13))
    used = make_card(conn, "it depends on ___", D(2026, 12, 13))
    review.apply_reviews(conn, doc(R(walk, "2026-12-14"), R(far, "2026-12-14"), R(far, "2026-12-17"),
                                   R(used, "2026-12-14"),
                                   {"card": used, "date": "2026-12-15", "source": "conversation"}),
                         D(2026, 12, 17), RC)
    for full in (False, True):
        plan = briefing.plan_export(conn, D(2026, 12, 17), CFG, full=full)
        for want in ("한국 시간(KST)", "언제나 한 칸", "잡담에서 쓴 기록이 있어야", "도구 계산이 손 계산보다 우선",
                     "날짜 | #카드번호 | 통과·힌트·실패 | 복습·대화", "잡담 아직 = 잡담에서 아직 안 씀",
                     "문제 카드", "14일 예정 수"):
            assert want in plan, (full, want)
        assert ("#1 | went for a walk | 어제 공원에서 산책했다고 말할 때 | 3일 | 12-14 | 12-17 | 12-19"
                " | 잡담 아직") in plan
        assert "#3 | it depends on ___ |" in plan and "| 3일 | 12-14 | 12-17 | 12-19 | -" in plan
    compact = briefing.plan_export(conn, D(2026, 12, 10), CFG)  # 7일 뒤 12/17 까지
    assert "#2 |" not in compact  # 12/24 예정은 밖
    assert "이 목록은 12-17 예정분까지입니다. 그 뒤 예정 1장은 생략" in compact
    assert "크기 한도로 뺀 카드 0장" in compact
    assert "#2 | No way!" in briefing.plan_export(conn, D(2026, 12, 10), CFG, full=True)
    assert ("이 목록은 12-24 예정분까지이고, 그 뒤 예정 카드는 없습니다 (크기 한도로 뺀 카드 0장)"
            in briefing.plan_export(conn, D(2026, 12, 17), CFG))


def _log(conn, cid, day, result, step, timing, elapsed, source="review", counted=1):
    conn.execute("INSERT INTO review_log (card_id, reviewed_on, result, source, step_before,"
                 " step_after, scheduled_interval_d, tolerance_d, elapsed_d, timing, counted)"
                 " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (cid, day, result, source, step, step, RC.intervals_d[step - 1],
                  RC.tolerance_d[step - 1], elapsed, timing, counted))


def test_week_report(tmp_path):
    conn = connect(tmp_path / "a.db")
    ids = [make_card(conn, f"chunk number {i}", D(2026, 10, 1)) for i in range(4)]
    end = D(2026, 12, 20)  # 일요일
    # 7일 단계 정시 10건 중 6건 통과 → 줄이기 제안. 1일 단계 20건 모두 통과 → 늘리기 제안.
    day = D(2026, 10, 2)
    for i in range(10):
        _log(conn, ids[0], (day + timedelta(days=i)).isoformat(), "pass" if i < 6 else "fail", 3,
             "on_time", 7)
    for i in range(20):
        _log(conn, ids[1], (day + timedelta(days=i)).isoformat(), "pass", 1, "tolerated", 2)
    _log(conn, ids[2], "2026-12-15", "pass", 2, "deviated", 9)
    _log(conn, ids[2], "2026-12-17", "fail", 2, "on_time", 3)
    _log(conn, ids[3], "2026-12-17", "pass", 2, "early", 1, counted=0)
    conn.execute("INSERT INTO practice_day (day, kind, review_minutes) VALUES"
                 " ('2026-12-15','full',3), ('2026-12-17','review_only',2)")
    conn.execute("UPDATE card SET lapses = 3 WHERE id = ?", (ids[2],))
    conn.execute("UPDATE card SET status = 'graduated', step = 6, due_on = NULL WHERE id IN (?, ?)",
                 (ids[0], ids[1]))
    conn.commit()
    w = briefing.week_data(conn, end, CFG)
    assert w["session_days"] == 2 and "2026-12-16" in w["missed_days"]
    assert w["reviews_counted"] == 2 and w["on_time_rate"] == 0.5
    assert w["deviated_cards"] == [ids[2]]
    step2 = w["pass_by_step"][1]
    assert step2["on_schedule"] == {"n": 1, "pass": 0, "rate": 0.0}
    assert step2["deviated"] == {"n": 1, "pass": 1, "rate": 1.0}
    kinds = {s["interval_d"]: (s["kind"], s["new_interval_d"]) for s in w["suggestions"]}
    assert kinds[7] == ("shorten", 5) and kinds[1] == ("lengthen", 2)
    assert kinds[14][0] == "insufficient"
    assert [(l["card"], l["reasons"]) for l in w["problem_cards"]] == [(ids[2], ["lapses"])]
    assert w["spot_check"]["card"] in (ids[0], ids[1])
    assert briefing.week_data(conn, end, CFG)["spot_check"] == w["spot_check"]  # 결정적
    assert w["review_minutes_total"] == 5
    buckets = {b["bucket"]: b for b in w["pass_by_elapsed_all_time"]}
    assert buckets["4-7"]["n"] == 10 and buckets["8-14"]["n"] == 1
    text = briefing.week_text(w, CFG)
    assert "7일 → 5일로 줄이기를 제안합니다" in text and "1일 → 2일로 늘리기를" in text
    assert "세션 2/7일" in text and "4. 문제 카드" in text and "누적 실패 3회" in text


def test_week_overload_and_new_cards(tmp_path):
    conn = connect(tmp_path / "a.db")
    for i in range(9):
        make_card(conn, f"chunk number {i}", D(2026, 12, 20))
    w = briefing.week_data(conn, D(2026, 12, 20), CFG)
    assert w["overloaded_days"] == ["2026-12-21"] and len(w["new_cards"]) == 9
    assert "새 카드 상한을 낮추기를 권합니다" in briefing.week_text(w, CFG)


def test_cli_today_plan_week(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("SMALLTALK_HOME", str(tmp_path / "home"))
    conn = connect(tmp_path / "home" / "smalltalk.db")
    make_card(conn, "went for a walk", D(2026, 12, 13))
    conn.close()
    assert cli.main(["today", "--date", "2026-12-14", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["due_counts"]["on_time"] == 1
    out = tmp_path / "plan.md"
    assert cli.main(["plan", "export", "--date", "2026-12-14", "--out", str(out)]) == 0
    assert "went for a walk" in out.read_text(encoding="utf-8")
    assert cli.main(["plan", "export", "--full", "--date", "2026-12-14"]) == 0
    assert "전체 목록" in capsys.readouterr().out
    assert cli.main(["week", "--date", "2026-12-14"]) == 0
    assert "주간 점검 2026-12-08 ~ 2026-12-14" in capsys.readouterr().out


def test_problem_cards_in_week_and_today(tmp_path):
    conn = connect(tmp_path / "a.db")
    cid = make_card(conn, "went for a walk", D(2026, 12, 13))
    ok = make_card(conn, "No way!", D(2026, 12, 13))
    assert review.apply_reviews(conn, doc(*[R(cid, d, "hint") for d in
                                            ("2026-12-14", "2026-12-15", "2026-12-16")],
                                          R(ok, "2026-12-14")), D(2026, 12, 16), CFG.review).ok
    w = briefing.week_data(conn, D(2026, 12, 20), CFG)
    assert w["problem_cards"] == [{"card": cid, "text": "went for a walk", "lapses": 0,
                                   "reasons": ["hint_streak"]}]
    assert "#1 went for a walk (힌트 3번 연속)" in briefing.week_text(w, CFG)
    t = briefing.today_data(conn, D(2026, 12, 17), CFG)
    by = {d["card"]: d for d in t["due"]}
    assert by[cid]["problem"] == ["hint_streak"]
    text = briefing.today_text(t, CFG)
    line = [l for l in text.splitlines() if "#1 went for a walk" in l][0]
    assert "[문제 카드: 힌트 3번 연속]" in line


def _sentences(text):
    return [s for s in text.replace("다. ", "다.\n").splitlines() if s.strip()]


def test_today_spoken_summary_and_chat_targets(tmp_path):
    conn = connect(tmp_path / "a.db")
    a = make_card(conn, "went for a walk", D(2026, 12, 13))
    b = make_card(conn, "it depends on ___", D(2026, 12, 13))
    c = make_card(conn, "I ended up ___ing", D(2026, 12, 13))
    d = make_card(conn, "No way!", D(2026, 12, 16))
    assert review.apply_reviews(conn, doc(R(a, "2026-12-14"), R(c, "2026-12-14"),
                                          {"card": a, "date": "2026-12-14", "source": "conversation"}),
                                D(2026, 12, 14), RC).ok
    # a, c: 3일 간격 예정 12/17 (허용 지연). b: 1일, 예정 12/14 → 마지노선 4일 초과. d: 1일, 1일 초과
    t = briefing.today_data(conn, D(2026, 12, 19), CFG)
    assert t["due_counts"] == {"on_time": 0, "tolerated": 2, "deviated": 2}
    # 잡담 목표: 아직 잡담에서 안 쓴 카드 먼저, 그다음 긴 간격 (a 는 이미 씀)
    assert [x["card"] for x in t["chat_targets"]] == [c, b, d]
    assert t["use_in_chat"] == ["I ended up ___ing", "it depends on ___", "No way!"]
    s = t["summary"]
    assert 1 <= len(s) <= 5 and all(x.endswith(".") for x in s)
    assert s[0] == "마지막 세션은 12월 14일, 5일 전이고 빠진 날은 4일입니다."
    assert s[1] == "오늘 복습은 4장으로, 정시 0, 허용 지연 2, 이탈 2장입니다."
    # 가장 크게 벗어난 1장만 수치와 원인 날짜로, 나머지는 장수만 (설계 5-1의 3)
    assert s[2] == ("가장 크게 벗어난 'it depends on ___' 카드는 1일 간격인데 6일 만이라 마지노선을"
                    " 4일 넘겼고, 12월 15일부터 12월 18일까지 세션이 없던 것이 원인입니다"
                    "(다른 이탈 1장).")
    assert s[3] == "오늘 대상을 모두 하면 남는 마지노선은 없습니다."
    assert s[4] == ("오늘 목표는 복습 4장, 잡담에서 'I ended up ___ing', 'it depends on ___',"
                    " 'No way!' 쓰기, 새 카드는 보통 1~3장, 최대 5장입니다.")
    text = briefing.today_text(t, CFG)
    lines = text.splitlines()
    assert lines[1] == "말로 읽을 요약: " + " ".join(s)
    assert "2. 오늘 복습 대상 4장" in text  # 자세한 카드별 목록은 그대로
    assert len(_sentences(lines[1][len("말로 읽을 요약: "):])) <= 5


def test_chat_targets_fill_from_upcoming_unused_cards(tmp_path):
    conn = connect(tmp_path / "a.db")
    due = make_card(conn, "went for a walk", D(2026, 12, 13))          # 12/14 예정
    used = make_card(conn, "it depends on ___", D(2026, 12, 14))      # 12/15 예정, 잡담에서 씀
    far = make_card(conn, "I ended up ___ing", D(2026, 12, 14))       # 12/15 → 12/18
    near = make_card(conn, "No way!", D(2026, 12, 14))                # 12/15 예정
    assert review.apply_reviews(conn, doc({"card": used, "date": "2026-12-14", "source": "conversation"},
                                          R(far, "2026-12-14"), R(far, "2026-12-15")),
                                D(2026, 12, 15), RC).ok
    t = briefing.today_data(conn, D(2026, 12, 14), CFG)
    assert t["selected"] == [due]
    assert [(x["card"], x["from"]) for x in t["chat_targets"]] == [
        (due, "today"), (near, "upcoming"), (far, "upcoming")]


def test_today_summary_wording_variants(tmp_path):
    conn = connect(tmp_path / "a.db")
    t = briefing.today_data(conn, D(2026, 12, 14), CFG)
    assert t["summary"][0] == "아직 세션 기록이 없습니다."
    assert t["summary"][-1].endswith("새 카드는 보통 1~3장, 최대 5장입니다.")
    for i in range(11):
        make_card(conn, f"chunk number {i}", D(2026, 12, 1) + timedelta(days=i % 4))
    t = briefing.today_data(conn, D(2026, 12, 10), CFG)
    assert "11장" in t["summary"][1] and "8장만" in t["summary"][1]
    assert t["summary"][-1].endswith("새 카드는 0장(복습이 8장을 넘음)입니다.")
    cfg = Config()
    cfg.cards.max_new_per_day = 1
    conn2 = connect(tmp_path / "b.db")
    t = briefing.today_data(conn2, D(2026, 12, 14), cfg)
    assert t["summary"][-1].endswith("새 카드는 최대 1장입니다.")
    cfg = Config()
    cfg.cards.usual_new_per_day = 1
    t = briefing.today_data(conn2, D(2026, 12, 14), cfg)
    assert t["summary"][-1].endswith("새 카드는 보통 1장, 최대 5장입니다.")
    assert "새 카드 보통 1장, 오늘 5장까지" in briefing.today_text(t, cfg)
