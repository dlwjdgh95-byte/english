"""세션 보고서 출력."""

from __future__ import annotations

import json
import sqlite3

TYPE_LABEL = {
    "long_pause": "긴 휴지", "repetition": "반복", "self_correction": "자기수정",
    "code_switch": "한국어 전환", "help_request": "도움 요청",
}
MARK = {"repetition": "{rep}", "self_correction": "{fix}", "code_switch": "{ko}",
        "help_request": "{help}"}

METRIC_ROWS = [
    ("speech_rate_spm", "발화 속도 (음절/분, 막힘 제외)", "주"),
    ("mid_clause_pause_per_min", "절 중간 휴지 (회/분)", "주"),
    ("speech_rate_unpruned_spm", "발화 속도 (음절/분, 전체)", "보조"),
    ("pause_per_min", "휴지 전체 (회/분)", "보조"),
    ("mean_pause_s", "평균 휴지 길이 (초)", "보조"),
    ("repetition_per_min", "반복 (회/분)", "보조"),
    ("self_correction_per_min", "자기수정 후보 (회/분)", "보조"),
    ("filler_per_min", "채움말 um/uh (회/분)", "보조"),
    ("stuck_utterances_per_10min", "막힌 문장 (10분당)", "자체"),
]


def _ts(s: float) -> str:
    return f"{int(s // 60):02d}:{s % 60:04.1f}"


def _fmt(v) -> str:
    return "-" if v is None else str(v)


def render_utterance(words: list[dict], events: list[sqlite3.Row]) -> str:
    after: dict[int, list[str]] = {}
    before: dict[int, list[str]] = {}
    for e in events:
        ev = json.loads(e["evidence_json"])
        if e["type"] == "long_pause":
            mark = f"[{ev['duration_s']:.1f}s]"
            if ev.get("after_word") is None:
                before.setdefault(0, []).append(mark)
            else:
                after.setdefault(e["word_start"], []).append(mark)
        elif e["word_end"] is not None:
            after.setdefault(e["word_end"], []).append(MARK[e["type"]])
    out = []
    for i, w in enumerate(words):
        out.extend(before.get(i, []))
        out.append(w["w"])
        out.extend(after.get(i, []))
    return " ".join(out)


def session_report(conn: sqlite3.Connection, sid: int, top: int = 10,
                   show_pauses: bool = False, cfg=None) -> str:
    s = conn.execute("SELECT * FROM session WHERE id = ?", (sid,)).fetchone()
    if s is None:
        raise KeyError(sid)
    t = conn.execute("SELECT backend, model FROM transcript WHERE session_id = ?", (sid,)).fetchone()
    m = conn.execute("SELECT * FROM metric_snapshot WHERE session_id = ?", (sid,)).fetchone()
    lines = [
        f"세션 #{sid}  {s['started_at']}  종류: {s['kind']}"
        + (f"  상대: {s['partner']}" if s["partner"] else ""),
        f"오디오: {s['audio_path']} ({s['duration_s']:.0f}초)  전사: {t['backend']}/{t['model']}",
        f"학습자 발화 시간: {m['speaking_time_s']:.0f}초",
    ]
    if m["low_data"]:
        lines.append("주의: 발화 시간이 30초 미만이라 지표가 불안정합니다.")
    lines += ["", "지표"]
    lines += [f"  [{kind}] {label}: {_fmt(m[key])}" for key, label, kind in METRIC_ROWS]

    events = conn.execute(
        "SELECT * FROM stuck_event WHERE session_id = ? ORDER BY start_s", (sid,)).fetchall()
    by_utt: dict[int, list] = {}
    for e in events:
        by_utt.setdefault(e["utterance_id"], []).append(e)
    utts = {u["id"]: u for u in conn.execute(
        "SELECT * FROM utterance WHERE session_id = ?", (sid,))}
    ranked = sorted(by_utt.items(),
                    key=lambda kv: (-sum(e["severity"] for e in kv[1]), utts[kv[0]]["start_s"]))
    counts: dict[str, int] = {}
    for e in events:
        counts[e["type"]] = counts.get(e["type"], 0) + 1
    lines += ["", "막힘 후보: " + (", ".join(f"{TYPE_LABEL[k]} {v}" for k, v in counts.items())
                                    or "없음")]
    for uid, evs in ranked[:top]:
        u = utts[uid]
        score = sum(e["severity"] for e in evs)
        kinds = ", ".join(sorted({TYPE_LABEL[e["type"]] for e in evs}))
        lines.append(f"  {_ts(u['start_s'])}  점수 {score:.2f}  ({kinds})")
        lines.append("    " + render_utterance(json.loads(u["words_json"]), evs))
        for e in evs:
            ev = json.loads(e["evidence_json"])
            if e["type"] == "code_switch" and ev.get("ko_text"):
                lines.append(f"    한국어로 들린 부분: {ev['ko_text']}")
    if len(ranked) > top:
        lines.append(f"  ... 외 {len(ranked) - top}개 (--top 으로 더 보기)")
    if show_pauses:
        from .config import Config
        from .pipeline import analyze_transcript, load_raw

        raw, mode, kind = load_raw(conn, sid)
        params = json.loads(m["params_json"])
        result = analyze_transcript(raw, mode, cfg or Config(), kind)
        lines += ["", f"휴지 목록 (측정: {params['pause_source']})"]
        for p in result.pauses:
            w = raw.words[p.after_word].w
            nxt = raw.words[p.after_word + 1].w
            pos = "절 중간" if p.mid_clause else "절 경계"
            lines.append(f"  {_ts(p.start_s)}  {p.duration_s:.2f}s  {pos}  {w} | {nxt}")
    return "\n".join(lines)


