"""schedule.py 순수 함수: 설계 4장 규칙과 7-4 확인 표."""

from datetime import date, timedelta

import pytest

from smalltalk import schedule as S
from smalltalk.config import ReviewConfig

RC = ReviewConfig()
D = date


def E(day, result="pass", source="review"):
    return S.Entry(day, source, result)


def state_at(approved, *entries):
    st, _ = S.replay(approved, list(entries), RC)
    return st


def card_at_step(step, last, approved=D(2026, 1, 1)):
    """approved 에서 시작해 last 에 step 단계가 되도록 만든 상태 (테스트용)."""
    return S.CardState(step=step, due=last + timedelta(days=RC.intervals_d[step - 1]),
                       last_reviewed=last, lapses=0, status="learning", approved_on=approved)


# ---------- 시점 구분 ----------

@pytest.mark.parametrize("late,tol,want", [
    (-1, 2, "early"), (0, 2, "on_time"), (1, 2, "tolerated"), (2, 2, "tolerated"),
    (3, 2, "deviated"),
])
def test_classify(late, tol, want):
    assert S.classify(late, tol) == want


def test_initial_state():
    st = S.initial_state(D(2026, 12, 13))
    assert (st.step, st.due, st.status, st.anchor) == (1, D(2026, 12, 14), "new", D(2026, 12, 13))


# ---------- 7-4 확인 표 ----------

def test_accept_approved_then_pass_next_day():
    st, outs = S.replay(D(2026, 12, 13), [E(D(2026, 12, 14))], RC)
    assert st.step == 2 and st.due == D(2026, 12, 17) and st.status == "learning"
    assert outs[0][1].timing == "on_time" and outs[0][1].counted


def test_accept_3day_card_passed_after_5_days_is_tolerated():
    c = card_at_step(2, D(2026, 12, 1))  # 3일 간격, 예정 12/4
    o = S.apply_review(c, D(2026, 12, 6), "review", "pass", RC)
    assert o.timing == "tolerated" and o.elapsed_d == 5 and o.late_d == 2
    assert o.state.step == 3 and o.state.due == D(2026, 12, 13)  # 7일 뒤


def test_accept_3day_card_passed_after_8_days_deviates_and_moves_one_step():
    c = card_at_step(2, D(2026, 12, 1))
    o = S.apply_review(c, D(2026, 12, 9), "review", "pass", RC)
    assert o.timing == "deviated" and o.late_d == 5
    assert S.beyond_tolerance(o.late_d, o.tolerance_d) == 3
    assert o.state.step == 3 and o.state.due == D(2026, 12, 16)  # 한 칸만: 7일 뒤


def ladder(approved=D(2026, 1, 1)):
    """정시 통과 4번으로 30일 단계(5단계)까지: 1/2, 1/5, 1/12, 1/26. 30일 단계 예정 2/25."""
    return [E(D(2026, 1, 2)), E(D(2026, 1, 5)), E(D(2026, 1, 12)), E(D(2026, 1, 26))]


def test_accept_30day_pass_without_conversation_stays_at_last_step():
    st = state_at(D(2026, 1, 1), *ladder(), E(D(2026, 2, 25)))
    assert st.status == "learning" and st.step == 5
    assert st.due == D(2026, 3, 27) and st.last_reviewed == D(2026, 2, 25)  # 30일 뒤 다시
    _, outs = S.replay(D(2026, 1, 1), ladder() + [E(D(2026, 2, 25))], RC)
    assert outs[-1][1].counted and outs[-1][1].step_before == 5 and outs[-1][1].step_after == 5


def test_accept_30day_pass_with_conversation_graduates():
    # 대화 기록이 이른 복습(기록만)이어도 졸업 조건은 채운다
    st, outs = S.replay(D(2026, 1, 1), ladder() + [E(D(2026, 1, 3), "pass", "conversation"),
                                                   E(D(2026, 2, 25))], RC)
    conv = [o for e, o in outs if e.source == "conversation"][0]
    assert not conv.counted
    assert st.status == "graduated" and st.step == 6 and st.due is None


