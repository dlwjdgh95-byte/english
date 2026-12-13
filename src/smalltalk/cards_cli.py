"""2단계 명령: status, stuck, apply, card, chunks."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from . import cards
from .config import Config

REPORT_STEPS = ('진행 순서: 뜻 확인 → "다시 말해 보세요" → 그다음에 자연스러운 표현 → 덩어리와 카드 초안\n'
                "(다시 말하기 기록이 없는 항목에는 교정문을 저장할 수 없습니다."
                " 내 문장 항목은 다시 말하기가 선택이고 다듬은 문장이 필요합니다)")
SOURCE_LABEL = {"audio": "녹음", "chat": "채팅", "manual": "직접"}
DATE_HELP = ("이 명령의 '오늘' YYYY-MM-DD (기본: 오늘). 아침에 말로 승인한 카드를 나중에 넣을 때."
             " 승인일·고른 날짜와 하루 상한을 이 날짜로 계산합니다")


def add_parsers(sub) -> None:
    sub.add_parser("status", help="오늘 할 일 현황")

    st = sub.add_parser("stuck", help="막힌 문장 고르기").add_subparsers(dest="stuck_cmd", required=True)
    ls = st.add_parser("list", help="고를 후보")
    ls.add_argument("--session", type=int)
    ls.add_argument("--top", type=int, default=10)
    ls.add_argument("--all", action="store_true")
    ls.add_argument("--json", action="store_true")
    se = st.add_parser("select", help="문장 번호로 고르기")
    se.add_argument("--session", type=int, required=True)
    se.add_argument("idx", type=int, nargs="+")
    ad = st.add_parser("add", help="녹음 밖 문장 추가 (영어만)")
    ad.add_argument("--source", choices=["chat", "manual"], required=True)
    ad.add_argument("--text", required=True)
    ad.add_argument("--said-on")
    ad.add_argument("--session", type=int)
    dr = st.add_parser("drop", help="고른 문장 버리기")
    dr.add_argument("item", type=int, nargs="+")
    sh = st.add_parser("show", help="고른 문장 작업 목록")
    sh.add_argument("item", type=int, nargs="*")
    sh.add_argument("--json", action="store_true")

    ap = sub.add_parser("apply", help="교정·덩어리·단서 JSON 저장")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("file", nargs="?", help="JSON 파일 경로, - 는 표준 입력")
    src.add_argument("--clipboard", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--date", help=DATE_HELP)

    cd = sub.add_parser("card", help="카드").add_subparsers(dest="card_cmd", required=True)
    cl = cd.add_parser("list")
    cl.add_argument("--status", choices=["draft", "new", "learning", "graduated", "all"],
                    default="draft")
    cl.add_argument("--json", action="store_true")
    ca = cd.add_parser("approve")
    ca.add_argument("card", type=int, nargs="+")
    ca.add_argument("--date", help=DATE_HELP)
    cx = cd.add_parser("discard")
    cx.add_argument("card", type=int, nargs="+")
    ce = cd.add_parser("edit")
    ce.add_argument("card", type=int)
    ce.add_argument("--chunk")
    ce.add_argument("--example")
    ce.add_argument("--kind")

    ch = sub.add_parser("chunks", help="덩어리 내보내기").add_subparsers(dest="chunks_cmd", required=True)
    ex = ch.add_parser("export")
    ex.add_argument("--days", type=int)
    ex.add_argument("--max", type=int)
    ex.add_argument("--format", choices=["memory", "json"], default="memory")
    ex.add_argument("--out", type=Path)


def _ts(s: float) -> str:
    return f"{int(s // 60):02d}:{s % 60:04.1f}"


def _print_items(rows) -> None:
    print(REPORT_STEPS)
    for r in rows:
        where = SOURCE_LABEL[r["source"]]
        if r["kind"] == "own":
            where = f"{cards.KIND_KO['own']}, {where}"
        if r["session_id"]:
            where += f", 세션 {r['session_id']}"
        print(f"\n#{r['id']}  [{where}, {r['said_on']}]  상태: {r['status']}")
        print(f"  원문: {r['original_text']}")
        retry = r["retry_text"] or ("(모르겠다고 함)" if r["retry_outcome"] == "gave_up" else "-")
        print(f"  뜻(한국어): {r['intended_meaning_ko'] or '-'}     다시 말하기: {retry}"
              f"     교정: {r['corrected_text'] or '-'}")


def _print_cards(rows, today_left: int) -> None:
    print(f"카드 {len(rows)}장  (오늘 승인 가능 {today_left}장)")
    for r in rows:
        src = f"  출처 #{r['source_item_id']}" if r["source_item_id"] else ""
        if r["item_kind"] == "own":
            src += f"  {cards.KIND_KO['own']}"
        print(f"카드 #{r['id']}  [{r['kind']}] {r['status']}{src}")
        print(f"  단서: {r['cue_ko']}")
        print(f"  덩어리: {r['text']}")
        print(f"  예문: {r['example']}")
        if r["status"] == "graduated":
            print(f"  일정: 졸업, 누적 실패 {r['lapses']}회")
        elif r["step"] is not None:
            print(f"  일정: {r['step']}단계, 다음 복습 {r['due_on']}, 누적 실패 {r['lapses']}회")


def command_day(s: str | None, today: date) -> date:
    """--date 값: 명령을 그 날짜에 한 것으로 본다. 미래 날짜는 거부."""
    if not s:
        return today
    try:
        d = date.fromisoformat(s)
    except ValueError:
        raise cards.CardError(f"날짜 형식이 아닙니다: {s} (YYYY-MM-DD)") from None
    if d > today:
        raise cards.CardError(f"미래 날짜입니다: {s} (오늘 {today.isoformat()})")
    return d


def run(args: argparse.Namespace, conn, cfg: Config, today: date | None = None) -> int:
    today = today or date.today()
    cc = cfg.cards
    try:
        if args.cmd == "status":
            s = cards.status_summary(conn, today, cc, cfg.review)
            print(f"오늘 {s['today']}")
            un = s["unpicked_sessions"]
            print("고르지 않은 세션: " + (", ".join(
                f"#{u['id']} ({u['started_at'][:16].replace('T', ' ')}, 후보 {u['n']}개)" for u in un)
                or "없음"))
            print("진행 중인 막힌 문장: " + (", ".join(f"#{i}" for i in s["open_items"]) or "없음"))
            print("카드 초안: " + (", ".join(f"#{i}" for i in s["draft_cards"]) or "없음"))
            if s["own_draft_cards"]:
                print("  내 문장 카드 " + ", ".join(f"#{i}" for i in s["own_draft_cards"])
                      + " 을 먼저 승인하세요 (위 목록도 내 문장 먼저)")
            print(f"오늘 복습: {s['due_reviews']}장"
                  + (f" (한 세션 {cfg.review.max_reviews_per_session}장 초과, 새 카드 0장)"
                     if s['due_reviews'] > cfg.review.max_reviews_per_session else "")
                  + "  → smalltalk today")
            print(f"오늘 남은 수: 문장 {s['remaining_select']}/{cc.max_selected_per_day},"
                  f" 새 카드 {s['remaining_new_cards']}/{cc.max_new_per_day}")
            return 0

        if args.cmd == "stuck":
            if args.stuck_cmd == "list":
                sid = args.session or cards.latest_session(conn)
                if sid is None:
                    print("분석한 잡담 세션이 없습니다.")
                    return 1
                cands = cards.list_candidates(conn, sid)
                left = cc.max_selected_per_day - cards.selected_today(conn, today)
                if args.json:
                    print(json.dumps({"session": sid, "remaining_today": left, "candidates": cands},
                                     ensure_ascii=False, indent=2))
                    return 0
                s = conn.execute("SELECT started_at FROM session WHERE id = ?", (sid,)).fetchone()
                print(f"세션 #{sid}  {s['started_at']}  막힘 후보 {len(cands)}개"
                      f"  (오늘 더 고를 수 있는 문장: {left}개)")
                print(f"3~5개를 골라 주세요:  smalltalk stuck select --session {sid} <번호...>\n")
                shown = cands if args.all else cands[:args.top]
                for c in shown:
                    mark = f"  [선택됨 #{c['item_id']}]" if c["item_id"] else ""
                    kinds = ", ".join(c["types"])
                    print(f"[{c['idx']:>2}] {_ts(c['start_s'])}  점수 {c['score']:.2f}"
                          + (f"  ({kinds})" if kinds else "") + mark)
                    if c["prev_text"]:
                        print(f"     앞: {c['prev_text']}")
                    print(f"     {c['rendered']}")
                    if c["ko_text"]:
                        print(f"     한국어로 들린 부분: {c['ko_text']}")
                if len(cands) > len(shown):
                    print(f"... 외 {len(cands) - len(shown)}개 (--all 로 전부 보기)")
                return 0
            if args.stuck_cmd == "select":
                ids, notes = cards.select_utterances(conn, args.session, args.idx, today, cc)
                for n in notes:
                    print(n)
                if ids:
                    print(f"골랐습니다: " + ", ".join(f"#{i}" for i in ids) + "\n")
                    _print_items(cards.item_rows(conn, ids))
                return 0
            if args.stuck_cmd == "add":
                from .text import has_hangul
                if has_hangul(args.text):
                    print("한글이 섞인 문장은 apply 의 new 항목으로 넣어 주세요.", file=sys.stderr)
                    return 2
                iid = cards.add_item(conn, args.source, args.text, today, cc,
                                     args.said_on, args.session)
                print(f"추가했습니다: #{iid}")
                return 0
            if args.stuck_cmd == "drop":
                print(f"버렸습니다: {cards.drop_items(conn, args.item)}개")
                return 0
            if args.stuck_cmd == "show":
                rows = cards.item_rows(conn, args.item or None)
                if args.json:
                    print(json.dumps([dict(r, kind_ko=cards.KIND_KO[r["kind"]]) for r in rows],
                                     ensure_ascii=False, indent=2))
                elif rows:
                    _print_items(rows)
                else:
                    print("진행 중인 막힌 문장이 없습니다.")
                return 0

        if args.cmd == "apply":
            day = command_day(args.date, today)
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
            res = cards.apply_doc(conn, doc, day, cc, args.dry_run)
            if not res.ok:
                print(f"적용하지 않았습니다 (오류 {len(res.errors)}개).")
                for e in res.errors:
                    print(f"  {e}")
                return 2
            print("확인만 했습니다 (저장 안 함)." if args.dry_run else "적용했습니다.")
            for line in res.lines:
                print(f"  {line}")
            if res.draft_ids and not args.dry_run:
                left = cards.remaining_new_cards(conn, day, cc, cfg.review)
                when = "오늘" if day == today else day.isoformat()
                opt = "" if day == today else f" --date {day.isoformat()}"
                print(f"승인: smalltalk card approve {' '.join(map(str, res.draft_ids))}{opt}"
                      f"   ({when} 승인 가능 {left}장)")
            return 0

        if args.cmd == "card":
            if args.card_cmd == "list":
                rows = cards.card_rows(conn, args.status)
                if args.json:
                    print(json.dumps([dict(r, kind_ko=cards.KIND_KO[r["item_kind"]]) for r in rows],
                                     ensure_ascii=False, indent=2))
                else:
                    _print_cards(rows, cards.remaining_new_cards(conn, today, cc, cfg.review))
                return 0
            if args.card_cmd == "approve":
                day = command_day(args.date, today)
                ok, notes = cards.approve_cards(conn, args.card, day, cc, cfg.review)
                for n in notes:
                    print(n)
                if ok:
                    when = "오늘" if day == today else day.isoformat()
                    print("승인했습니다: " + ", ".join(f"카드 #{i}" for i in ok)
                          + f"  ({when} {cards.approved_today(conn, day)}/{cc.max_new_per_day})")
                    first = day + timedelta(days=1)
                    print(f"첫 복습은 {first.isoformat()[5:]}"
                          + (" (내일)" if first == today + timedelta(days=1)
                             else " (오늘)" if first == today else "")
                          + "입니다. 계획 다시 내보내기: smalltalk plan export --full,"
                          " smalltalk plan export")
                return 0
            if args.card_cmd == "discard":
                print(f"버렸습니다: {cards.discard_cards(conn, args.card)}장")
                return 0
            if args.card_cmd == "edit":
                cards.edit_card(conn, args.card, cc, args.chunk, args.example, args.kind)
                _print_cards([r for r in cards.card_rows(conn, "all") if r["id"] == args.card],
                             cards.remaining_new_cards(conn, today, cc, cfg.review))
                return 0

        if args.cmd == "chunks":
            rows = cards.export_rows(conn, today, args.days or cc.export_days, args.max or cc.export_max)
            if args.format == "json":
                out = json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=2)
            else:
                out = cards.export_memory(rows, today)
            if args.out:
                args.out.write_text(out + "\n", encoding="utf-8")
                print(f"저장했습니다: {args.out}")
            else:
                print(out)
            return 0
    except cards.CardError as e:
        print(str(e), file=sys.stderr)
        return 2
    return 1
