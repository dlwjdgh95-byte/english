"""3단계 복습 일정: 간격 사다리 + 허용 구간 (docs/daily-schedule-design.md 4장).

DB 를 모르는 순수 함수만 둔다. 날짜는 모두 달력 날짜(date)이고 시간대는 다루지 않는다.
단계는 1..n (n = 간격 수, 기본 5). n+1 은 졸업(정기 복습 없음)이다.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Iterable, NamedTuple, Sequence

from .config import ReviewConfig

RESULTS = ("pass", "hint", "fail")
SOURCES = ("review", "conversation", "spot_check")
SOURCE_ORDER = {s: i for i, s in enumerate(SOURCES)}  # 같은 날이면 복습 → 대화 → 점검 순
TIMINGS = ("early", "on_time", "tolerated", "deviated")

RESULT_KO = {"pass": "통과", "hint": "힌트", "fail": "실패"}
SOURCE_KO = {"review": "복습", "conversation": "대화", "spot_check": "졸업 점검"}
TIMING_KO = {"early": "이른 복습", "on_time": "정시", "tolerated": "허용 지연",
             "deviated": "이탈", None: "-"}


class ScheduleError(Exception):
    """규칙상 적용할 수 없는 복습 결과."""


class Entry(NamedTuple):
    day: date
    source: str
    result: str


@dataclass(frozen=True)
class CardState:
    step: int                    # 1..n, n+1 = 졸업
    due: date | None             # 졸업이면 None
    last_reviewed: date | None   # 마지막으로 일정에 반영된 복습일
    lapses: int
    status: str                  # new | learning | graduated
    approved_on: date

    @property
    def anchor(self) -> date:
        """경과일 기준일: 마지막으로 반영된 복습일, 없으면 승인일."""
        return self.last_reviewed or self.approved_on

    @property
    def graduated(self) -> bool:
        return self.status == "graduated"


@dataclass(frozen=True)
class Outcome:
    day: date
    source: str
    result: str
    step_before: int
    step_after: int
    scheduled_interval_d: int | None  # 복습 전 단계의 간격 (졸업 카드는 None)
    tolerance_d: int | None
    due_on: date | None               # 복습 전 예정일
    elapsed_d: int
    late_d: int | None
    timing: str | None                # 졸업 점검은 None
    counted: bool                     # 일정에 반영했는가 (False = 기록만)
    state: CardState                  # 복습 후 상태


def n_steps(cfg: ReviewConfig) -> int:
    return len(cfg.intervals_d)


def interval(cfg: ReviewConfig, step: int) -> int:
    return cfg.intervals_d[min(step, n_steps(cfg)) - 1]


def tolerance(cfg: ReviewConfig, step: int) -> int:
    return cfg.tolerance_d[min(step, n_steps(cfg)) - 1]


def classify(late: int, tol: int) -> str:
    if late < 0:
        return "early"
    if late == 0:
        return "on_time"
    return "tolerated" if late <= tol else "deviated"


def beyond_tolerance(late: int | None, tol: int | None) -> int:
    if late is None or tol is None:
        return 0
    return max(0, late - tol)


def initial_state(approved_on: date) -> CardState:
    """승인한 카드: 1단계, 다음 복습은 승인 다음 날."""
    return CardState(1, approved_on + timedelta(days=1), None, 0, "new", approved_on)


def check_config(cfg: ReviewConfig) -> None:
    if not cfg.intervals_d or len(cfg.intervals_d) != len(cfg.tolerance_d):
        raise ScheduleError("[review] intervals_d 와 tolerance_d 는 길이가 같아야 합니다")


# ---------- 한 번의 복습 ----------

def apply_review(state: CardState, day: date, source: str, result: str,
                 cfg: ReviewConfig, used_in_conversation: bool = False) -> Outcome:
    """복습 하나를 적용한 결과. 규칙 위반이면 ScheduleError.

    used_in_conversation: 승인일부터 이 복습일까지(당일 포함) 잡담에서 쓴 기록이 있는가.
    마지막 단계 통과를 졸업으로 인정할지 정한다 (설계 4-1). 대화 기록 자신은 늘 해당한다.
    """
    if source not in SOURCES:
        raise ScheduleError(f"출처는 {', '.join(SOURCES)} 중 하나입니다")
    if result not in RESULTS:
        raise ScheduleError(f"결과는 {', '.join(RESULTS)} 중 하나입니다")
    if source == "conversation" and result != "pass":
        raise ScheduleError("대화에서 쓴 기록(conversation)은 결과가 pass 뿐입니다")
    if day < state.approved_on:
        raise ScheduleError(f"승인일({state.approved_on}) 이전 날짜입니다")
    n = n_steps(cfg)
    elapsed = (day - state.anchor).days

    if state.graduated:
        if source == "conversation":  # 졸업 뒤 잡담에서 쓴 것은 기록만
            return Outcome(day, source, result, state.step, state.step, None, None, None,
                           elapsed, None, None, False, state)
        if source != "spot_check":
            raise ScheduleError("졸업한 카드의 복습은 spot_check 로 기록합니다"
                                " (잡담에서 쓴 것은 conversation)")
        new = state
        counted = result != "hint"  # 힌트는 변화 없음
        if result == "pass":
            new = replace(state, last_reviewed=day)
        elif result == "fail":  # 14일 단계(마지막에서 두 번째)로 되돌림
            back = max(1, n - 1)
            new = replace(state, step=back, due=day + timedelta(days=interval(cfg, back)),
                          last_reviewed=day, lapses=state.lapses + 1, status="learning")
        return Outcome(day, source, result, state.step, new.step, None, None, None, elapsed,
                       None, None, counted, new)

    if source == "spot_check":
        raise ScheduleError("spot_check 는 졸업한 카드에만 씁니다")
    ivl, tol = interval(cfg, state.step), tolerance(cfg, state.step)
    assert state.due is not None
    late = (day - state.due).days
    timing = classify(late, tol)

    def out(new: CardState, counted: bool) -> Outcome:
        return Outcome(day, source, result, state.step, new.step, ivl, tol, state.due, elapsed,
                       late, timing, counted, new)

    # 이른 복습: 경과일이 간격의 절반 미만이면 기록만 (실패는 언제나 반영)
    if timing == "early" and result != "fail" and elapsed < cfg.early_credit_ratio * ivl:
        return out(state, False)

    if result == "fail":
        step, lapses = 1, state.lapses + 1
    elif result == "hint":
        step, lapses = state.step, state.lapses
    else:  # 통과는 늦게 했더라도 언제나 한 칸 (설계 4-2)
        step, lapses = state.step + 1, state.lapses
        if step > n and not (used_in_conversation or source == "conversation"):
            step = n  # 졸업 보류: 잡담에서 쓴 기록이 없으면 마지막 간격으로 다시
    if step > n:
        new = CardState(n + 1, None, day, lapses, "graduated", state.approved_on)
    else:
        new = CardState(step, day + timedelta(days=interval(cfg, step)), day, lapses,
                        "learning", state.approved_on)
    return out(new, True)


def sort_entries(entries: Iterable[Entry]) -> list[Entry]:
    return sorted(entries, key=lambda e: (e.day, SOURCE_ORDER.get(e.source, 99)))


def replay(approved_on: date, entries: Sequence[Entry], cfg: ReviewConfig
           ) -> tuple[CardState, list[tuple[Entry, Outcome]]]:
    """승인 상태에서 기록을 (날짜, 출처) 순서로 다시 적용한다. 넣은 순서와 무관하게 같은 결과.

    졸업 조건(잡담 사용)은 기록 전체에서 "그 복습일 당일까지의 대화 기록"으로 본다.
    """
    state = initial_state(approved_on)
    outs = []
    conv_days = sorted(e.day for e in entries if e.source == "conversation")
    for e in sort_entries(entries):
        used = bool(conv_days) and approved_on <= conv_days[0] <= e.day
        try:
            o = apply_review(state, e.day, e.source, e.result, cfg, used)
        except ScheduleError as err:
            raise ScheduleError(f"{e.day} {e.source}: {err}") from None
        outs.append((e, o))
        state = o.state
    return state, outs


# ---------- 문제 카드 ----------

PROBLEM_KO = {"lapses": "누적 실패 {n}회", "hint_streak": "힌트 {k}번 연속"}


def problem_reasons(lapses: int, recent_review_results: Sequence[str], cfg: ReviewConfig
                    ) -> list[str]:
    """문제 카드인 이유 (설계 4-2, 4-4). 비어 있으면 문제 카드가 아니다.

    recent_review_results: 일정에 반영된 review 출처 결과, 최근 것부터.
    """
    out = []
    if lapses >= cfg.leech_lapses:
        out.append("lapses")
    k = cfg.leech_hint_streak
    if k > 0 and len(recent_review_results) >= k and all(
            r == "hint" for r in recent_review_results[:k]):
        out.append("hint_streak")
    return out


def problem_text(reasons: Sequence[str], lapses: int, cfg: ReviewConfig) -> str:
    return ", ".join(PROBLEM_KO[r].format(n=lapses, k=cfg.leech_hint_streak) for r in reasons)


# ---------- 오늘 ----------

def is_due(state: CardState, today: date) -> bool:
    return not state.graduated and state.due is not None and state.due <= today


def due_info(state: CardState, today: date, cfg: ReviewConfig) -> dict:
    ivl, tol = interval(cfg, state.step), tolerance(cfg, state.step)
    late = (today - state.due).days if state.due else None
    return {"interval_d": ivl, "tolerance_d": tol, "elapsed_d": (today - state.anchor).days,
            "late_d": late, "timing": classify(late, tol) if late is not None else None,
            "beyond_d": beyond_tolerance(late, tol), "deadline": deadline(state, cfg)}


def deadline(state: CardState, cfg: ReviewConfig) -> date | None:
    """마지노선: 예정일 + 허용 지연. 이날까지 복습하면 이탈이 아니다."""
    if state.graduated or state.due is None:
        return None
    return state.due + timedelta(days=tolerance(cfg, state.step))


def _urgency(state: CardState, today: date, cfg: ReviewConfig) -> tuple:
    ivl = interval(cfg, state.step)
    return (-(today - state.due).days / ivl, ivl)


def select_today(items: Sequence[tuple[int, CardState]], today: date, cfg: ReviewConfig
                 ) -> tuple[list[int], list[int]]:
    """오늘 대상: 상대 지연(지연일 ÷ 간격) 큰 순, 간격 짧은 순, id 순으로 한 세션 분량만."""
    due = [(cid, st) for cid, st in items if is_due(st, today)]
    due.sort(key=lambda x: (*_urgency(x[1], today, cfg), x[0]))
    ids = [cid for cid, _ in due]
    k = cfg.max_reviews_per_session
    return ids[:k], ids[k:]


def new_card_allowance(due_count: int, approved_today: int, max_new_per_day: int,
                       cfg: ReviewConfig) -> int:
    """오늘 승인할 수 있는 새 카드 수. 복습 대상이 한 세션 분량을 넘으면 0."""
    if due_count > cfg.max_reviews_per_session:
        return 0
    return max(0, max_new_per_day - approved_today)


@dataclass(frozen=True)
class Deadline:
    date: date
    card_ids: list[int]

    @property
    def count(self) -> int:
        return len(self.card_ids)


def next_deadline(items: Sequence[tuple[int, CardState]], today: date, reviewed_today: set[int],
                  cfg: ReviewConfig) -> Deadline | None:
    """다음 세션 마지노선.

    오늘 고른 카드(reviewed_today)는 오늘 복습한다고 보고 뺀다. 남은 진행 중 카드 가운데
    마지노선(예정일 + 허용 지연)이 내일 이후인 것만 본다 (오늘이 마지노선인데 오늘 하지 않는
    카드는 다음 세션으로 지킬 수 없음). 그중 가장 이른 날짜와, 그날까지 세션이 없으면
    다음 날 이탈하는 카드(마지노선이 바로 그날인 카드)를 돌려준다.
    """
    best: date | None = None
    ids: list[int] = []
    for cid, st in sorted(items, key=lambda x: x[0]):
        if cid in reviewed_today:
            continue
        dl = deadline(st, cfg)
        if dl is None or dl <= today:
            continue
        if best is None or dl < best:
            best, ids = dl, [cid]
        elif dl == best:
            ids.append(cid)
    return Deadline(best, ids) if best else None


def next_due(items: Sequence[tuple[int, CardState]], today: date) -> tuple[date, int] | None:
    """오늘 이후 가장 이른 예정일과 그날 예정 카드 수."""
    days = [st.due for _, st in items if not st.graduated and st.due and st.due > today]
    if not days:
        return None
    first = min(days)
    return first, days.count(first)


def forecast(states: Iterable[CardState], start: date, days: int) -> list[tuple[date, int]]:
    """start 부터 days 일 동안 날짜별 예정 수. start 이전에 밀린 카드는 첫날에 넣는다."""
    c: Counter = Counter()
    for st in states:
        if st.graduated or st.due is None:
            continue
        c[max(st.due, start)] += 1
    return [(start + timedelta(days=i), c.get(start + timedelta(days=i), 0)) for i in range(days)]


# ---------- 주간 점검 ----------

BUCKETS = ((1, "0-1"), (3, "2-3"), (7, "4-7"), (14, "8-14"), (30, "15-30"))


def elapsed_bucket(days: int) -> str:
    for hi, label in BUCKETS:
        if days <= hi:
            return label
    return "31+"


BUCKET_LABELS = [label for _, label in BUCKETS] + ["31+"]


@dataclass(frozen=True)
class Suggestion:
    step: int
    interval_d: int
    passes: int
    n: int
    kind: str  # shorten | lengthen | insufficient | in_band | outside_band
    new_interval_d: int | None = None

    @property
    def rate(self) -> float | None:
        return self.passes / self.n if self.n else None


def interval_suggestion(step: int, passes: int, n: int, cfg: ReviewConfig) -> Suggestion:
    """정시 복습(이탈 제외) 통과율로 간격 조정 제안. 제안만 하고 설정은 바꾸지 않는다."""
    ivl = interval(cfg, step)
    rate = passes / n if n else 0.0
    if n >= cfg.adjust_min_reviews and rate < cfg.shorten_below:
        return Suggestion(step, ivl, passes, n, "shorten", max(1, round(ivl * 0.7)))
    if n >= cfg.lengthen_min_reviews and rate > cfg.lengthen_above:
        return Suggestion(step, ivl, passes, n, "lengthen", max(ivl + 1, round(ivl * 1.4)))
    if n < cfg.adjust_min_reviews or rate > cfg.lengthen_above:
        return Suggestion(step, ivl, passes, n, "insufficient")
    if 0.80 <= rate <= 0.90:
        return Suggestion(step, ivl, passes, n, "in_band")
    return Suggestion(step, ivl, passes, n, "outside_band")
