"""3단계 출력: today(시작 브리핑), plan export(프로젝트 기억용 블록), week(주간 점검).

설계: docs/daily-schedule-design.md 5장, 6장, 7-2.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from . import schedule as S
from .cards import approved_today
from .config import Config, ReviewConfig
from .review import active_cards, conversation_used, problem_cards, state_from_row

WEEKDAY_KO = "월화수목금토일"
PLAN_START = "<!-- smalltalk:plan:start -->"
PLAN_END = "<!-- smalltalk:plan:end -->"
PLAN_MAX_BYTES = 4000


def _md(d: date | None) -> str:
    return d.isoformat()[5:] if d else "-"


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _ko_day(d: date) -> str:
    return f"{d.isoformat()} ({WEEKDAY_KO[d.weekday()]})"


def _practice_days(conn: sqlite3.Connection) -> set[date]:
    return {date.fromisoformat(r[0]) for r in conn.execute("SELECT day FROM practice_day")}


def _short(s: str, n: int) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------- today ----------

def _card_info(r: sqlite3.Row, st: S.CardState, today: date, cfg: ReviewConfig,
               practiced: set[date], problems: dict[int, list[str]]) -> dict[str, Any]:
    info = S.due_info(st, today, cfg)
    missed = []
    if info["timing"] == "deviated":  # 예정일부터 어제까지 세션이 없던 날 = 이탈 원인
        d = st.due
        while d < today:
            if d not in practiced:
                missed.append(d.isoformat())
            d += timedelta(days=1)
    return {"card": r["id"], "text": r["text"], "cue_ko": r["cue_ko"], "status": st.status,
            "step": st.step, "interval_d": info["interval_d"], "tolerance_d": info["tolerance_d"],
            "due_on": _iso(st.due), "last_reviewed_on": _iso(st.last_reviewed),
            "anchor": _iso(st.anchor), "elapsed_d": info["elapsed_d"], "late_d": info["late_d"],
            "timing": info["timing"], "beyond_d": info["beyond_d"],
            "deadline": _iso(info["deadline"]), "missed_days": missed,
            "lapses": st.lapses, "problem": problems.get(r["id"], [])}


def today_data(conn: sqlite3.Connection, today: date, cfg: Config) -> dict[str, Any]:
    rc = cfg.review
    rows = active_cards(conn)
    items = [(r["id"], state_from_row(r)) for r in rows]
    by_id = {r["id"]: r for r in rows}
    states = dict(items)
    practiced = _practice_days(conn)

    before = [d for d in practiced if d < today]
    last = max(before) if before else None
    since = (today - last).days if last else None
    missed = [(last + timedelta(days=i)).isoformat() for i in range(1, since)] if last else []

    selected, carried = S.select_today(items, today, rc)
    problems = problem_cards(conn, rc)
    due = [_card_info(by_id[c], states[c], today, rc, practiced, problems)
           for c in selected + carried]
    for d in due:
        d["today"] = d["card"] in selected
    counts = {t: sum(1 for d in due if d["timing"] == t) for t in ("on_time", "tolerated", "deviated")}

    sel_info = [d for d in due if d["today"]]
    use = sorted(sel_info, key=lambda d: -d["interval_d"])[:3]  # 긴 간격 먼저: 잡담에서 꺼내 볼 가치
    dl = S.next_deadline(items, today, set(selected), rc)
    nd = S.next_due(items, today)
    allowance = S.new_card_allowance(len(due), approved_today(conn, today),
                                     cfg.cards.max_new_per_day, rc)
    return {
        "today": today.isoformat(),
        "cards_active": sum(1 for _, s in items if not s.graduated),
        "cards_graduated": sum(1 for _, s in items if s.graduated),
        "last_session": _iso(last), "days_since": since, "missed_days": missed,
        "session_today": today in practiced,
        "due_total": len(due), "due_counts": counts, "due": due,
        "selected": selected, "carried_over": carried,
        "use_in_chat": [d["text"] for d in use],
        "new_card_allowance": allowance,
        "new_card_blocked_by_backlog": len(due) > rc.max_reviews_per_session,
        "next_due": {"date": nd[0].isoformat(), "count": nd[1]} if nd else None,
        "deadline": ({"date": dl.date.isoformat(), "count": dl.count, "cards": dl.card_ids}
                     if dl else None),
        "forecast": [{"date": d.isoformat(), "count": n}
                     for d, n in S.forecast(states.values(), today, rc.forecast_days)],
    }


def _late_phrase(d: dict) -> str:
    if d["timing"] == "on_time":
        return "정시"
    if d["timing"] == "tolerated":
        return f"{d['late_d']}일 늦음 (허용 지연 {d['tolerance_d']}일 안)"
    s = f"{d['late_d']}일 늦음, 허용 {d['tolerance_d']}일을 {d['beyond_d']}일 넘김 (이탈)"
    if d["missed_days"]:
        s += ". 원인: " + ", ".join(x[5:] for x in d["missed_days"]) + " 세션 없음"
    return s


def _forecast_line(fc: list[dict]) -> str:
    return " ".join(f"{f['date'][5:]}:{f['count']}" for f in fc)


def today_text(data: dict[str, Any], cfg: Config) -> str:
    rc = cfg.review
    today = date.fromisoformat(data["today"])
    out = [f"오늘의 복습 브리핑 {_ko_day(today)}"]
    # 1. 연속성
    if data["last_session"] is None:
        out.append("1. 연속성: 아직 세션 기록이 없습니다.")
    else:
        line = f"1. 연속성: 마지막 세션은 {data['last_session'][5:]}, {data['days_since']}일 전입니다."
        if data["missed_days"]:
            line += (f" 빠진 날 {len(data['missed_days'])}일 ("
                     + ", ".join(x[5:] for x in data["missed_days"]) + ").")
        else:
            line += " 빠진 날 없음."
        out.append(line)
    if data["session_today"]:
        out.append("   (오늘 세션 기록이 이미 있습니다.)")
    # 2. 오늘 복습 대상
    c = data["due_counts"]
    if data["cards_active"] == 0 and data["cards_graduated"] == 0:
        out.append("2. 오늘 복습: 승인한 카드가 없습니다. 카드를 승인하면 다음 날부터 복습이 잡힙니다.")
    elif data["due_total"] == 0:
        out.append("2. 오늘 복습: 없습니다.")
    else:
        out.append(f"2. 오늘 복습 대상 {data['due_total']}장: 정시 {c['on_time']}, 허용 지연"
                   f" {c['tolerated']}, 이탈 {c['deviated']}.")
        for d in data["due"]:
            mark = "오늘" if d["today"] else "미룸"
            prob = (f"  [문제 카드: {S.problem_text(d['problem'], d['lapses'], rc)}]"
                    if d["problem"] else "")
            out.append(f"   [{mark}] #{d['card']} {d['text']} | {d['cue_ko']}{prob}")
            out.append(f"         계획 {d['interval_d']}일 간격, 실제 경과 {d['elapsed_d']}일,"
                       f" {_late_phrase(d)}")
        if data["carried_over"]:
            out.append(f"   한 세션은 {rc.max_reviews_per_session}장까지라 상대 지연 큰 순으로"
                       f" {len(data['selected'])}장만 합니다. {len(data['carried_over'])}장은"
                       " 다음 세션으로 미룹니다.")
    # 3. 지키는 방법
    dl, nd = data["deadline"], data["next_due"]
    if dl:
        line = (f"3. 다음 세션 마지노선은 {dl['date'][5:]}입니다. 이날을 넘기면"
                f" {dl['count']}장이 이탈합니다.")
        if nd:
            line += f" 다음 예정은 {nd['date'][5:]} ({nd['count']}장)."
        out.append(line)
    elif nd:
        out.append(f"3. 다음 예정: {nd['date'][5:]} ({nd['count']}장).")
    elif data["selected"]:
        out.append("3. 다음 마지노선: 오늘 대상을 모두 복습하면 남은 카드가 없습니다."
                   " 다음 날짜는 오늘 결과로 정해집니다 (review apply 뒤 today 로 확인).")
    else:
        out.append("3. 다음 마지노선: 없음.")
    # 4. 오늘 목표
    goal = f"4. 오늘 목표: 복습 {len(data['selected'])}장"
    if data["use_in_chat"]:
        goal += ", 잡담에서 " + ", ".join(f"'{t}'" for t in data["use_in_chat"]) + " 쓰기"
    goal += f", 새 카드 {data['new_card_allowance']}장까지"
    if data["new_card_blocked_by_backlog"]:
        goal += f" (복습이 {rc.max_reviews_per_session}장을 넘어 새 카드 없음)"
    out.append(goal + ".")
    out.append(f"{rc.forecast_days}일 예정: {_forecast_line(data['forecast'])}")
    return "\n".join(out)


# ---------- plan export ----------

def rules_digest(rc: ReviewConfig) -> list[str]:
    ivl = "·".join(map(str, rc.intervals_d))
    tol = "·".join(f"+{t}" for t in rc.tolerance_d)
    n = len(rc.intervals_d)
    back = rc.intervals_d[max(0, n - 2)]
    return [
        f"규칙: 간격 {ivl}일, 허용 지연 {tol}일. 예정일 = 마지막 복습일 + 간격. 마지노선 = 예정일 + 허용 지연.",
        f"- 통과: 언제나 한 칸 위 (늦게 통과해도 한 칸). {rc.intervals_d[-1]}일 단계 통과 = 졸업,"
        f" 단 승인 뒤 그날까지 잡담에서 쓴 기록이 있어야 함. 없으면 {rc.intervals_d[-1]}일 단계 그대로.",
        "- 힌트: 같은 간격 다시. 실패: 1일 간격으로, 누적 실패 +1."
        f" 새 예정일 = 오늘 + 새 간격.",
        f"- 이른 복습: 경과일 < 간격×{rc.early_credit_ratio:g} 이면 기록만 (실패는 반영)."
        " 잡담에서 스스로 쓴 덩어리 = 통과.",
        f"- 한 세션 {rc.max_reviews_per_session}장, 상대 지연(지연일÷간격) 큰 순."
        f" 대상이 {rc.max_reviews_per_session}장을 넘는 날은 새 카드 0장."
        f" 졸업 점검 실패 = {back}일 간격으로.",
    ]


def plan_export(conn: sqlite3.Connection, today: date, cfg: Config) -> str:
    rc = cfg.review
    rows = active_cards(conn)
    items = [(r["id"], state_from_row(r)) for r in rows]
    by_id = {r["id"]: r for r in rows}
    horizon = today + timedelta(days=rc.plan_days)
    due_soon = [(cid, st) for cid, st in items
                if not st.graduated and st.due is not None and st.due <= horizon]

    def urgency(x):
        cid, st = x
        ivl = S.interval(rc, st.step)
        return (S.deadline(st, rc), -(today - st.due).days / ivl, cid)

    due_soon.sort(key=urgency)
    head = [PLAN_START,
            f"## 복습 계획 (smalltalk plan export, {today.isoformat()} 기준)",
            "이 구간은 도구 출력으로 통째로 바꿉니다. 손으로 고치지 않습니다.",
            *rules_digest(rc)]
    n_overdue = sum(1 for _, st in due_soon if st.due <= today)
    if due_soon:
        head.append(f"카드 {len(due_soon)}장 (밀린·오늘 {n_overdue}장, {_md(horizon)}까지 예정 포함),"
                    " 급한 순. 번호 | 덩어리 | 단서 | 간격 | 마지막 복습 | 예정 | 마지노선")
    else:
        head.append(f"{_md(horizon)}까지 예정된 카드가 없습니다.")
    fc = S.forecast([st for _, st in items], today, rc.forecast_days)
    tail = [f"{rc.forecast_days}일 예정 수 (첫날은 밀린 카드 포함): "
            + " ".join(f"{_md(d)}:{n}" for d, n in fc)]
    grads = sum(1 for _, st in items if st.graduated)
    if grads:
        tail.append(f"졸업 {grads}장 (주간 점검에서 1장씩 확인).")
    tail.append(PLAN_END)

    def row(cid: int, st: S.CardState) -> str:
        r = by_id[cid]
        last = _md(st.last_reviewed) if st.last_reviewed else f"승인 {_md(st.approved_on)}"
        return (f"#{cid} | {_short(r['text'], 40)} | {_short(r['cue_ko'], 40)} |"
                f" {S.interval(rc, st.step)}일 | {last} | {_md(st.due)} | {_md(S.deadline(st, rc))}")

    def build(k: int) -> str:
        lines = head + [row(c, s) for c, s in due_soon[:k]]
        if k < len(due_soon):
            lines.append(f"(덜 급한 {len(due_soon) - k}장 생략, 전체는 smalltalk today)")
        return "\n".join(lines + tail)

    k = min(len(due_soon), rc.plan_max_rows)
    text = build(k)
    while k > 0 and len(text.encode("utf-8")) > PLAN_MAX_BYTES:
        k -= 1
        text = build(k)
    return text


# ---------- week ----------

def week_data(conn: sqlite3.Connection, end: date, cfg: Config) -> dict[str, Any]:
    rc = cfg.review
    n = S.n_steps(rc)
    start = end - timedelta(days=6)
    days = [start + timedelta(days=i) for i in range(7)]
    practiced = {date.fromisoformat(r["day"]): r for r in conn.execute(
        "SELECT * FROM practice_day WHERE day BETWEEN ? AND ?", (start.isoformat(), end.isoformat()))}
    minutes = [r["review_minutes"] for r in practiced.values() if r["review_minutes"] is not None]

    logs = conn.execute("SELECT * FROM review_log WHERE reviewed_on BETWEEN ? AND ?",
                        (start.isoformat(), end.isoformat())).fetchall()
    sched = [r for r in logs if r["counted"] and r["timing"] is not None]
    tcount = {t: sum(1 for r in sched if r["timing"] == t) for t in S.TIMINGS}
    on_time = tcount["on_time"] + tcount["tolerated"]
    deviated_cards = sorted({r["card_id"] for r in sched if r["timing"] == "deviated"})

    def pass_table(rs) -> list[dict]:
        out = []
        for step in range(1, n + 1):
            row = {"step": step, "interval_d": S.interval(rc, step)}
            for group, keep in (("on_schedule", lambda t: t != "deviated"),
                                ("deviated", lambda t: t == "deviated")):
                g = [r for r in rs if r["step_before"] == step and keep(r["timing"])]
                p = sum(1 for r in g if r["result"] == "pass")
                row[group] = {"n": len(g), "pass": p, "rate": round(p / len(g), 3) if g else None}
            out.append(row)
        return out

    review_only = [r for r in sched if r["source"] == "review"]
    all_logs = conn.execute("SELECT * FROM review_log WHERE counted = 1").fetchall()
    buckets: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in all_logs:
        if r["source"] == "conversation" or r["elapsed_d"] is None:
            continue
        b = buckets[S.elapsed_bucket(r["elapsed_d"])]
        b[0] += 1
        b[1] += r["result"] == "pass"
    all_sched = [r for r in all_logs if r["source"] == "review" and r["timing"] is not None]
    suggestions = []
    for step in range(1, n + 1):
        g = [r for r in all_sched if r["step_before"] == step and r["timing"] != "deviated"]
        s = S.interval_suggestion(step, sum(1 for r in g if r["result"] == "pass"), len(g), rc)
        suggestions.append({"step": step, "interval_d": s.interval_d, "n": s.n, "pass": s.passes,
                            "rate": round(s.rate, 3) if s.rate is not None else None,
                            "kind": s.kind, "new_interval_d": s.new_interval_d})

    rows = active_cards(conn)
    states = [state_from_row(r) for r in rows]
    nxt = S.forecast(states, end + timedelta(days=1), 7)
    new_cards = [r[0] for r in conn.execute(
        "SELECT id FROM card WHERE approved_on BETWEEN ? AND ? AND status != 'discarded' ORDER BY id",
        (start.isoformat(), end.isoformat()))]
    problems = problem_cards(conn, rc)
    problem_list = [{"card": r["id"], "text": r["text"], "lapses": r["lapses"],
                     "reasons": problems[r["id"]]} for r in rows if r["id"] in problems]
    grads = [r for r in rows if r["status"] == "graduated"]
    spot = None
    if grads:  # ISO 주 번호로 고른다 (같은 주에는 같은 카드)
        g = grads[end.isocalendar()[1] % len(grads)]
        spot = {"card": g["id"], "text": g["text"], "cue_ko": g["cue_ko"]}
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "session_days": len(practiced), "missed_days": [d.isoformat() for d in days if d not in practiced],
        "review_only_days": sum(1 for r in practiced.values() if r["kind"] == "review_only"),
        "review_minutes_total": round(sum(minutes), 1) if minutes else None,
        "reviews_counted": len(sched), "timing_counts": tcount,
        "on_time_rate": round(on_time / len(sched), 3) if sched else None,
        "deviated_cards": deviated_cards,
        "pass_by_step": pass_table(review_only),
        "pass_by_elapsed_all_time": [
            {"bucket": b, "n": buckets[b][0], "pass": buckets[b][1],
             "rate": round(buckets[b][1] / buckets[b][0], 3) if buckets[b][0] else None}
            for b in S.BUCKET_LABELS if b in buckets],
        "next_week": [{"date": d.isoformat(), "count": k} for d, k in nxt],
        "overloaded_days": [d.isoformat() for d, k in nxt if k > rc.max_reviews_per_session],
        "new_cards": new_cards, "problem_cards": problem_list, "spot_check": spot,
        "suggestions": suggestions,
    }


def _rate(x: dict) -> str:
    return f"{x['rate'] * 100:.0f}% (n={x['n']})" if x["n"] else "- (n=0)"


SUGGEST_KO = {
    "shorten": "통과율이 {lo:.0%} 미만입니다. {ivl}일 → {new}일로 줄이기를 제안합니다.",
    "lengthen": "통과율이 {hi:.0%} 초과입니다. {ivl}일 → {new}일로 늘리기를 제안합니다.",
    "insufficient": "자료가 부족합니다 (줄이려면 {amin}건, 늘리려면 {lmin}건 이상).",
    "in_band": "목표 범위(80~90%) 안입니다. 그대로 둡니다.",
    "outside_band": "목표 범위(80~90%) 밖이지만 조정 기준(70% 미만, 95% 초과)에는 못 미칩니다. 지켜봅니다.",
}


def week_text(data: dict[str, Any], cfg: Config) -> str:
    rc = cfg.review
    out = [f"주간 점검 {data['start']} ~ {data['end']}"]
    miss = ", ".join(d[5:] for d in data["missed_days"]) or "없음"
    line = f"1. 준수: 세션 {data['session_days']}/7일 (빠진 날: {miss})"
    if data["review_only_days"]:
        line += f", 그중 2분 세션 {data['review_only_days']}일"
    if data["review_minutes_total"] is not None:
        line += f", 복습 시간 합계 {data['review_minutes_total']:g}분"
    out.append(line + ".")
    tc = data["timing_counts"]
    if data["reviews_counted"]:
        out.append(f"   정시율 {data['on_time_rate'] * 100:.0f}% (정시 {tc['on_time']} + 허용 지연"
                   f" {tc['tolerated']} / 반영된 복습 {data['reviews_counted']}건, 이른 복습"
                   f" {tc['early']}건). 이탈 {tc['deviated']}건"
                   + (" (카드 " + ", ".join(f"#{c}" for c in data["deviated_cards"]) + ")"
                      if data["deviated_cards"] else "") + ".")
    else:
        out.append("   이번 주 일정에 반영된 복습이 없습니다.")
    out.append("2. 기억: 단계별 통과율 (이번 주, 복습만. 정시 = 이탈이 아닌 복습)")
    for r in data["pass_by_step"]:
        if r["on_schedule"]["n"] or r["deviated"]["n"]:
            out.append(f"   {r['interval_d']}일: 정시 {_rate(r['on_schedule'])}, 이탈 {_rate(r['deviated'])}")
    if not any(r["on_schedule"]["n"] or r["deviated"]["n"] for r in data["pass_by_step"]):
        out.append("   이번 주 기록 없음.")
    if data["pass_by_elapsed_all_time"]:
        out.append("   내 망각 자료 (전체 기간, 실제 경과일별 통과율): " + ", ".join(
            f"{b['bucket']}일 {_rate(b)}" for b in data["pass_by_elapsed_all_time"]))
    nw = " ".join(f"{d['date'][5:]}:{d['count']}" for d in data["next_week"])
    out.append(f"3. 부하: 다음 7일 예정 {nw}")
    if data["overloaded_days"]:
        out.append(f"   {rc.max_reviews_per_session}장을 넘는 날: "
                   + ", ".join(d[5:] for d in data["overloaded_days"])
                   + ". 다음 주 새 카드 상한을 낮추기를 권합니다.")
    else:
        out.append(f"   {rc.max_reviews_per_session}장을 넘는 날 없음.")
    out.append(f"   이번 주 새 카드 {len(data['new_cards'])}장"
               + (" (" + ", ".join(f"#{c}" for c in data["new_cards"]) + ")" if data["new_cards"] else "")
               + ".")
    if data["problem_cards"]:
        out.append(f"4. 문제 카드 (누적 실패 {rc.leech_lapses}회 이상 또는 힌트"
                   f" {rc.leech_hint_streak}번 연속): " + ", ".join(
                       f"#{p['card']} {p['text']} ({S.problem_text(p['reasons'], p['lapses'], rc)})"
                       for p in data["problem_cards"])
                   + ". 단서를 고치거나, 더 짧게 자르거나, 버리세요.")
    else:
        out.append("4. 문제 카드: 없음.")
    sp = data["spot_check"]
    out.append(f"5. 졸업 카드 점검: #{sp['card']} {sp['text']} | {sp['cue_ko']}"
               " (결과는 source 를 spot_check 로 기록)" if sp else "5. 졸업 카드 점검: 졸업 카드 없음.")
    out.append("6. 간격 조정 제안 (전체 기간 정시 복습 기준, 제안만 하고 설정은 바꾸지 않습니다)")
    for s in data["suggestions"]:
        msg = SUGGEST_KO[s["kind"]].format(lo=rc.shorten_below, hi=rc.lengthen_above,
                                           ivl=s["interval_d"], new=s["new_interval_d"],
                                           amin=rc.adjust_min_reviews, lmin=rc.lengthen_min_reviews)
        rate = f"{s['rate'] * 100:.0f}%" if s["rate"] is not None else "-"
        out.append(f"   {s['interval_d']}일: {rate} (n={s['n']}) {msg}")
    return "\n".join(out)