def test_graduation_conversation_on_review_day_counts_and_later_does_not():
    same = state_at(D(2026, 1, 1), *ladder(), E(D(2026, 2, 25)),
                    E(D(2026, 2, 25), "pass", "conversation"))
    assert same.status == "graduated"  # 같은 날 대화도 "그 복습일 이전 또는 당일"
    later = state_at(D(2026, 1, 1), *ladder(), E(D(2026, 2, 25)),
                     E(D(2026, 2, 26), "pass", "conversation"))
    assert later.status == "learning" and later.step == 5 and later.due == D(2026, 3, 27)
    # 그다음 30일 단계 통과는 졸업
    again = state_at(D(2026, 1, 1), *ladder(), E(D(2026, 2, 25)),
                     E(D(2026, 2, 26), "pass", "conversation"), E(D(2026, 3, 27)))
    assert again.status == "graduated"


def test_graduation_conversation_itself_counted_as_last_step_pass():
    st, outs = S.replay(D(2026, 1, 1), ladder() + [E(D(2026, 2, 20), "pass", "conversation")], RC)
    o = outs[-1][1]
    assert o.counted and o.step_before == 5 and st.status == "graduated"  # 경과 25일 >= 15일


def test_graduation_is_order_independent():
    entries = ladder() + [E(D(2026, 2, 25)), E(D(2026, 1, 20), "pass", "conversation")]
    a, _ = S.replay(D(2026, 1, 1), entries, RC)
    b, _ = S.replay(D(2026, 1, 1), list(reversed(entries)), RC)
    assert a == b and a.status == "graduated"


def test_accept_7day_card_used_in_conversation_after_2_days_is_log_only():
    c = card_at_step(3, D(2026, 12, 1))
    o = S.apply_review(c, D(2026, 12, 3), "conversation", "pass", RC)
    assert o.timing == "early" and not o.counted
    assert o.state == c


def test_accept_14day_card_fail_goes_back_to_1day():
    c = card_at_step(4, D(2026, 12, 1))
    o = S.apply_review(c, D(2026, 12, 15), "review", "fail", RC)
    assert o.state.step == 1 and o.state.lapses == 1 and o.state.due == D(2026, 12, 16)
    assert o.state.status == "learning"


def test_accept_11_due_selects_8_by_relative_lateness_and_no_new_cards():
    today = D(2026, 12, 20)
    items = []
    for i in range(11):
        step = [1, 2, 3, 4, 5][i % 5]
        late = i % 4
        due = today - timedelta(days=late)
        items.append((i + 1, S.CardState(step, due, due - timedelta(days=RC.intervals_d[step - 1]),
                                         0, "learning", D(2026, 1, 1))))
    sel, carried = S.select_today(items, today, RC)
    assert len(sel) == 8 and len(carried) == 3
    ratios = {cid: (today - st.due).days / RC.intervals_d[st.step - 1] for cid, st in items}
    assert min(ratios[c] for c in sel) >= max(ratios[c] for c in carried)
    assert S.new_card_allowance(11, 0, 3, RC) == 0


def test_accept_out_of_order_equals_in_order():
    a = D(2026, 12, 13)
    entries = [E(D(2026, 12, 14)), E(D(2026, 12, 15), "hint"), E(D(2026, 12, 16)),
               E(D(2026, 12, 18), "pass", "conversation"), E(D(2026, 12, 20), "fail")]
    st1, o1 = S.replay(a, entries, RC)
    st2, o2 = S.replay(a, list(reversed(entries)), RC)
    assert st1 == st2
    assert [o.timing for _, o in o1] == [o.timing for _, o in o2]


# ---------- 그 밖의 규칙 ----------

def test_pass_always_moves_exactly_one_step():
    for step in (1, 2, 3, 4):
        c = card_at_step(step, D(2026, 12, 1))
        for days in (RC.intervals_d[step - 1], 7, 40, 100):
            o = S.apply_review(c, D(2026, 12, 1) + timedelta(days=days), "review", "pass", RC)
            assert o.state.step == step + 1, (step, days)


def test_early_rule_boundaries():
    c = card_at_step(3, D(2026, 12, 1))  # 7일, 절반 3.5일
    o3 = S.apply_review(c, D(2026, 12, 4), "review", "pass", RC)
    o4 = S.apply_review(c, D(2026, 12, 5), "review", "pass", RC)
    assert o3.timing == "early" and not o3.counted and o3.state == c
    assert o4.timing == "early" and o4.counted and o4.state.step == 4
    hint = S.apply_review(c, D(2026, 12, 3), "review", "hint", RC)
    assert not hint.counted and hint.state == c
    fail = S.apply_review(c, D(2026, 12, 2), "review", "fail", RC)  # 실패는 이르더라도 적용
    assert fail.counted and fail.state.step == 1 and fail.state.lapses == 1
    # 1일 간격 카드: 같은 날(경과 0)은 기록만
    new = S.initial_state(D(2026, 12, 13))
    assert not S.apply_review(new, D(2026, 12, 13), "review", "pass", RC).counted


