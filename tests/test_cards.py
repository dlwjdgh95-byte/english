import json
from datetime import date, timedelta

import pytest
from dsl import build

from smalltalk import cards, cli
from smalltalk.config import Config
from smalltalk.db import connect
from smalltalk.pipeline import analyze, ingest
from smalltalk.transcribe.json_backend import JsonTranscriber

TEXT = ("Hi. I went to the |1.0| park yesterday. it's it's um really nice. "
        "How do you say 산책 in English? I go I went there with my 친구. "
        "It was fun. We ate lunch. Then we went home. I was tired. Good night.")
DAY = date(2026, 12, 14)
CC = Config().cards


@pytest.fixture
def db(tmp_path):
    audio = tmp_path / "chat.m4a"
    audio.write_bytes(b"fake audio")
    tj = tmp_path / "chat.json"
    tj.write_text(json.dumps(build(TEXT).to_dict(), ensure_ascii=False), encoding="utf-8")
    conn = connect(tmp_path / "a.db")
    sid = ingest(conn, audio, JsonTranscriber(tj), Config(), started_at="2026-12-14T21:05:00")
    return conn, sid


def doc_for(item, **over):
    d = {"item": item, "intended_meaning_ko": "어제 공원에 산책하러 갔다",
         "retry": {"text": "I went to the park for walking"},
         "corrected_text": "I went for a walk in the park yesterday.",
         "chunks": [{"text": "went for a walk", "kind": "other",
                     "example": "I went for a walk in the park yesterday.",
                     "cue_ko": "어제 공원에서 산책했다고 말할 때"}]}
    d.update(over)
    return {"version": 1, "items": [d]}


def test_migration_tables(db):
    conn, _ = db
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"stuck_item", "chunk", "card"} <= tables


def test_candidates_and_select(db):
    conn, sid = db
    cands = cards.list_candidates(conn, sid)
    assert cands[0]["score"] >= cands[-1]["score"]
    idxs = [c["idx"] for c in cands]
    ids, notes = cards.select_utterances(conn, sid, idxs[:2] + [0], DAY, CC)  # 0번은 사건 없는 문장
    assert len(ids) == 3 and notes == []
    row = cards.item_rows(conn, [ids[0]])[0]
    assert row["original_text"] and row["said_on"] == "2026-12-14"
    statuses = {r[0] for r in conn.execute(
        "SELECT e.status FROM stuck_event e JOIN stuck_item i ON i.utterance_id = e.utterance_id")}
    assert statuses == {"selected"}
    again, notes = cards.select_utterances(conn, sid, [idxs[0]], DAY, CC)
    assert again == [] and notes
    with pytest.raises(cards.CardError):
        cards.select_utterances(conn, sid, [99], DAY, CC)


def test_daily_limit(db):
    conn, sid = db
    cards.select_utterances(conn, sid, [0, 1, 2, 3, 4], DAY, CC)
    with pytest.raises(cards.CardError):
        cards.select_utterances(conn, sid, [5], DAY, CC)
    first = cards.item_rows(conn)[0]["id"]
    cards.drop_items(conn, [first])
    cards.select_utterances(conn, sid, [5], DAY, CC)  # 버리면 자리가 남는다
    cards.select_utterances(conn, sid, [6], DAY + timedelta(days=1), CC)


def test_selection_survives_reanalysis_and_force(db, tmp_path):
    conn, sid = db
    (iid,), _ = cards.select_utterances(conn, sid, [0], DAY, CC)  # 사건 없는 문장만
    uid = cards.item_rows(conn, [iid])[0]["utterance_id"]
    analyze(conn, sid, Config())
    assert cards.item_rows(conn, [iid])[0]["utterance_id"] == uid
    conn.execute("DELETE FROM session WHERE id = ?", (sid,))  # ingest --force 와 같은 효과
    conn.commit()
    row = cards.item_rows(conn, [iid])[0]
    assert row["utterance_id"] is None and row["original_text"]


def test_apply_full_flow(db):
    conn, sid = db
    (iid,), _ = cards.select_utterances(conn, sid, [1], DAY, CC)
    res = cards.apply_doc(conn, doc_for(iid), DAY, CC)
    assert res.ok, res.errors
    assert len(res.draft_ids) == 1
    item = cards.item_rows(conn, [iid])[0]
    assert item["status"] == "corrected" and item["retry_outcome"] == "said"
    ev = conn.execute("SELECT status, corrected_text FROM stuck_event WHERE utterance_id = ?",
                      (item["utterance_id"],)).fetchall()
    assert all(e["status"] == "resolved" and e["corrected_text"] for e in ev)
    # 같은 문서를 다시 넣어도 결과가 같다
    assert cards.apply_doc(conn, doc_for(iid), DAY, CC).ok
    assert conn.execute("SELECT COUNT(*) FROM card").fetchone()[0] == 1


