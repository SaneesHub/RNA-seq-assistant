"""Required UI-2 regressions for the three observed UI-1 failures."""

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from rnaseq_assistant import workflow
from rnaseq_assistant.engine import Engine
from rnaseq_assistant.store import Store
from rnaseq_assistant.supervisor import route


@pytest.fixture
def view(tmp_path, monkeypatch):
    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    monkeypatch.setattr(workflow, "preflight", lambda *args: {"mode": "reuse"})

    def new_session():
        ui = AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=45)
        check(ui.run())
        return ui

    return new_session


def check(ui):
    assert not ui.exception and not ui.error


def press(ui, label):
    matches = [button for button in ui.button if button.label == label and not button.disabled]
    assert len(matches) == 1, label
    check(matches[0].click().run())


def choices(ui):
    return {b.label for b in ui.button if not b.disabled}


def test_switch_to_preview_hides_previous_decision(view, tmp_path):
    ui = view()
    check(ui.radio(key="pilot-page").set_value("Агенты").run())
    press(ui, "Посмотреть план")
    press(ui, "Начать исследование")
    assert "Подтвердить выбор" in choices(ui)
    check(ui.selectbox(key="pilotstudy").select("qc").run())
    assert ui.selectbox(key="pilotstudy").value == "qc"
    assert any(b.label == "Посмотреть план" and b.disabled for b in ui.button)
    assert ui.warning  # No QC file has been supplied.
    db = Store(tmp_path, "pilot")
    try:
        run, preview = db.history()
        assert preview["state"] == "PREVIEWED"
        assert run["state"] == "WAITING"
        assert db.get(run["id"])["plan"]["study"]["task"] == "study"
        assert db.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 0
    finally:
        db.db.close()
    assert not any("Взять серию GSE66666?" in m.value for m in ui.markdown)
    assert not choices(ui).intersection({"Подтвердить выбор", "Отклонить"})


@pytest.mark.parametrize("position", [0, 1])
def test_reject_leaves_next_request_unselected(view, tmp_path, position):
    db = Store(tmp_path, "pilot")
    try:
        engine = Engine(db)
        for query in ("Find GSE66666", "Найди GSE66666"):
            assert engine.resume(engine.prepare(route(query))["id"])["state"] == "WAITING"
        current, other = db.history()[position], db.history()[1 - position]
        ui, second = view(), view()
        for tab in (ui, second):
            check(tab.radio(key="pilot-page").set_value("Подтверждения").run())
            if position:
                check(tab.selectbox[0].select(current["id"]).run())
            assert tab.selectbox[0].value == current["id"]
            assert any("Сохранить выбор GSE66666?" in m.value for m in tab.markdown)
        press(ui, "Отклонить")
        press(second, "Отклонить")
        assert "Отклонить" not in choices(second)
        assert db.get(current["id"])["state"] == "PAUSED"
        assert db.get(other["id"])["state"] == "WAITING"
        (decision,) = db.db.execute("SELECT scope,body FROM decisions").fetchall()
        assert decision[0] == current["scope"]
        assert json.loads(decision[1])["decision"] == "reject"
        check(ui.run())
        assert ui.selectbox[0].value == current["id"]
        assert any(f"№ {2 - position}" in c.value for c in ui.caption)
        assert "Отклонить" not in choices(ui)
        assert any("приостанов" in m.value.lower() for m in [*ui.info, *ui.success, *ui.markdown])
    finally:
        db.db.close()


def test_new_session_offers_explicit_return_to_pending_repeat(view, tmp_path):
    ui = view()
    press(ui, "Повторить опыт")
    press(ui, "Посмотреть план")
    press(ui, "Начать исследование")
    db = Store(tmp_path, "demo4")
    try:
        run, preview = db.history()
        assert run["state"] == "WAITING" and run["cursor"] == 1
        fresh = view()
        assert db.history() == [run, preview]
        resume = "Продолжить учебный опыт"
        assert "Повторить опыт" not in choices(fresh)
        press(fresh, resume)
        assert db.history() == [run, preview] and "Подтвердить выбор" in choices(fresh)
    finally:
        db.db.close()


def reload_at(ui):
    fresh = AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=45)
    fresh.query_params.update(ui.query_params)
    check(fresh.run())
    return fresh


