"""명령줄 진입점: smalltalk ingest | analyze | report | sessions | config,
2단계(cards_cli), 3단계(review_cli) 명령."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import home_dir, load_config, to_toml
from .db import connect


def _reconfigure_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="smalltalk", description="영어 잡담 녹음 분석")
    p.add_argument("--db", type=Path, help="DB 경로 (기본: SMALLTALK_HOME/smalltalk.db)")
    p.add_argument("--config", type=Path, help="설정 TOML 경로")
    sub = p.add_subparsers(dest="cmd", required=True)

    i = sub.add_parser("ingest", help="녹음 파일을 전사·분석해 저장")
    i.add_argument("audio", type=Path)
    i.add_argument("--date", help="대화 시각 (ISO 8601). 없으면 파일 수정 시각")
    i.add_argument("--kind", choices=["ai", "human", "measurement"], default="ai")
    i.add_argument("--partner", help="대화 상대 (예: ChatGPT)")
    i.add_argument("--speaker-mode", choices=["learner_only", "stereo"], default="learner_only")
    i.add_argument("--learner-channel", choices=["left", "right"],
                   help="stereo 모드에서 내 목소리 채널")
    i.add_argument("--model", help="faster-whisper 모델 (기본: small)")
    i.add_argument("--transcript-json", type=Path, help="전사 대신 이 JSON 을 사용")
    i.add_argument("--note")
    i.add_argument("--force", action="store_true", help="같은 오디오를 다시 저장")

    sc = sub.add_parser("scan", help="녹음 폴더에서 새 녹음을 모두 분석해 저장")
    sc.add_argument("folder", nargs="?", type=Path,
                    help="녹음 폴더 (기본: 문서\\Sound recordings)")
    sc.add_argument("--kind", choices=["ai", "human", "measurement"], default="ai")
    sc.add_argument("--partner", default="Claude")
    sc.add_argument("--model", help="faster-whisper 모델 (기본: small)")
    sc.add_argument("--dry-run", action="store_true", help="분석할 파일 목록만 보기")

    a = sub.add_parser("analyze", help="저장된 전사로 다시 분석")
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("session", nargs="?", type=int)
    g.add_argument("--all", action="store_true")

    r = sub.add_parser("report", help="세션 보고서")
    r.add_argument("session", type=int)
    r.add_argument("--json", action="store_true")
    r.add_argument("--pauses", action="store_true", help="휴지 전체 목록")
    r.add_argument("--top", type=int, default=10)

    sub.add_parser("sessions", help="세션 목록")
    sub.add_parser("config", help="현재 설정과 경로")

    from .cards_cli import add_parsers
    add_parsers(sub)
    from .review_cli import add_parsers as add_review_parsers
    add_review_parsers(sub)
    return p


def main(argv: list[str] | None = None) -> int:
    _reconfigure_stdout()
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    db_path = args.db or home_dir() / "smalltalk.db"

    if args.cmd == "config":
        print(f"# 데이터 폴더: {home_dir()}\n# DB: {db_path}\n")
        print(to_toml(cfg.to_dict()))
        return 0

    conn = connect(db_path)
    from . import pipeline, report

    if args.cmd == "ingest":
        if args.speaker_mode == "stereo" and not args.learner_channel:
            print("stereo 모드에는 --learner-channel left|right 가 필요합니다.", file=sys.stderr)
            return 2
        if args.model:
            cfg.transcribe.model = args.model
        if args.transcript_json:
            from .transcribe.json_backend import JsonTranscriber
            transcriber = JsonTranscriber(args.transcript_json)
        else:
            from .transcribe.faster_whisper_backend import FasterWhisperTranscriber
            print(f"전사 중입니다 (모델: {cfg.transcribe.model}). 처음에는 모델을 내려받습니다...",
                  file=sys.stderr)
            transcriber = FasterWhisperTranscriber(cfg.transcribe)
        channel = {"left": 0, "right": 1}.get(args.learner_channel)
        try:
            sid = pipeline.ingest(
                conn, args.audio, transcriber, cfg, kind=args.kind, partner=args.partner,
                started_at=args.date, speaker_mode=args.speaker_mode,
                learner_channel=channel, note=args.note, force=args.force)
        except pipeline.DuplicateAudio as e:
            print(f"이미 저장된 녹음입니다 (세션 #{e.session_id}). 다시 넣으려면 --force.",
                  file=sys.stderr)
            return 1
        print(report.session_report(conn, sid))
        return 0

    if args.cmd == "scan":
        folder = args.folder or pipeline.default_recordings_dir()
        if not folder.is_dir():
            print(f"녹음 폴더가 없습니다: {folder}", file=sys.stderr)
            return 1
        files = pipeline.new_recordings(conn, folder)
        if not files:
            print(f"새 녹음이 없습니다 ({folder}).")
            return 0
        print(f"새 녹음 {len(files)}개: " + ", ".join(p.name for p in files))
        if args.dry_run:
            return 0
        if args.model:
            cfg.transcribe.model = args.model
        from .transcribe.faster_whisper_backend import FasterWhisperTranscriber
        transcriber = FasterWhisperTranscriber(cfg.transcribe)
        for p in files:
            print(f"\n전사 중: {p.name}", file=sys.stderr)
            sid = pipeline.ingest(conn, p, transcriber, cfg, kind=args.kind,
                                  partner=args.partner)
            print(report.session_report(conn, sid))
        return 0

    if args.cmd == "analyze":
        ids = ([r[0] for r in conn.execute("SELECT id FROM session ORDER BY id")]
               if args.all else [args.session])
        for sid in ids:
            before = conn.execute("SELECT speech_rate_spm, mid_clause_pause_per_min FROM"
                                  " metric_snapshot WHERE session_id = ?", (sid,)).fetchone()
            res = pipeline.analyze(conn, sid, cfg)
            m = res.metrics
            prev = f"{before[0]} / {before[1]}" if before else "-"
            print(f"세션 #{sid}: 속도/절중간휴지 {prev} → {m.speech_rate_spm} / "
                  f"{m.mid_clause_pause_per_min}, 막힘 후보 {len(res.events)}개")
        return 0

    if args.cmd == "report":
        try:
            if args.json:
                print(json.dumps(report.session_json(conn, args.session), ensure_ascii=False,
                                 indent=2))
            else:
                print(report.session_report(conn, args.session, args.top, args.pauses, cfg))
        except KeyError:
            print(f"세션 #{args.session} 이 없습니다.", file=sys.stderr)
            return 1
        return 0

    if args.cmd in ("status", "stuck", "apply", "card", "chunks"):
        from .cards_cli import run
        return run(args, conn, cfg)

    from .review_cli import COMMANDS as REVIEW_COMMANDS
    if args.cmd in REVIEW_COMMANDS:
        from .review_cli import run as run_review
        return run_review(args, conn, cfg)

    if args.cmd == "sessions":
        print(report.sessions_table(conn))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