def test_prompt_first_enforced(db):
    conn, sid = db
    (iid,), _ = cards.select_utterances(conn, sid, [1], DAY, CC)
    d = doc_for(iid)
    del d["items"][0]["retry"]
    res = cards.apply_doc(conn, d, DAY, CC)
    assert not res.ok and "다시 말하기" in res.errors[0]
    assert cards.item_rows(conn, [iid])[0]["corrected_text"] is None
    assert cards.apply_doc(conn, doc_for(iid, retry={"gave_up": True}), DAY, CC).ok


def test_apply_atomic_and_strict(db):
    conn, sid = db
    (a, b), _ = cards.select_utterances(conn, sid, [1, 2], DAY, CC)
    good = doc_for(a)["items"][0]
    bad = doc_for(b)["items"][0]
    bad["chunks"][0]["example"] = "Something else entirely."
    res = cards.apply_doc(conn, {"items": [good, bad]}, DAY, CC)
    assert not res.ok
    assert conn.execute("SELECT COUNT(*) FROM chunk").fetchone()[0] == 0
    assert cards.item_rows(conn, [a])[0]["corrected_text"] is None
    assert not cards.apply_doc(conn, {"items": [dict(good, status="new")]}, DAY, CC).ok
    assert not cards.apply_doc(conn, {"items": [good], "extra": 1}, DAY, CC).ok
    assert cards.apply_doc(conn, {"items": [good]}, DAY, CC, dry_run=True).ok
    assert conn.execute("SELECT COUNT(*) FROM chunk").fetchone()[0] == 0


def test_apply_new_chat_item(db):
    conn, _ = db
    d = {"items": [{"new": {"source": "chat", "original_text": "I keep 미루다 the gym",
                            "said_on": "2026-12-14"},
                    "intended_meaning_ko": "헬스장 등록을 계속 미루고 있다",
                    "retry": {"gave_up": True},
                    "corrected_text": "I've been meaning to sign up for the gym.",
                    "chunks": [{"text": "I've been meaning to ___", "kind": "sentence_frame",
                                "example": "I've been meaning to sign up for the gym.",
                                "cue_ko": "계속 하려고 마음만 먹고 못 한 일을 말할 때"}]}]}
    assert cards.apply_doc(conn, d, DAY, CC).ok
    assert cards.apply_doc(conn, d, DAY, CC).ok  # 같은 채팅 문장은 중복 생성하지 않는다
    assert conn.execute("SELECT COUNT(*) FROM stuck_item WHERE source='chat'").fetchone()[0] == 1


def test_duplicate_chunk_and_revive(db):
    conn, sid = db
    (a, b), _ = cards.select_utterances(conn, sid, [1, 2], DAY, CC)
    res = cards.apply_doc(conn, doc_for(a), DAY, CC)
    (cid,) = res.draft_ids
    cards.approve_cards(conn, [cid], DAY, CC)
    res2 = cards.apply_doc(conn, doc_for(b), DAY, CC)
    assert res2.ok and res2.draft_ids == [] and any("이미 있는" in l for l in res2.lines)
    cards.discard_cards(conn, [cid])
    res3 = cards.apply_doc(conn, doc_for(b), DAY, CC)
    assert res3.draft_ids == [cid]


def test_approve_limit_and_export(db, monkeypatch):
    monkeypatch.setattr(CC, "max_new_per_day", 3)  # 상한 검사용 (기본은 5)
    conn, sid = db
    ids, _ = cards.select_utterances(conn, sid, [0, 1, 2, 3, 4], DAY, CC)
    texts = ["went for a walk", "ate lunch with", "was really tired", "had a blast", "No way!"]
    for i, (iid, t) in enumerate(zip(ids, texts)):
        ex = {"went for a walk": "I went for a walk.", "ate lunch with": "We ate lunch with Tom.",
              "was really tired": "I was really tired.", "had a blast": "We had a blast.",
              "No way!": "No way!"}[t]
        d = doc_for(iid)
        d["items"][0]["chunks"] = [{"text": t, "kind": "other", "example": ex,
                                    "cue_ko": f"상황 설명 번호 {i} 를 말할 때"}]
        assert cards.apply_doc(conn, d, DAY, CC).ok
    drafts = [r["id"] for r in cards.card_rows(conn, "draft")]
    assert len(drafts) == 5
    cards.approve_cards(conn, drafts[:2], DAY, CC)
    extra = cards.apply_doc(conn, {"items": [{"new": {"source": "manual", "original_text": "x y"},
                                               "retry": {"gave_up": True}, "corrected_text": "Let me think.",
                                               "chunks": [{"text": "Let me think.", "kind": "time_buying",
                                                           "example": "Let me think.",
                                                           "cue_ko": "생각할 시간을 벌고 싶을 때"}]}]},
                            DAY + timedelta(days=1), CC)
    assert extra.ok
    with pytest.raises(cards.CardError):
        cards.approve_cards(conn, [drafts[2]] + extra.draft_ids, DAY, CC)  # 2 + 2 > 3
    ok, notes = cards.approve_cards(conn, [drafts[2], drafts[0]], DAY, CC)
    assert ok == [drafts[2]] and notes  # 이미 승인된 카드는 건너뜀
    later = DAY - timedelta(days=1)  # 하루 상한은 날짜별
    ok, _ = cards.approve_cards(conn, drafts[3:5], later, CC)
    assert ok == drafts[3:5]
    rows = cards.export_rows(conn, DAY, 14, 15)
    assert len(rows) == 5
    text = cards.export_memory(rows, DAY)
    assert text.startswith("<!-- smalltalk:chunks:start -->") and text.endswith("end -->")
    assert "Let me think." not in text  # 초안은 제외
    assert len(cards.export_rows(conn, DAY + timedelta(days=30), 14, 15)) == 0