def test_preview_is_offline_and_edits_invalidate_it(view, tmp_path, monkeypatch):
    import socket
    import subprocess

    def unexpected(*args, **kwargs):
        raise AssertionError("Unexpected action during preview")

    ui, second = view(), view()
    check(ui.radio(key="pilot-page").set_value("Агенты").run())
    monkeypatch.setattr(socket.socket, "connect", unexpected)
    monkeypatch.setattr(subprocess, "Popen", unexpected)
    monkeypatch.setattr(workflow.Domain, "execute", unexpected)
    monkeypatch.setattr(Engine, "resume", unexpected)
    check(ui.checkbox[0].check().run())
    check(next(w for w in ui.selectbox if w.label == "Консультант").select("llm_rag").run())
    assert "Начать исследование" not in choices(ui)
    press(ui, "Посмотреть план")
    assert "Начать исследование" in choices(ui)
    for method in ("ORA", "GSEA"):
        check(next(w for w in ui.radio if w.label == "Метод").set_value(method).run())
        assert "Начать исследование" not in choices(ui)
        assert not any("<ol" in m.value for m in ui.markdown)
    db = Store(tmp_path, "pilot")
    try:
        (preview,) = db.history()
        events = db.replay(preview["id"])
        assert [e["event"]["type"] for e in events] == ["policy", "state"]
        assert events[0]["event"]["outcome"] == "skip"
        assert not db.get(preview["id"])["outputs"]
        assert not db.db.execute("SELECT * FROM claims").fetchall()
        assert not db.db.execute("SELECT * FROM decisions").fetchall()
        check(second.radio(key="pilot-page").set_value("История").run())
        assert "Начать исследование" in choices(second)
        assert db.history() == [preview]
    finally:
        db.db.close()


def test_input_replaced_before_start(view, tmp_path):
    db = Store(tmp_path, "pilot")
    try:
        workflow.upload(db, "log.txt", b"old")
        ui = view()
        check(ui.radio(key="pilot-page").set_value("Агенты").run())
        check(ui.selectbox(key="pilotstudy").select("incident").run())
        press(ui, "Посмотреть план")
        before = db.history()
        (db.root / "inbox" / "log.txt").write_text("new")
        press(ui, "Начать исследование")
        assert "Начать исследование" not in choices(ui)
        assert any("устарел" in item.value for item in ui.warning)
        assert db.history() == before
        press(ui, "Посмотреть план")
        assert "Начать исследование" in choices(ui)
        assert len(db.history()) == 2
    finally:
        db.db.close()


def test_guided_tabs_start_and_approve_only_once(view, tmp_path):
    first, second = view(), view()
    for tab in (first, second):
        press(tab, "Повторить опыт")
        press(tab, "Посмотреть план")
    db = Store(tmp_path, "demo4")
    try:
        (preview,) = db.history()
        for tab in (first, second):
            press(tab, "Начать исследование")
            if "Открыть запуск" in choices(tab):
                press(tab, "Открыть запуск")
            assert "Подтвердить выбор" in choices(tab)
        run, old = db.history()
        assert old == preview and run["state"] == "WAITING"
        assert db.preference("started." + preview["id"]) == run["id"]
        press(first, "Отложить")
        assert db.history() == [run, old] and "Подтвердить выбор" not in choices(first)
        press(first, "Вернуться к вопросу")
        fresh = reload_at(first)
        assert fresh.text_input(key="workspace").value == "demo4"
        assert fresh.selectbox[0].value == run["id"]
        for tab in (first, second):
            press(tab, "Подтвердить выбор")
            assert "Продолжить" in choices(tab)
        ready = db.history()
        assert ready[0]["state"] == "READY" and ready[0]["cursor"] == run["cursor"]
        assert db.db.execute("SELECT COUNT(*) FROM decisions").fetchone() == (1,)
        fresh = reload_at(first)
        assert fresh.selectbox[0].value == run["id"] and "Продолжить" in choices(fresh)
        assert db.history() == ready
        assert db.db.execute("SELECT COUNT(*) FROM claims").fetchone() == (1,)
    finally:
        db.db.close()


def test_racing_starts_share_one_transactional_link(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    from review import PanelStore

    from rnaseq_assistant.study import Request

    db = PanelStore(tmp_path, "pilot")
    try:
        preview = db.get(db.preview(Request(task="search")))
        gate = Barrier(2)

        def start():
            tab = PanelStore(tmp_path, "pilot")
            try:
                gate.wait(timeout=10)
                return tab.start(preview)
            finally:
                tab.db.close()

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: start(), range(2)))
        assert sorted(new for rid, new in outcomes) == [False, True]
        live, dry = db.history()
        assert live["state"] == "READY" and dry["id"] == preview["id"]
        assert {rid for rid, new in outcomes} == {live["id"]}
        assert db.preference("started." + preview["id"]) == live["id"]
        assert db.db.execute("SELECT COUNT(DISTINCT run) FROM events").fetchone() == (2,)
    finally:
        db.db.close()


