"""3단계 출력: today(시작 브리핑), plan export(프로젝트 기억용 블록), week(주간 점검).

설계: docs/daily-schedule-design.md 5장, 6장, 7-2.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from . import schedule as S
from .cards import KIND_KO, approved_today
from .config import Config, ReviewConfig
from .review import active_cards, conversation_used, problem_cards, state_from_row

WEEKDAY_KO = "월화수목금토일"
PLAN_START = "<!-- smalltalk:plan:start -->"
PLAN_END = "<!-- smalltalk:plan:end -->"
PLAN_MAX_BYTES = 4000
OWN_KO = KIND_KO["own"]  # 내가 한 말을 다듬은 카드 (설계 11장)
KIND_LABEL = KIND_KO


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
            "lapses": st.lapses, "problem": problems.get(r["id"], []),
            "own": r["item_kind"] == "own", "example": r["example"]}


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

    used = conversation_used(conn)
    targets = chat_targets(due, items, by_id, used, rc)
    dl = S.next_deadline(items, today, set(selected), rc)
    nd = S.next_due(items, today)
    allowance = S.new_card_allowance(len(due), approved_today(conn, today),
                                     cfg.cards.max_new_per_day, rc)
    data = {
        "today": today.isoformat(),
        "cards_active": sum(1 for _, s in items if not s.graduated),
        "cards_graduated": sum(1 for _, s in items if s.graduated),
        "last_session": _iso(last), "days_since": since, "missed_days": missed,
        "session_today": today in practiced,
        "due_total": len(due), "due_counts": counts, "due": due,
        "selected": selected, "carried_over": carried,
        "chat_targets": targets,
        "use_in_chat": [d["text"] for d in targets],
        "new_card_allowance": allowance,
        "usual_new_per_day": cfg.cards.usual_new_per_day,
        "new_card_blocked_by_backlog": len(due) > rc.max_reviews_per_session,
        "next_due": {"date": nd[0].isoformat(), "count": nd[1]} if nd else None,
        "deadline": ({"date": dl.date.isoformat(), "count": dl.count, "cards": dl.card_ids}
                     if dl else None),
        "forecast": [{"date": d.isoformat(), "count": n}
                     for d, n in S.forecast(states.values(), today, rc.forecast_days)],
    }
    data["summary"] = spoken_summary(data, cfg)
    return data


CHAT_TARGETS = 3


def chat_targets(due: list[dict], items: list[tuple[int, S.CardState]], by_id: dict,
                 used: set[int], rc: ReviewConfig) -> list[dict[str, Any]]:
    """잡담에서 쓸 덩어리 (설계 5장 3번).

    오늘 고른 카드에서 3장까지: 잡담에서 아직 안 쓴 카드 먼저, 그다음 긴 간격, id 순.
    오늘 고른 카드가 3장보다 적으면, 다른 진행 중 카드 가운데 잡담에서 아직 안 쓴 것을
    예정일이 가까운 순으로 채운다.
    """
    sel = sorted((d for d in due if d["today"]),
                 key=lambda d: (d["card"] in used, -d["interval_d"], d["card"]))
    out = [{"card": d["card"], "text": d["text"], "interval_d": d["interval_d"],
            "due_on": d["due_on"], "used_in_conversation": d["card"] in used, "from": "today"}
           for d in sel[:CHAT_TARGETS]]
    if len(sel) < CHAT_TARGETS:
        taken = {d["card"] for d in due}
        rest = sorted(((cid, st) for cid, st in items if not st.graduated and st.due
                       and cid not in taken and cid not in used),
                      key=lambda x: (x[1].due, x[0]))
        for cid, st in rest[:CHAT_TARGETS - len(out)]:
            out.append({"card": cid, "text": by_id[cid]["text"],
                        "interval_d": S.interval(rc, st.step), "due_on": _iso(st.due),
                        "used_in_conversation": False, "from": "upcoming"})
    return out


def _ko_md(d: date | str) -> str:
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d.month}월 {d.day}일"


def _ko_days(days: list[str]) -> str:
    """원인 날짜 목록을 말하기 좋게: 이어진 3일 이상은 '부터 ~까지'."""
    ds = [date.fromisoformat(x) for x in days]
    if len(ds) >= 3 and all((b - a).days == 1 for a, b in zip(ds, ds[1:])):
        return f"{_ko_md(ds[0])}부터 {_ko_md(ds[-1])}까지"
    return ", ".join(_ko_md(d) for d in ds)


def _usual(usual: int) -> str:
    return "보통 1장" if usual <= 1 else f"보통 1~{usual}장"


def _new_card_phrase(data: dict, cfg: Config) -> str:
    n, usual = data["new_card_allowance"], data["usual_new_per_day"]
    if n == 0:
        if data["new_card_blocked_by_backlog"]:
            return f"새 카드는 0장(복습이 {cfg.review.max_reviews_per_session}장을 넘음)"
        return "새 카드는 0장(오늘 상한을 채움)"
    if n > usual:
        return f"새 카드는 {_usual(usual)}, 최대 {n}장"
    return f"새 카드는 최대 {n}장"


def spoken_summary(data: dict[str, Any], cfg: Config) -> list[str]:
    """말로 읽을 요약: 5문장 이내 (설계 5-1). 이탈 카드는 가장 크게 벗어난 1장만 수치로."""
    rc = cfg.review
    out = []
    # 1. 연속성
    if data["last_session"] is None:
        out.append("아직 세션 기록이 없습니다.")
    else:
        when = (f"어제({_ko_md(data['last_session'])})" if data["days_since"] == 1
                else f"{_ko_md(data['last_session'])}, {data['days_since']}일 전")
        miss = len(data["missed_days"])
        out.append(f"마지막 세션은 {when}이고 빠진 날은 "
                   + (f"{miss}일입니다." if miss else "없습니다."))
    # 2. 장수
    c = data["due_counts"]
    if data["cards_active"] == 0 and data["cards_graduated"] == 0:
        out.append("승인한 카드가 없어 복습은 없습니다.")
    elif data["due_total"] == 0:
        out.append("오늘 복습할 카드는 없습니다.")
    else:
        line = (f"오늘 복습은 {data['due_total']}장으로, 정시 {c['on_time']}, 허용 지연"
                f" {c['tolerated']}, 이탈 {c['deviated']}장")
        if data["carried_over"]:
            line += (f"이고, 한 세션 {rc.max_reviews_per_session}장까지라 상대 지연이 큰"
                     f" {len(data['selected'])}장만 합니다.")
        else:
            line += "입니다."
        out.append(line)
    # 3. 가장 크게 벗어난 1장
    dev = [d for d in data["due"] if d["timing"] == "deviated"]
    if dev:
        w = max(dev, key=lambda d: (d["beyond_d"], d["late_d"] / d["interval_d"], -d["card"]))
        line = (f"가장 크게 벗어난 '{w['text']}' 카드는 {w['interval_d']}일 간격인데"
                f" {w['elapsed_d']}일 만이라 마지노선을 {w['beyond_d']}일 넘겼")
        if w["missed_days"]:
            line += f"고, {_ko_days(w['missed_days'])} 세션이 없던 것이 원인입니다"
        else:
            line += "습니다"
        if len(dev) > 1:
            line += f"(다른 이탈 {len(dev) - 1}장)"
        out.append(line + ".")
    # 4. 다음 마지노선
    dl, nd = data["deadline"], data["next_due"]
    if dl:
        out.append(f"다음 마지노선은 {_ko_md(dl['date'])}이고, 넘기면 {dl['count']}장이 이탈합니다.")
    elif nd:
        out.append(f"다음 예정은 {_ko_md(nd['date'])}, {nd['count']}장입니다.")
    elif data["selected"]:
        out.append("오늘 대상을 모두 하면 남는 마지노선은 없습니다.")
    # 5. 오늘 목표
    parts = []
    if data["selected"]:
        parts.append(f"복습 {len(data['selected'])}장")
    if data["use_in_chat"]:
        parts.append("잡담에서 " + ", ".join(f"'{t}'" for t in data["use_in_chat"]) + " 쓰기")
    if not parts:
        parts.append("잡담")
    parts.append(_new_card_phrase(data, cfg))
    out.append("오늘 목표는 " + ", ".join(parts) + "입니다.")
    return out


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
    out = [f"오늘의 복습 브리핑 {_ko_day(today)}",
           "말로 읽을 요약: " + " ".join(data["summary"]),
           "",
           "자세히:"]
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
            own = f"  [{OWN_KO}]" if d["own"] else ""
            out.append(f"   [{mark}] #{d['card']} {d['text']} | {d['cue_ko']}{own}{prob}")
            out.append(f"         계획 {d['interval_d']}일 간격, 실제 경과 {d['elapsed_d']}일,"
                       f" {_late_phrase(d)}")
            if d["own"]:
                out.append(f"         {OWN_KO}: {d['example']} (덩어리 채점 뒤 한 번 소리 내어 말하기)")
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
    if data["chat_targets"]:
        goal += ", 잡담에서 " + ", ".join(
            f"'{t['text']}'" + ("" if t["from"] == "today" else f" (예정 {t['due_on'][5:]})")
            for t in data["chat_targets"]) + " 쓰기 (잡담에서 아직 안 쓴 카드 먼저)"
    goal += f", 새 카드 {_usual(data['usual_new_per_day'])}, 오늘 {data['new_card_allowance']}장까지"
    if data["new_card_blocked_by_backlog"]:
        goal += f" (복습이 {rc.max_reviews_per_session}장을 넘어 새 카드 없음)"
    out.append(goal + ".")
    out.append(f"{rc.forecast_days}일 예정: {_forecast_line(data['forecast'])}")
    return "\n".join(out)


# ---------- plan export ----------

PLAN_FILE = "review-plan.md"
RESULT_FORMAT = "날짜 | #카드번호 | 통과·힌트·실패 | 복습·대화"


def rules_digest(rc: ReviewConfig) -> list[str]:
    ivl = "·".join(map(str, rc.intervals_d))
    tol = "·".join(f"+{t}" for t in rc.tolerance_d)
    n = len(rc.intervals_d)
    back = rc.intervals_d[max(0, n - 2)]
    last = rc.intervals_d[-1]
    return [
        "날짜는 모두 한국 시간(KST) 달력 날짜입니다.",
        f"규칙: 간격 {ivl}일, 허용 지연 {tol}일. 예정일 = 마지막 복습일 + 간격. 마지노선 = 예정일 + 허용 지연.",
        f"- 통과: 언제나 한 칸 위 (늦게 통과해도 한 칸). {last}일 단계 통과 = 졸업, 단 승인 뒤 그날까지"
        f" 잡담에서 쓴 기록이 있어야 함. 없으면 {last}일 단계 그대로 (예정 = 복습일 + {last}).",
        "- 힌트: 같은 간격 다시. 실패: 1일 간격으로, 누적 실패 +1. 새 예정일 = 복습일 + 새 간격.",
        f"- 이른 복습: 경과일 < 간격×{rc.early_credit_ratio:g} 이면 기록만 (실패는 반영)."
        " 잡담에서 스스로 쓴 덩어리 = 통과 (같은 규칙), 졸업 조건을 채움.",
        f"- 문제 카드: 누적 실패 {rc.leech_lapses}회 또는 복습 힌트 {rc.leech_hint_streak}번 연속.",
        f"- 한 세션 {rc.max_reviews_per_session}장, 상대 지연(지연일÷간격) 큰 순."
        f" 대상이 {rc.max_reviews_per_session}장을 넘는 날은 새 카드 0장."
        f" 졸업 점검 실패 = {back}일 간격으로.",
        "- 다음 블록 전까지는 이 규칙으로 손 계산하되, 도구 계산이 손 계산보다 우선입니다"
        " (새로 내보낸 블록이 덮어씀).",
        f"결과 기록 형식 (세션 끝에 한 줄씩): {RESULT_FORMAT}"
        "  예: 2026-12-14 | #3 | 통과 | 복습. 새 카드는 승인한 날짜와 함께 적습니다.",
        "표시: 잡담 아직 = 잡담에서 아직 안 씀 (잡담 목표로 먼저 고름), 문제 = 문제 카드,"
        f" {OWN_KO} = 내가 한 말을 다듬은 카드: 덩어리를 채점한 뒤 {OWN_KO} 전체를 한 번 소리 내어 말함"
        " (문장은 전체 목록 마지막 열).",
    ]


def plan_export(conn: sqlite3.Connection, today: date, cfg: Config, full: bool = False) -> str:
    """계획 블록 (설계 7-1, 7-2).

    full: 진행 중인 카드 전체, 예정일·번호 순, 크기 한도 없음 (프로젝트 파일 review-plan.md 용).
    기본: 기억용 축약본. 밀린 카드와 plan_days 일 뒤까지 예정, 예정일·번호 순, 4KB 이내.
    잘리면 "몇 월 며칠 예정분까지 빠짐없음"과 크기 한도로 뺀 장수를 적는다.
    """
    rc = cfg.review
    rows = active_cards(conn)
    items = [(r["id"], state_from_row(r)) for r in rows]
    by_id = {r["id"]: r for r in rows}
    used = conversation_used(conn)
    problems = problem_cards(conn, rc)
    active = sorted(((cid, st) for cid, st in items if not st.graduated and st.due is not None),
                    key=lambda x: (x[1].due, x[0]))
    horizon = today + timedelta(days=rc.plan_days)
    cands = active if full else [(c, st) for c, st in active if st.due <= horizon]

    kind = "전체 목록, 프로젝트 파일 " + PLAN_FILE + " 용" if full else "기억용 축약본"
    cmd = "smalltalk plan export" + (" --full" if full else "")
    head = [PLAN_START,
            f"## 복습 계획 ({cmd}, {today.isoformat()} 기준, {kind})",
            "이 구간은 도구 출력으로 통째로 바꿉니다. 손으로 고치지 않습니다.",
            *rules_digest(rc)]
    cols = "번호 | 덩어리 | 단서 | 간격 | 마지막 복습 | 예정 | 마지노선 | 표시"
    n_overdue = sum(1 for _, st in active if st.due < today)
    fc = S.forecast([st for _, st in items], today, rc.forecast_days)
    tail = [f"{rc.forecast_days}일 예정 수 (첫날은 밀린 카드 포함): "
            + " ".join(f"{_md(d)}:{n}" for d, n in fc)]
    grads = sum(1 for _, st in items if st.graduated)
    if grads:
        tail.append(f"졸업 {grads}장 (정기 복습 없음, 주간 점검에서 1장씩 확인).")
    tail.append(PLAN_END)

    def row(cid: int, st: S.CardState) -> str:
        r = by_id[cid]
        last = _md(st.last_reviewed) if st.last_reviewed else f"승인 {_md(st.approved_on)}"
        text, cue = (" ".join(r["text"].split()), " ".join(r["cue_ko"].split())) if full else (
            _short(r["text"], 40), _short(r["cue_ko"], 40))
        own = r["item_kind"] == "own"
        marks = (([] if cid in used else ["잡담 아직"]) + (["문제"] if cid in problems else [])
                 + ([OWN_KO] if own else []))
        line = (f"#{cid} | {text} | {cue} | {S.interval(rc, st.step)}일 | {last} | {_md(st.due)}"
                f" | {_md(S.deadline(st, rc))} | {', '.join(marks) or '-'}")
        if full and own:  # 내 문장 카드만 마지막 열에 다듬은 문장(예문)
            line += f" | {' '.join(r['example'].split())}"
        return line

    if full:
        if active:
            head.append(f"진행 중인 카드 전체 {len(active)}장 (오늘 기준 밀린 카드 {n_overdue}장),"
                        f" 예정일 순. {cols} ({OWN_KO} 카드만 | {OWN_KO})")
        else:
            head.append("진행 중인 카드가 없습니다.")
        return "\n".join(head + [row(c, s) for c, s in active] + tail)

    def build(k: int) -> str:
        lines = list(head)
        shown = cands[:k]
        if k < len(cands):
            through = cands[k][1].due - timedelta(days=1)
        else:
            through = horizon
        rest = len(active) - k
        if active:
            lines.append(f"밀린 카드와 {_md(horizon)}까지 예정 {len(cands)}장 중 {k}장, 예정일 순. {cols}")
        else:
            lines.append(f"{_md(horizon)}까지 예정된 카드가 없습니다.")
        lines += [row(c, s) for c, s in shown]
        if active:
            after = (f"입니다. 그 뒤 예정 {rest}장은 생략" if rest
                     else "이고, 그 뒤 예정 카드는 없습니다")
            lines.append(f"이 목록은 {_md(through)} 예정분까지{after}"
                         f" (크기 한도로 뺀 카드 {len(cands) - k}장). 전체: {PLAN_FILE}")
        return "\n".join(lines + tail)

    k = min(len(cands), rc.plan_max_rows)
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
    # 카드 종류별 통과율: 전체 기간, 반영된 복습(review)만 (설계 11장)
    kind_pass = {k: [0, 0] for k in ("stuck", "own")}
    for r in conn.execute(
            "SELECT COALESCE(i.kind, 'stuck') AS item_kind, l.result FROM review_log l"
            " JOIN card k ON k.id = l.card_id JOIN chunk c ON c.id = k.chunk_id"
            " LEFT JOIN stuck_item i ON i.id = c.source_item_id"
            " WHERE l.source = 'review' AND l.counted = 1"):
        kind_pass[r["item_kind"]][0] += 1
        kind_pass[r["item_kind"]][1] += r["result"] == "pass"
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
        "pass_by_item_kind_all_time": [
            {"kind": k, "label": KIND_LABEL[k], "n": n_, "pass": p,
             "rate": round(p / n_, 3) if n_ else None}
            for k, (n_, p) in kind_pass.items()],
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
    out.append("   카드 종류별 통과율 (전체 기간, 복습만): " + ", ".join(
        f"{k['label']} {_rate(k)}" for k in data["pass_by_item_kind_all_time"]))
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