def test_hint_keeps_step():
    c = card_at_step(3, D(2026, 12, 1))
    o = S.apply_review(c, D(2026, 12, 8), "review", "hint", RC)
    assert o.counted and o.state.step == 3 and o.state.due == D(2026, 12, 15)
    assert o.state.last_reviewed == D(2026, 12, 8)


def test_graduation_and_spot_check():
    c = card_at_step(5, D(2026, 12, 1))
    g = S.apply_review(c, D(2026, 12, 31), "review", "pass", RC, used_in_conversation=True).state
    assert g.status == "graduated" and g.due is None and g.step == 6
    with pytest.raises(S.ScheduleError):
        S.apply_review(g, D(2027, 1, 5), "review", "pass", RC)
    with pytest.raises(S.ScheduleError):
        S.apply_review(c, D(2027, 1, 5), "spot_check", "pass", RC)
    ok = S.apply_review(g, D(2027, 2, 1), "spot_check", "pass", RC)
    assert ok.state.status == "graduated" and ok.counted and ok.timing is None
    conv = S.apply_review(g, D(2027, 1, 5), "conversation", "pass", RC)
    assert conv.state == g and not conv.counted  # 졸업 뒤 잡담 사용은 기록만
    hint = S.apply_review(g, D(2027, 2, 1), "spot_check", "hint", RC)
    assert hint.state == g and not hint.counted
    bad = S.apply_review(g, D(2027, 2, 1), "spot_check", "fail", RC)
    assert bad.state.status == "learning" and bad.state.step == 4
    assert bad.state.due == D(2027, 2, 15) and bad.state.lapses == 1


def test_step4_pass_with_30_days_elapsed_only_reaches_30day_step():
    c = card_at_step(4, D(2026, 12, 1))
    st = S.apply_review(c, D(2026, 12, 31), "review", "pass", RC, used_in_conversation=True).state
    assert st.status == "learning" and st.step == 5 and st.due == D(2027, 1, 30)


def test_conversation_must_be_pass_and_replay_rejects_bad_dates():
    c = card_at_step(1, D(2026, 12, 1))
    with pytest.raises(S.ScheduleError):
        S.apply_review(c, D(2026, 12, 2), "conversation", "fail", RC)
    with pytest.raises(S.ScheduleError):
        S.replay(D(2026, 12, 13), [E(D(2026, 12, 12))], RC)


def test_same_day_review_then_conversation_order():
    st, outs = S.replay(D(2026, 12, 13), [E(D(2026, 12, 14), "pass", "conversation"),
                                          E(D(2026, 12, 14), "pass", "review")], RC)
    assert [o.source for _, o in outs] == ["review", "conversation"]
    assert outs[1][1].counted is False and st.step == 2


def test_status_new_until_first_counted_review():
    a = D(2026, 12, 13)
    st = state_at(a, E(a))  # 승인 당일 복습은 기록만
    assert st.status == "new"
    assert state_at(a, E(D(2026, 12, 14), "hint")).status == "learning"


def test_selection_ordering_ties_and_cap():
    today = D(2026, 12, 20)
    def st(step, late):
        due = today - timedelta(days=late)
        return S.CardState(step, due, None, 0, "new", D(2026, 1, 1))
    items = [(5, st(3, 0)), (4, st(1, 0)), (3, st(2, 0)), (2, st(1, 2)), (1, st(4, 7)),
             (9, S.CardState(1, today + timedelta(days=1), None, 0, "new", D(2026, 1, 1))),
             (8, S.CardState(6, None, today, 0, "graduated", D(2026, 1, 1)))]
    sel, carried = S.select_today(items, today, RC)
    # 상대 지연 2/1 > 7/14 > 0 (간격 짧은 순, 그다음 id)
    assert sel == [2, 1, 4, 3, 5] and carried == []
    small = ReviewConfig(max_reviews_per_session=2)
    assert S.select_today(items, today, small) == ([2, 1], [4, 3, 5])