def test_cli_round_trip(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("SMALLTALK_HOME", str(tmp_path / "home"))
    audio = tmp_path / "chat.m4a"
    audio.write_bytes(b"fake")
    tj = tmp_path / "chat.json"
    tj.write_text(json.dumps(build(TEXT).to_dict(), ensure_ascii=False), encoding="utf-8")
    assert cli.main(["ingest", str(audio), "--transcript-json", str(tj)]) == 0
    assert cli.main(["status"]) == 0
    assert "고르지 않은 세션: #1" in capsys.readouterr().out
    assert cli.main(["stuck", "list"]) == 0
    out = capsys.readouterr().out
    assert "3~5개를 골라 주세요" in out and "{help}" in out
    assert cli.main(["stuck", "select", "--session", "1", "1"]) == 0
    assert "다시 말해 보세요" in capsys.readouterr().out
    f = tmp_path / "doc.json"
    f.write_text(json.dumps(doc_for(1), ensure_ascii=False), encoding="utf-8-sig")
    assert cli.main(["apply", str(f)]) == 0
    assert "card approve 1" in capsys.readouterr().out
    assert cli.main(["card", "list"]) == 0
    assert "어제 공원에서 산책했다고" in capsys.readouterr().out
    assert cli.main(["card", "approve", "1"]) == 0
    assert cli.main(["chunks", "export"]) == 0
    assert "went for a walk" in capsys.readouterr().out
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert cli.main(["apply", str(bad)]) == 2


def _chat_doc(n):
    """채팅 문장 n 개에서 카드 초안 n 장을 만드는 apply 문서."""
    items = []
    for i in range(n):
        t = f"went for a walk {i}"
        items.append({"new": {"source": "chat", "original_text": f"I go walk {i}"},
                      "retry": {"gave_up": True}, "corrected_text": f"I {t}.",
                      "chunks": [{"text": t, "kind": "other", "example": f"I {t}.",
                                  "cue_ko": f"산책 이야기 번호 {i} 를 할 때"}]})
    return {"version": 1, "items": items}


def test_accept_backdated_approve_and_apply(tmp_path, capsys, monkeypatch):
    """설계 7-4: 12/14 에 말로 승인한 카드를 12/15 에 --date 2026-12-14 로 승인 → 다음 복습 12/15."""
    from smalltalk import cards_cli
    monkeypatch.setenv("SMALLTALK_HOME", str(tmp_path / "home"))
    conn = connect(tmp_path / "home" / "smalltalk.db")
    cfg = Config()
    cfg.cards.max_new_per_day = 3
    today = date(2026, 12, 15)

    def run(*argv):
        return cards_cli.run(cli.build_parser().parse_args(list(argv)), conn, cfg, today)

    f = tmp_path / "doc.json"
    f.write_text(json.dumps(_chat_doc(5), ensure_ascii=False), encoding="utf-8")
    assert run("apply", str(f), "--date", "2026-12-14") == 0
    out = capsys.readouterr().out
    assert "card approve 1 2 3 4 5" in out and "2026-12-14 승인 가능 3장" in out
    rows = conn.execute("SELECT said_on, selected_on FROM stuck_item").fetchall()
    assert {tuple(r) for r in rows} == {("2026-12-14", "2026-12-14")}

    assert run("card", "approve", "1", "--date", "2026-12-14") == 0
    out = capsys.readouterr().out
    assert "첫 복습은 12-15" in out
    c = conn.execute("SELECT approved_on, step, due_on FROM card WHERE id = 1").fetchone()
    assert tuple(c) == ("2026-12-14", 1, "2026-12-15")
    # 하루 상한은 지정한 날짜 기준: 12/14 에 1장 + 3장 > 3
    assert run("card", "approve", "2", "3", "4", "--date", "2026-12-14") == 2
    assert "3장까지" in capsys.readouterr().err
    assert run("card", "approve", "2", "3", "4") == 0  # 오늘(12/15)은 0장이라 가능
    assert conn.execute("SELECT COUNT(*) FROM card WHERE approved_on = '2026-12-15'").fetchone()[0] == 3
    # 미래 날짜와 형식 오류는 거부
    assert run("card", "approve", "5", "--date", "2026-12-16") == 2
    assert "미래" in capsys.readouterr().err
    assert run("apply", str(f), "--date", "12/14") == 2
    assert "날짜 형식" in capsys.readouterr().err
    assert conn.execute("SELECT status FROM card WHERE id = 5").fetchone()[0] == "draft"
