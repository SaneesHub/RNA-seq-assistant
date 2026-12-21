"""UI-3 checks run with the actual Streamlit client and a temporary project."""

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from rnaseq_assistant.engine import Engine
from rnaseq_assistant.store import Store
from rnaseq_assistant.study import Request
from rnaseq_assistant.workflow import upload


def check(ui):
    assert not ui.exception and not ui.error
    return ui


def fresh():
    return check(AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=70).run())


def press(ui, label):
    b = next(b for b in ui.button if b.label == label)
    assert not b.disabled
    return check(b.click().run())


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    db = Store(tmp_path, "pilot")
    yield db
    db.db.close()


def choose(ui, task):
    press(ui, "Создать исследование")
    assert len([b for b in ui.button if b.label == "Выбрать"]) == 8
    return check(ui.button(key=f"template-{task}-go").click().run())


def test_theme_locale_and_template(db):
    ui = fresh()
    assert any("Нет данных" in m.value or "Ждут ответа" in m.value for m in ui.markdown)
    assert not ui.toggle[0].value
    choose(ui, "study")
    check(ui.text_input(key="pilot-form-template-study-title").set_value("Растения и свет").run())
    press(ui, "Посмотреть план")
    assert len(ui.tabs) == 6
    (plan,) = db.history()
    assert plan["state"] == "PREVIEWED"
    assert db.preference("title." + plan["id"]) == "Растения и свет"
    check(ui.toggle[0].set_value(True).run())
    assert any(b.label == "Начать исследование" for b in ui.button)
    check(ui.radio(key="lang-pilot").set_value("en").run())
    assert db.history() == [plan]
    second = fresh()
    assert second.toggle[0].value and second.radio(key="lang-pilot").value == "en"
    assert db.history() == [plan]
    check(second.radio(key="pilot-page").set_value("Library").run())
    assert any("Растения и свет" in m.value for m in second.markdown)
    check(second.text_input(key="workspace").set_value("separate").run())
    second.button(key="create-project").click().run()
    assert not second.toggle[0].value and not any(
        "Растения и свет" in m.value for m in second.markdown
    )


def test_paired_design_without_json(db):
    upload(db, "counts.tsv", b"gene_id\tc1\tc2\tt1\tt2\nX\t2\t3\t4\t5\n")
    ui = choose(fresh(), "fit")
    check(ui.multiselect[0].set_value(["c1", "c2"]).run())
    check(ui.checkbox[0].check().run())
    assert any("Неполная" in m.value for m in ui.warning)
    assert not db.history()
    for field in ui.text_input:
        if field.label.startswith("Код пары"):
            field.set_value("pair" + field.label[-1])
    check(ui.run())
    press(ui, "Посмотреть план")
    (r,) = db.history()
    q = db.get(r["id"])["plan"]["study"]
    meta = json.loads((db.root / "inbox" / q["design_file"]).read_text())
    assert q["contrast"] == "B / A"
    assert meta["cohort"]["design"] == "paired"
    assert [s["subject_id"] for s in meta["samples"]] == ["pair1", "pair2"] * 2
    assert not ui.json and r["state"] == "PREVIEWED"


def test_invalid_table_and_empty_qc(db):
    ui = choose(fresh(), "qc")
    assert any(b.disabled and b.label == "Посмотреть план" for b in ui.button)
    upload(db, "bad.tsv", b"gene_id\tC\tC\tD\tE\nX\tvalue\n")
    press(ui, "← Все шаблоны")
    ui.button(key="template-fit-go").click().run()
    assert not ui.exception and any("не подходит" in m.value for m in ui.error)
    assert db.history() == []


def test_library_search_and_repeat(db):
    engine = Engine(db)
    original = engine.prepare(
        Request(task="study", method="ORA", question="Весенние растения").plan(True)
    )
    engine.prepare(Request(task="search", question="Осень").plan(True))
    ui = fresh()
    check(ui.radio(key="pilot-page").set_value("Библиотека").run())
    check(ui.text_input(key="pilot-filter").set_value("весенн").run())
    assert len([b for b in ui.button if b.label == "К плану"]) == 1
    press(ui, "Повторить исследование")
    assert len(db.history()) == 2
    press(ui, "Посмотреть план")
    new = db.get(db.history()[0]["id"])
    assert new["id"] != original["id"] and new["plan"] == original["plan"]
    assert db.db.execute("SELECT COUNT(*) FROM decisions").fetchone() == (0,)
    assert db.db.execute("SELECT COUNT(*) FROM claims").fetchone() == (0,)


def test_upload_limit_before_reading(db, monkeypatch):
    from types import SimpleNamespace

    import streamlit as st

    oversized = SimpleNamespace(name="heavy.tsv", size=100_000_001)
    monkeypatch.setattr(st, "file_uploader", lambda *a, **kw: [oversized])
    ui = fresh()
    press(ui, "Создать исследование")
    ui.button(key="template-qc-go").click().run()
    assert not ui.exception and any("100 000 000" in m.value for m in ui.error)
    assert not db.history() and not (db.root / "inbox" / "heavy.tsv").exists()


def test_template_report_and_valid_qc(db):
    ui = choose(fresh(), "example")
    press(ui, "Открыть готовый отчёт")
    assert any("19 генов" in m.value for m in ui.subheader)
    assert db.history() == []
    upload(db, "report.tsv", b"Sample\tTotal Sequences\tadapter_content\nS1\t111\twarn\n")
    ui = choose(fresh(), "qc")
    check(ui.multiselect[0].set_value(["report.tsv"]).run())
    press(ui, "Посмотреть план")
    (preview,) = db.history()
    assert db.get(preview["id"])["plan"]["study"]["before"] == ["report.tsv"]
    assert preview["state"] == "PREVIEWED"
