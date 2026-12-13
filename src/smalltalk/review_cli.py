"""3단계 명령: review apply | review log, today, plan export, week."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import briefing, review
from . import schedule as S
from .cards import CardError
from .config import Config

COMMANDS = ("review", "today", "plan", "week")


def add_parsers(sub) -> None:
    rv = sub.add_parser("review", help="복습 결과 저장과 이력").add_subparsers(
        dest="review_cmd", required=True)
    ap = rv.add_parser("apply", help="복습 결과 JSON 저장")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("file", nargs="?", help="JSON 파일 경로, - 는 표준 입력")
    src.add_argument("--clipboard", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    rv.add_parser("recompute", help="[review] 설정을 바꾼 뒤 모든 카드 일정 다시 계산")
    lg = rv.add_parser("log", help="복습 이력")
    lg.add_argument("--card", type=int)
    lg.add_argument("--json", action="store_true")

    td = sub.add_parser("today", help="오늘의 복습 브리핑")
    td.add_argument("--date", help="기준 날짜 YYYY-MM-DD (기본: 오늘)")
    td.add_argument("--json", action="store_true")

    pl = sub.add_parser("plan", help="복습 계획").add_subparsers(dest="plan_cmd", required=True)
    pe = pl.add_parser("export", help="계획 블록 (기본: 기억용 축약본, --full: 프로젝트 파일용 전체)")
    pe.add_argument("--date", help="기준 날짜 YYYY-MM-DD (기본: 오늘)")
    pe.add_argument("--full", action="store_true",
                    help="진행 중인 카드 전체, 크기 한도 없음 (english/review-plan.md 용)")
    pe.add_argument("--out", type=Path)

    wk = sub.add_parser("week", help="주간 점검 (기준 날짜까지 7일)")
    wk.add_argument("--date", help="마지막 날 YYYY-MM-DD (기본: 오늘)")
    wk.add_argument("--json", action="store_true")


def _day(s: str | None, today: date) -> date:
    if not s:
        return today
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise CardError(f"날짜 형식이 아닙니다: {s} (YYYY-MM-DD)") from None


def run(args: argparse.Namespace, conn, cfg: Config, today: date | None = None) -> int:
    today = today or date.today()
    rc = cfg.review
    try:
        S.check_config(rc)
        if args.cmd == "review":
            if args.review_cmd == "apply":
                if args.clipboard:
                    from .clipboard import read_clipboard
                    raw = read_clipboard()
                elif args.file == "-":
                    raw = sys.stdin.read()
                else:
                    raw = Path(args.file).read_text(encoding="utf-8-sig")
                try:
                    doc = json.loads(raw)
                except json.JSONDecodeError as e:
                    print(f"JSON 을 읽을 수 없습니다: {e}", file=sys.stderr)
                    return 2
                res = review.apply_reviews(conn, doc, today, rc, args.dry_run)
                if not res.ok:
                    print(f"적용하지 않았습니다 (오류 {len(res.errors)}개).")
                    for e in res.errors:
                        print(f"  {e}")
                    return 2
                print("확인만 했습니다 (저장 안 함)." if args.dry_run else "적용했습니다.")
                for line in res.lines:
                    print(f"  {line}")
                if not args.dry_run:
                    print("계획 새로 내보내기: smalltalk plan export --full (english/review-plan.md),"
                          " smalltalk plan export (기억 블록)")
                return 0
            if args.review_cmd == "recompute":
                print(f"다시 계산했습니다: 카드 {review.recompute_all(conn, rc)}장")
                return 0
            rows = review.log_rows(conn, args.card)
            if args.json:
                print(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=2))
                return 0
            if not rows:
                print("복습 기록이 없습니다.")
                return 0
            for r in rows:
                note = f"  메모: {r['note']}" if r["note"] else ""
                print(f"{r['reviewed_on']}  카드 #{r['card_id']} {r['text']}  "
                      f"{S.SOURCE_KO[r['source']]} {S.RESULT_KO[r['result']]}: "
                      f"{review.describe_row(r, conn, rc)}{note}")
            return 0

        if args.cmd == "today":
            data = briefing.today_data(conn, _day(args.date, today), cfg)
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                print(briefing.today_text(data, cfg))
            return 0

        if args.cmd == "plan":
            out = briefing.plan_export(conn, _day(args.date, today), cfg, full=args.full)
            if args.out:
                args.out.write_text(out + "\n", encoding="utf-8")
                print(f"저장했습니다: {args.out} ({len(out.encode('utf-8'))}바이트)")
            else:
                print(out)
            return 0

        if args.cmd == "week":
            data = briefing.week_data(conn, _day(args.date, today), cfg)
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                print(briefing.week_text(data, cfg))
            return 0
    except (CardError, S.ScheduleError) as e:
        print(str(e), file=sys.stderr)
        return 2
    return 1
