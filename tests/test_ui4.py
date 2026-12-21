"""UI-4 conversation, provenance and project boundaries, without live services."""

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from rnaseq_assistant import knowledge, workflow
from rnaseq_assistant.engine import Engine
from rnaseq_assistant.policy import sha
from rnaseq_assistant.store import Store
from rnaseq_assistant.study import Request
from rnaseq_assistant.workflow import upload


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    db = Store(tmp_path, "pilot")
    yield db
    db.db.close()


def qc(db, advice="baseline"):
    upload(db, "report.tsv", b"Sample\tTotal Sequences\tadapter_content\nS1\t111\twarn\n")
    e = Engine(db)
    return e.resume(
        e.prepare(Request(task="qc", before=["report.tsv"], advice=advice).plan())["id"]
    )


def check(ui):
    assert not ui.exception and not ui.error
    return ui


def record():
    ui = check(AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=70).run())
    return check(ui.radio(key="pilot-page").set_value("История").run())


def press(ui, label):
    b = next(b for b in ui.button if b.label == label)
    assert not b.disabled
    return check(b.click().run())


def test_drawer_and_chat_share_only_one_project(db):
    r = qc(db)
    before = db.history()
    ui = record()
    assert any("Adaptive QC" in e.label for e in ui.expander)
    assert any("Пик памяти" in x.value for x in ui.caption)
    press(ui, "Спросить об исследовании")
    press(ui, "Что показала проверка качества?")
    press(ui, "Открыть в ассистенте")
    assert len(ui.chat_message) == 2
    assert any("С замечаниями · 1" in x.value for x in ui.text)
    check(ui.chat_input[0].set_value("Подтверждаю").run())
    assert any("не меняет решение" in x.value for x in ui.text)
    assert not any(b.label == "Спросить Ollama" for b in ui.button)
    assert db.history() == before
    check(ui.text_input(key="workspace").set_value("other").run())
    ui.button(key="create-project").click().run()
    assert not ui.session_state["ui4-conversation"]["messages"]
    check(ui.text_input(key="workspace").set_value("pilot").run())
    assert not ui.session_state["ui4-conversation"]["active"]
    assert db.get(r["id"])["version"] == r["version"]


def test_preview_never_calls_model_or_approves(db, monkeypatch):
    import evidence

    r = Engine(db).prepare(Request(task="search").plan(dry=True))
    monkeypatch.setattr(Engine, "resume", lambda *a: pytest.fail("unexpected dispatch"))
    ui = record()
    press(ui, "Спросить об исследовании")
    press(ui, "Что дальше?")
    assert any("Ничего не выполнялось" in x.value for x in ui.text)
    assert not any(b.label == "Спросить Ollama" for b in ui.button)
    check(ui.chat_input[0].set_value("yes, confirm").run())
    press(ui, "Закрыть панель")
    assert not ui.chat_input and not evidence.calls(db.replay(r["id"]))
    assert db.get(r["id"])["state"] == "PREVIEWED"


def test_chat_consent_does_not_change_pending_choice(db, monkeypatch):
    import evidence

    monkeypatch.setattr(workflow, "preflight", lambda *args: {"mode": "reuse"})
    engine = Engine(db)
    r = engine.resume(engine.prepare(Request(task="study").plan())["id"])
    assert r["state"] == "WAITING"
    ui = record()
    press(ui, "Спросить об исследовании")
    press(ui, "Что дальше?")
    check(ui.chat_input[0].set_value("Да, подтверждаю выбор").run())
    assert db.get(r["id"])["version"] == r["version"]
    assert not db.db.execute("SELECT * FROM decisions").fetchall()
    assert [row["action"] for row in evidence.calls(db.replay(r["id"]))] == ["catalog.search"]


def test_explicit_consultation_failure_preserves_answers(db, monkeypatch):
    import evidence

    def unavailable(*a):
        raise OSError("offline")

    monkeypatch.setattr(knowledge.Knowledge, "verify", unavailable)
    r = qc(db)
    ui = record()
    press(ui, "Спросить об исследовании")
    press(ui, "Что уже выполнено?")
    assert len(db.history()) == 1
    press(ui, "Спросить Ollama")
    check(ui.run())
    assert any("Локальные пояснения доступны" in x.value for x in ui.info)
    assert not any(b.label == "Спросить Ollama" for b in ui.button)
    consultation, original = db.history()
    assert original["version"] == r["version"] and consultation["state"] == "FAILED"
    (call,) = evidence.calls(db.replay(consultation["id"]))
    assert call["action"] == "knowledge.lookup" and call["outcome"] == "error"
    query = db.get(consultation["id"])["plan"]["steps"][0]["args"]["query"]
    assert "report.tsv" not in query and "S1" not in query


@pytest.mark.parametrize("role, origin", [("read_only", "rag"), ("can_modify", "rejected")])
def test_recorded_advice(db, monkeypatch, role, origin):
    import evidence

    doc = json.loads(Path("examples/m3-sources.json").read_text())["documents"][1]
    excerpt = doc.pop("text")
    doc.update(excerpt=excerpt, text_sha256=sha(excerpt), offset=0)
    monkeypatch.setattr(knowledge.Knowledge, "retrieve", lambda *a: [doc])
    monkeypatch.setattr(knowledge.Knowledge, "verify", lambda *a: "verified")
    vote = dict(priority="adapter_content", role=role, sources=["qc"])
    monkeypatch.setattr(knowledge, "local", lambda *a: {"response": json.dumps(vote)})
    db.remember("snapshot", "a" * 64)
    r = qc(db, "llm_rag")
    events = db.replay(r["id"])
    (call,) = evidence.calls(events)
    assert call["outcome"] == "ok" and call["action"] == "qc.review"
    result = call["payload"]["result"]
    label, reason, docs = evidence.advice_info(result)
    assert label == origin and bool(reason) == (origin == "rejected")
    assert bool(docs) == (origin == "rag")
    result["retrieval"]["hits"][0]["offset"] = 1
    assert not evidence.advice_info(result)[2]
    start = next(
        i
        for i, e in enumerate(events)
        if e["event"]["outcome"] == "start" and e["event"]["type"] == "tool"
    )
    assert evidence.calls(events[: start + 1])[0]["outcome"] == "start"


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_suggestions_and_scope(db, lang):
    import assistant_ui as chat
    from guide import Guide

    g = Guide(lang)
    assert [chat.reply(g, x, None)["task"] for x in chat.suggestions(g, None)] == [
        "search",
        "qc",
        "post_de",
        "incident",
    ]
    r = dict(
        plan={
            "study": {"task": "post_de", "contrast": "A / B", "method": "GSEA"},
            "steps": [{"action": "de.import"}, {"action": "qc.review"}],
        },
        outputs=[{"genes": 5, "selected": 0, "ranked": 3}, {"skipped": True}],
        state="WAITING",
        reason="decision",
        cursor=1,
    )
    assert chat.reply(g, "yes", r)["blocked"]
    assert "GSEA" in chat.reply(g, "method", r)["body"]
    assert "0" in chat.reply(g, "genes", r)["body"]
    assert "qc.review" not in chat.observed(r)
    assert "FASTQ" not in str(chat.suggestions(g, r))
    assert "A / B" not in chat.model_context(r)