def session_json(conn: sqlite3.Connection, sid: int) -> dict:
    s = dict(conn.execute("SELECT * FROM session WHERE id = ?", (sid,)).fetchone())
    m = dict(conn.execute("SELECT * FROM metric_snapshot WHERE session_id = ?", (sid,)).fetchone())
    m["params"] = json.loads(m.pop("params_json"))
    utts = []
    for u in conn.execute("SELECT * FROM utterance WHERE session_id = ? ORDER BY idx", (sid,)):
        d = dict(u)
        d["words"] = json.loads(d.pop("words_json"))
        utts.append(d)
    events = []
    for e in conn.execute("SELECT * FROM stuck_event WHERE session_id = ? ORDER BY start_s", (sid,)):
        d = dict(e)
        d["evidence"] = json.loads(d.pop("evidence_json"))
        events.append(d)
    return {"session": s, "metrics": m, "utterances": utts, "stuck_events": events}


def sessions_table(conn: sqlite3.Connection) -> str:
    rows = conn.execute(
        "SELECT s.id, s.started_at, s.kind, m.speaking_time_s, m.speech_rate_spm,"
        " m.mid_clause_pause_per_min, m.low_data, t.model, t.backend"
        " FROM session s JOIN metric_snapshot m ON m.session_id = s.id"
        " JOIN transcript t ON t.session_id = s.id ORDER BY s.started_at").fetchall()
    if not rows:
        return "저장된 세션이 없습니다."
    out = [f"{'ID':>4}  {'날짜':<19}  {'종류':<11}  {'발화(초)':>8}  {'속도':>7}  {'절중간휴지':>9}  모델"]
    for r in rows:
        flag = " *" if r["low_data"] else ""
        out.append(
            f"{r['id']:>4}  {r['started_at']:<19}  {r['kind']:<11}  {r['speaking_time_s']:>8.0f}"
            f"  {_fmt(r['speech_rate_spm']):>7}  {_fmt(r['mid_clause_pause_per_min']):>9}"
            f"  {r['backend']}/{r['model']}{flag}")
    models = {(r["backend"], r["model"]) for r in rows}
    if len(models) > 1:
        out.append("주의: 세션마다 전사 모델이 달라 지표를 그대로 비교하기 어렵습니다.")
    if any(r["low_data"] for r in rows):
        out.append("* 발화 30초 미만")
    return "\n".join(out)