def test_cli_answer_while_form_open(view, tmp_path):
    from typer.testing import CliRunner

    from rnaseq_assistant.cli import app

    db = Store(tmp_path, "pilot")
    try:
        engine = Engine(db)
        run = engine.resume(engine.prepare(route("Find GSE66666"))["id"])
        a, b = view(), view()
        for tab in (a, b):
            check(tab.radio(key="pilot-page").set_value("Подтверждения").run())
        result = CliRunner().invoke(
            app,
            [
                "core",
                "decide",
                run["id"],
                "approve",
                run["scope"],
                run["step"],
                str(run["version"]),
            ],
        )
        assert result.exit_code == 0, result.output
        press(a, "Отклонить")
        assert db.get(run["id"])["state"] == "READY" and "Продолжить" in choices(a)
        check(b.run())
        for tab in (a, b):
            press(tab, "Продолжить")
            assert "Продолжить" not in choices(tab)
        assert db.get(run["id"])["state"] == "SUCCEEDED"
        assert db.db.execute("SELECT COUNT(*) FROM files").fetchone() == (1,)
        (record,) = db.db.execute("SELECT body FROM decisions").fetchall()
        assert json.loads(record[0])["via"] == "cli"
    finally:
        db.db.close()


def test_chat_needs_preview_and_cannot_reuse_agents_controls(view, tmp_path):
    ui = view()
    check(ui.radio(key="pilot-page").set_value("Диалог").run())
    check(ui.chat_input[0].set_value("Find GSE66666").run())
    assert "Посмотреть план" in choices(ui) and "Начать исследование" not in choices(ui)
    press(ui, "Посмотреть план")
    assert "Начать исследование" in choices(ui)
    check(ui.radio(key="pilot-page").set_value("Агенты").run())
    assert "Начать исследование" not in choices(ui)
    db = Store(tmp_path, "pilot")
    try:
        (row,) = db.history()
        assert row["state"] == "PREVIEWED"
    finally:
        db.db.close()


def test_revised_cohort_requires_review_before_new_approval(view, tmp_path, monkeypatch):
    from rnaseq_assistant import launch
    from rnaseq_assistant.engine import pilot
    from rnaseq_assistant.study import Request

    matrix = tmp_path / "results-six" / "salmon" / launch.COUNT
    matrix.parent.mkdir(parents=True)
    ids = pilot()["cohort"]["sample_ids"][:-1]
    matrix.write_text("gene_id\t" + "\t".join(ids) + "\n")
    monkeypatch.setattr(workflow, "PILOT", tmp_path)
    monkeypatch.setattr(launch, "inputs", lambda *a: {})
    db = Store(tmp_path, "pilot")
    try:
        engine = Engine(db)
        run = engine.resume(engine.prepare(Request(task="launch").plan())["id"])
        engine.decide(run["id"], "approve", run["scope"], run["step"], run["version"])
        blocked = engine.resume(run["id"])
        assert blocked["block"]["observed"] == ids
        before = db.history()
        ui = view()
        check(ui.radio(key="pilot-page").set_value("Подтверждения").run())
        press(ui, "Повторить")
        assert "Начать исследование" in choices(ui) and db.history() == before
        press(ui, "Пересмотреть состав")
        assert "Начать исследование" in choices(ui) and db.history() == before
        press(ui, "Начать исследование")
        revised = engine.status(run["id"])
        assert revised["scope"] != blocked["scope"] and revised["state"] == "WAITING"
        assert revised["plan"]["study"]["approved_ids"] == ids
        assert "Подтвердить выбор" in choices(ui)
        assert db.db.execute("SELECT COUNT(*) FROM decisions").fetchone() == (1,)
    finally:
        db.db.close()


def test_unknown_outcome_never_repeats_a_step(view, tmp_path):
    db = Store(tmp_path, "pilot")
    try:
        engine = Engine(db)
        run = engine.prepare(route("Find GSE66666"))
        assert engine._claim(run["id"])
        assert engine.resume(run["id"])["state"] == "RECONCILING"
        before = db.history()
        ui = view()
        check(ui.radio(key="pilot-page").set_value("Подтверждения").run())
        assert any("неизвестен" in w.value for w in ui.warning)
        press(ui, "Проверить состояние")
        assert db.history() == before and "Продолжить" not in choices(ui)
        assert db.db.execute("SELECT COUNT(*) FROM claims").fetchone() == (1,)
    finally:
        db.db.close()
