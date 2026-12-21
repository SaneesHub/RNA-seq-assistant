"""Check CLI/UI transitions and a small isolated development control."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest
from typer.testing import CliRunner

from rnaseq_assistant import experiments
from rnaseq_assistant.cli import app
from rnaseq_assistant.engine import Engine
from rnaseq_assistant.policy import sha
from rnaseq_assistant.store import Store


def cli(*args):
    result = CliRunner().invoke(app, ["core", *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_cli_to_streamlit(tmp_path, monkeypatch):
    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    run = cli("plan", "Find GSE66666")
    assert run["state"] == "WAITING"
    ui = AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=45).run()
    assert not ui.exception and not ui.error
    ui.radio(key="pilot-page").set_value("Подтверждения").run()
    assert not ui.exception and not ui.error
    next(b for b in ui.button if b.label == "Подтвердить выбор").click().run()
    ui.run()
    db = Store(tmp_path, "pilot")
    assert db.get(run["id"])["state"] == "READY"
    out = cli("resume", run["id"])
    assert out["state"] == "SUCCEEDED"
    ui.run()
    assert len(db.history()) == 1
    assert db.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
    assert db.db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1
    ui.radio(key="lang-pilot").set_value("en").run()
    for page in ("History", "Storage", "Experiments", "Settings", "Knowledge", "Chat", "Agents"):
        ui.radio(key="pilot-page").set_value(page).run()
        assert not ui.exception and not ui.error, page
        if page == "Experiments":
            assert ui.selectbox(key="trial-pilot-en").value == "qc-review"
            tables = [m.value for m in ui.markdown if "trial-table" in m.value]
            assert len(tables) == 1 and "Priority set by" in tables[0]
            assert len(ui.get("download_button")) == 2
    next(b for b in ui.button if b.label == "Preview plan").click().run()
    assert not ui.exception and not ui.error
    assert cli("history")[0]["state"] == "PREVIEWED"
    ui.text_input[0 if ui.text_input[0].label.startswith("Проект") else -1].set_value("other").run()
    ui.button(key="create-project").click().run()
    assert not ui.exception and not ui.error
    assert Store(tmp_path, "other").history() == []
    db.db.close()


def test_experiment(tmp_path, monkeypatch):
    db = Store(tmp_path, "isolated")
    with pytest.raises(ValueError):
        experiments.compare(db)
    with pytest.raises(ValueError):
        experiments.trial(db, "llm_rag", "")
    row = experiments.trial(db, "baseline", "")
    assert row["state"] == "SUCCEEDED" and not row["retrieved"]
    assert Engine(db).status(row["run"])["plan"]["study"]["task"] == "qc"
    docs = json.loads(Path("examples/m3-sources.json").read_text())["documents"]
    meta = {"documents": [d | {"text_sha256": sha(d["text"])} for d in docs]}
    key = sha(meta)
    (db.root / "indexes" / (key + ".json")).write_text(json.dumps(meta))
    db.remember("snapshot", key)

    def child(args, **kw):
        return SimpleNamespace(stdout=json.dumps(row | {"variant": args[-2], "answer": "=formula"}))

    monkeypatch.setattr(experiments.subprocess, "run", child)
    result = experiments.compare(db)
    assert [r["variant"] for r in result["rows"]] == list(experiments.VARIANTS)
    folder = experiments.directory(db) / result["id"]
    assert "'=formula" in (folder / "metrics.csv").read_text()
    assert json.loads((folder / "metrics.json").read_text()) == result
    assert not list(experiments.directory(Store(tmp_path, "other")).iterdir())
    db.db.close()


def test_stage_incident(tmp_path, monkeypatch):
    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    log = tmp_path / "issue.txt"
    log.write_text("invalid option")
    assert cli("stage", str(log))["file"] == "issue.txt"
    spec = tmp_path / "request.json"
    spec.write_text(json.dumps({"task": "incident", "tool": "STAR", "log": "issue.txt"}))
    assert cli("study", str(spec), "--dry-run")["state"] == "PREVIEWED"
    assert cli("study", str(spec))["outputs"][0]["category"] == "parameter"


def test_qc_review_ui(tmp_path, monkeypatch):
    from rnaseq_assistant.experiments import INPUT, QUESTION

    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    (tmp_path / "raw.tsv").write_text(INPUT)
    cli("stage", str(tmp_path / "raw.tsv"))
    request = tmp_path / "qc.json"
    request.write_text(
        json.dumps(dict(task="qc", question=QUESTION, before=["raw.tsv"], advice="llm_rag"))
    )
    r = cli("study", str(request))
    assert r["outputs"][0]["advice"]["rejection"] == "no_verified_qc_source"
    ui = AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=45).run()
    ui.radio(key="pilot-page").set_value("История").run()
    assert not ui.exception and not ui.error
    assert any("Показаны правила QC" in item.value for item in ui.warning)
    assert any("не изменяет FASTQ" in item.value for item in ui.text)


def app_view(tmp_path, monkeypatch):
    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    return AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=45).run()


def press(ui, label):
    next(b for b in ui.button if b.label == label).click().run()
    assert not ui.exception and not ui.error
    assert len(ui.json) == 0


def test_example_view_and_repeat(tmp_path, monkeypatch):
    from rnaseq_assistant import workflow

    monkeypatch.setattr(workflow, "preflight", lambda *a: {"mode": "reuse"})
    ui = app_view(tmp_path, monkeypatch)
    press(ui, "Открыть готовый отчёт")
    assert any("19 генов" in h.value for h in ui.subheader)
    assert Store(tmp_path, "pilot").history() == []
    press(ui, "Повторить опыт")
    assert ui.text_input(key="workspace").value == "demo4"
    assert Store(tmp_path, "demo4").history() == []
    assert any("План повторного опыта" in line.value for line in ui.subheader)
    press(ui, "Посмотреть план")
    press(ui, "Начать исследование")
    db = Store(tmp_path, "demo4")
    history = db.history()
    assert [r["state"] for r in history] == ["WAITING", "PREVIEWED"]
    r = db.get(history[0]["id"])
    assert r["plan"]["study"] == json.loads(Path("M4-results/pilot.json").read_text())["pilot"]
    ui.run()
    assert db.history() == history
    press(ui, "Подтвердить выбор")
    assert db.history()[0]["state"] == "READY"
    assert db.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
    press(ui, "← К обзору")
    press(ui, "Продолжить учебный опыт")
    assert len(db.history()) == 2 and any(b.label == "Продолжить" for b in ui.button)
    db.db.close()


def test_explained_preview(tmp_path, monkeypatch):
    ui = app_view(tmp_path, monkeypatch)
    ui.radio(key="pilot-page").set_value("Агенты").run()
    press(ui, "Посмотреть план")
    assert cli("history")[0]["state"] == "PREVIEWED"
    plan = next(m.value for m in ui.markdown if "study-plan" in m.value and "<ol" in m.value)
    assert plan.count("<li ") == 9 and plan.count("Ваше решение") == 2
    assert "dataset.select" not in plan
    ui.radio(key="pilot-page").set_value("История").run()
    assert "Предпросмотр" in ui.selectbox[0].options[0]
    press(ui, "Проверить журнал без вычислений")
    assert len(cli("history")) == 1


def test_repeat_en(tmp_path, monkeypatch):
    ui = app_view(tmp_path, monkeypatch)
    ui.radio(key="lang-pilot").set_value("en").run()
    press(ui, "Repeat the study")
    assert any(b.label == "Preview plan" for b in ui.button)
    press(ui, "← Back to overview")
    press(ui, "View saved report")
    assert any("19 genes" in h.value for h in ui.subheader)


def test_repeat_resume_after_page_reload(tmp_path, monkeypatch):
    """Use recorded measurements to check both decisions without starting external tools."""
    import shutil

    from rnaseq_assistant import workflow

    fixture = Path("M4-results/pilot")
    record = json.loads(Path("M4-results/pilot.json").read_text())
    monkeypatch.setattr(workflow, "preflight", lambda *a: {"mode": "reuse"})
    dispatch = workflow.Domain.execute
    calls = []

    def stub(self, action):
        calls.append(action)
        if action in ("inputs.acquire", "pipeline.run"):
            return {"blocked": False}
        if action == "de.compute":
            return record["stats"]
        if action == "report.render":
            shutil.copytree(fixture, self.folder, dirs_exist_ok=True)
        if action in ("report.render", "enrichment.run", "qc.review"):
            name = "enrichment" if action == "enrichment.run" else action
            return json.loads((fixture / (name + ".json")).read_text())
        return dispatch(self, action)

    monkeypatch.setattr(workflow.Domain, "execute", stub)
    ui = app_view(tmp_path, monkeypatch)
    press(ui, "Повторить опыт")
    press(ui, "Посмотреть план")
    press(ui, "Начать исследование")
    press(ui, "Подтвердить выбор")
    press(ui, "Продолжить")
    assert [m.value for m in ui.metric][:3] == ["32 309", "19", "25 507"]
    assert "enrichment.run" not in calls
    new_page = app_view(tmp_path, monkeypatch)
    press(new_page, "Продолжить учебный опыт")
    assert "Подтвердить выбор" in [b.label for b in new_page.button]
    press(new_page, "Подтвердить выбор")
    press(new_page, "Продолжить")
    new_page.run()
    assert not new_page.exception and not new_page.error
    assert calls == record["actions"]
    assert any("Насколько похожи" in h.value for h in new_page.subheader)
    db = Store(tmp_path, "demo4")
    history = db.history()
    assert [r["state"] for r in history] == ["SUCCEEDED", "PREVIEWED"]
    fresh = app_view(tmp_path, monkeypatch)
    press(fresh, "Открыть мой отчёт")
    assert any("Насколько похожи" in h.value for h in fresh.subheader)
    assert db.history() == history and calls == record["actions"]
    db.db.close()