def test_new_card_allowance():
    assert S.new_card_allowance(8, 0, 3, RC) == 3
    assert S.new_card_allowance(8, 2, 3, RC) == 1
    assert S.new_card_allowance(9, 0, 3, RC) == 0
    assert S.new_card_allowance(0, 5, 3, RC) == 0


def test_next_deadline():
    today = D(2026, 12, 20)
    a = D(2026, 1, 1)
    items = [
        (1, S.CardState(1, D(2026, 12, 21), None, 0, "new", a)),       # 마지노선 12/22
        (2, S.CardState(2, D(2026, 12, 21), None, 0, "learning", a)),  # 12/23
        (3, S.CardState(1, D(2026, 12, 21), None, 0, "new", a)),       # 12/22
        (4, S.CardState(1, D(2026, 12, 20), None, 0, "new", a)),       # 오늘 대상 (고름)
        (5, S.CardState(1, D(2026, 12, 19), None, 0, "new", a)),       # 이월, 마지노선 12/20 = 이미 못 지킴
        (6, S.CardState(6, None, a, 0, "graduated", a)),
    ]
    dl = S.next_deadline(items, today, {4}, RC)
    assert dl == S.Deadline(D(2026, 12, 22), [1, 3])
    # 이월 카드의 마지노선이 내일이면 그것이 마지노선
    items.append((7, S.CardState(2, D(2026, 12, 19), None, 0, "learning", a)))  # 12/21
    assert S.next_deadline(items, today, {4}, RC) == S.Deadline(D(2026, 12, 21), [7])
    assert S.next_deadline([], today, set(), RC) is None
    assert S.next_due(items, today) == (D(2026, 12, 21), 3)


def test_forecast_lumps_overdue_into_first_day():
    today = D(2026, 12, 20)
    a = D(2026, 1, 1)
    states = [S.CardState(1, D(2026, 12, 18), None, 0, "new", a),
              S.CardState(1, D(2026, 12, 20), None, 0, "new", a),
              S.CardState(2, D(2026, 12, 22), None, 0, "new", a),
              S.CardState(3, D(2027, 1, 30), None, 0, "new", a),
              S.CardState(6, None, a, 0, "graduated", a)]
    fc = S.forecast(states, today, 3)
    assert fc == [(D(2026, 12, 20), 2), (D(2026, 12, 21), 0), (D(2026, 12, 22), 1)]


def test_interval_suggestions():
    s = S.interval_suggestion(3, 6, 10, RC)  # 60%
    assert s.kind == "shorten" and s.new_interval_d == 5
    assert S.interval_suggestion(3, 19, 20, RC).kind == "outside_band"  # 95% 는 초과가 아님
    assert S.interval_suggestion(3, 20, 20, RC).kind == "lengthen"
    assert S.interval_suggestion(3, 20, 20, RC).new_interval_d == 10
    assert S.interval_suggestion(3, 19, 19, RC).kind == "insufficient"  # 늘리려면 20건
    assert S.interval_suggestion(3, 3, 5, RC).kind == "insufficient"
    assert S.interval_suggestion(3, 17, 20, RC).kind == "in_band"  # 85%
    assert S.interval_suggestion(3, 15, 20, RC).kind == "outside_band"  # 75%


def test_elapsed_bucket():
    assert [S.elapsed_bucket(x) for x in (0, 1, 2, 3, 4, 7, 8, 14, 15, 30, 31)] == [
        "0-1", "0-1", "2-3", "2-3", "4-7", "4-7", "8-14", "8-14", "15-30", "15-30", "31+"]


def test_problem_reasons():
    assert S.problem_reasons(0, ["hint", "hint", "hint"], RC) == ["hint_streak"]
    assert S.problem_reasons(3, [], RC) == ["lapses"]
    assert S.problem_reasons(3, ["hint"] * 4, RC) == ["lapses", "hint_streak"]
    assert S.problem_reasons(2, ["hint", "hint"], RC) == []          # 연속 2번은 아님
    assert S.problem_reasons(0, ["hint", "pass", "hint", "hint"], RC) == []  # 최근 순: 맨 앞이 최근
    assert S.problem_reasons(0, ["hint", "hint", "fail"], RC) == []
