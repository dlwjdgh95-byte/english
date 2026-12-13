"""3단계 명령: review apply | review log, today, plan export, week, sync."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

from . import briefing, review
from . import schedule as S
from .cards import CardError
from .cards_cli import command_day
from .config import Config, home_dir

COMMANDS = ("review", "today", "plan", "week", "sync")
BACKUP_KEEP = 7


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
                    help="진행 중인 카드 전체, 크기 한도 없음 (review-plan.md 용)")
    pe.add_argument("--out", type=Path)

    wk = sub.add_parser("week", help="주간 점검 (기준 날짜까지 7일)")
    wk.add_argument("--date", help="마지막 날 YYYY-MM-DD (기본: 오늘)")
    wk.add_argument("--json", action="store_true")

    sy = sub.add_parser("sync", help="세션 뒤 한 번에: DB 백업, 결과 저장(있으면), 계획 두 가지 파일로 내보내기")
    src = sy.add_mutually_exclusive_group()
    src.add_argument("file", nargs="?", help="복습 결과 JSON 파일 경로, - 는 표준 입력")
    src.add_argument("--clipboard", action="store_true")
    sy.add_argument("--date", help="기준 날짜 YYYY-MM-DD (기본: 오늘)")


def _day(s: str | None, today: date) -> date:
    if not s:
        return today
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise CardError(f"날짜 형식이 아닙니다: {s} (YYYY-MM-DD)") from None


def _apply_doc(args: argparse.Namespace, conn, today: date, rc, dry_run: bool) -> int:
    """review apply 와 sync 가 함께 쓰는 결과 문서 읽기와 저장. 성공 0, 오류 2."""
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
    res = review.apply_reviews(conn, doc, today, rc, dry_run)
    if not res.ok:
        print(f"적용하지 않았습니다 (오류 {len(res.errors)}개).")
        for e in res.errors:
            print(f"  {e}")
        return 2
    print("확인만 했습니다 (저장 안 함)." if dry_run else "적용했습니다.")
    for line in res.lines:
        print(f"  {line}")
    return 0


def _backup(conn, cfg: Config, today: date) -> Path:
    """sqlite3 백업 API 로 <backup_dir>/smalltalk-YYYY-MM-DD.db (같은 날은 덮어씀), 최신 7개만 남김."""
    bdir = Path(cfg.sync.backup_dir) if cfg.sync.backup_dir else home_dir() / "backup"
    bdir.mkdir(parents=True, exist_ok=True)
    dest = bdir / f"smalltalk-{today.isoformat()}.db"
    b = sqlite3.connect(dest)
    try:
        conn.backup(b)
    finally:
        b.close()
    for old in sorted(bdir.glob("smalltalk-????-??-??.db"))[:-BACKUP_KEEP]:
        old.unlink()
    return dest


def run(args: argparse.Namespace, conn, cfg: Config, today: date | None = None) -> int:
    today = today or date.today()
    rc = cfg.review
    try:
        S.check_config(rc)
        if args.cmd == "review":
            if args.review_cmd == "apply":
                code = _apply_doc(args, conn, today, rc, args.dry_run)
                if code == 0 and not args.dry_run:
                    print("계획 새로 내보내기: smalltalk plan export --full (review-plan.md),"
                          " smalltalk plan export (기억 블록)")
                return code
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

        if args.cmd == "sync":
            day = command_day(args.date, today)
            print(f"백업했습니다: {_backup(conn, cfg, today)}")
            if args.file or args.clipboard:
                code = _apply_doc(args, conn, day, rc, False)
                if code:
                    return code
            for name, full in (("review-plan.md", True), ("review-plan-compact.md", False)):
                out = home_dir() / name
                out.write_text(briefing.plan_export(conn, day, cfg, full=full) + "\n", encoding="utf-8")
                print(f"저장했습니다: {out}")
            print("review-plan.md 는 프로젝트 파일 review-plan.md 로 올리고,"
                  " review-plan-compact.md 로 프로젝트 기억의 계획 블록을 통째로 바꾸세요.")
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
