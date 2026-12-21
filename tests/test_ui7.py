"""UI-7 quota, cleanup, comparison and project-isolation checks on temporary records."""

import csv
import json
from io import StringIO
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from rnaseq_assistant import doctor, experiments, workflow
from rnaseq_assistant.engine import Engine
from rnaseq_assistant.policy import Plan
from rnaseq_assistant.store import Store, inspect, space
from rnaseq_assistant.study import Request


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    store = Store(tmp_path, "pilot")
    yield store
    store.db.close()


def page(name, quota_error=False):
    ui = AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=70).run()
    ui.radio(key="pilot-page").set_value(name).run()
    assert not ui.exception
    if quota_error:
        assert len(ui.error) == 1 and "Квота превышена" in ui.error[0].value
    else:
        assert not ui.error
    return ui


def press(ui, label):
    b = next(b for b in ui.button if b.label == label)
    assert not b.disabled
    b.click().run()
    assert not ui.exception and not ui.error


def artifact(db):
    e = Engine(db)
    p = Plan.model_validate(
        {
            "steps": [
                {"action": "knowledge.lookup", "args": {"query": "test", "variant": "baseline"}}
            ]
        }
    )
    row = e.resume(e.prepare(p)["id"])
    return row["id"], row["outputs"][0]["artifact"]


def test_quota_in_settings_and_forecast(db, monkeypatch):
    from guide import Guide

    ui = page("Настройки")
    assert any("60 ГБ" in x.value for x in ui.markdown)
    ui.radio(key="lang-pilot").set_value("en").run()
    assert not ui.exception and any("60 GB" in x.value for x in ui.markdown)
    messages = []
    monkeypatch.setattr("guide.st.write", messages.append)
    monkeypatch.setattr("guide.st.caption", messages.append)
    for locale, unit in (("ru", "ГБ"), ("en", "GB")):
        for task in ("study", "qc"):
            messages.clear()
            Guide(locale).forecast({"task": task, "pipeline": "reuse", "live": False})
            assert f"60 {unit}" in messages[0]


def test_nested_storage(db, tmp_path, monkeypatch):
    folder = db.root / "studies" / "scope"
    folder.mkdir(parents=True)
    (folder / "a").write_bytes(b"xyz")
    (folder / "b").hardlink_to(folder / "a")
    (folder / "link").symlink_to(db.root / "state.sqlite")
    (db.root / "custom.txt").write_text("1234")
    (tmp_path / "evidence").mkdir()
    (tmp_path / "evidence" / "trace.tsv").write_text("trace")
    lock = {"images": [{"bytes": 32}], "models_bytes": 7}
    categories, free = doctor.storage_snapshot(tmp_path, db.root, tmp_path / "pilot", lock, False)
    assert categories["models"] == 7 and categories["images"] == 32
    assert categories["evidence"] >= 5
    assert "windows" not in free
    stats = space(db)
    assert stats["project_bytes"] == sum(stats["categories"].values())
    assert stats["categories"]["other"] == 4
    assert stats["categories"]["studies"] == 3 and stats["study_bytes"] == {"scope": 3}
    assert stats["project_bytes"] == stats["database"] + 7
    assert sum(stats["quota_categories"].values()) == stats["retained_estimate"]
    assert stats["remaining_estimate"] + stats["retained_estimate"] == stats["quota_bytes"]
    monkeypatch.setattr(doctor, "probe", lambda *a: "incomplete")
    assert space(db)["remaining_estimate"] is None


@pytest.mark.parametrize("mode", ["reuse", "nextflow", "acquire"])
def test_reserve_boundary(db, mode, monkeypatch):
    reserve = workflow.RESERVES[mode]
    disks = dict(linux=reserve, checkout=reserve, windows=reserve)
    stats = dict(remaining_estimate=reserve, free_bytes=reserve, disks=disks)
    monkeypatch.setattr(workflow, "space", lambda db: stats)
    assert workflow.limits(stats, mode) == []
    for key in disks:
        for value in (None, reserve - 1):
            disks[key] = value
            assert workflow.limits(stats, mode) == [key]
            with pytest.raises(ValueError, match="headroom"):
                workflow.preflight(db, Request(task="study", pipeline=mode))
        disks[key] = reserve
    stats["remaining_estimate"] = -1
    assert workflow.limits(stats, mode) == ["quota"]


def test_storage_messages(db, monkeypatch):
    data = {"linux": 10**11, "checkout": 10**11, "windows": 10**9 - 1}
    used = doctor.project_quota() + 100
    monkeypatch.setattr(doctor, "storage_snapshot", lambda *a: ({"pilot": used}, data))
    ui = page("Хранилище", quota_error=True)
    assert any("Windows" in x.value for x in ui.warning)
    assert any("квота" in x.value.lower() for x in ui.warning)
    assert ui.metric[0].value == "0 байт"
    assert not any(b.label == "Предпросмотр удаления" for b in ui.button)
    monkeypatch.setattr(doctor, "storage_snapshot", lambda *a: ({"pilot": 10**9}, data))
    data["windows"] = None
    press(ui, "Обновить данные о диске")
    assert ui.metric[1].value == "Нет данных"
    assert not db.history()


def test_cleanup_rejection_and_active(db):
    rid, key = artifact(db)
    before = inspect(db, key)
    ui = page("Хранилище")
    press(ui, "Предпросмотр удаления")
    request = db.history()[0]
    assert request["state"] == "WAITING"
    assert inspect(db, key) == before
    press(ui, "Предпросмотр удаления")
    assert len(db.history()) == 2
    assert any("Replay" in w.value for w in ui.warning)
    press(ui, "Отклонить")
    assert inspect(db, key) == before
    assert db.get(request["id"])["state"] == "PAUSED"
    events = db.replay(request["id"])
    assert any(e["payload"].get("decision") == "reject" for e in events)
    with db.transaction():
        db.save(db.get(rid), "RUNNING", "active")
    press(ui, "Обновить данные о диске")
    assert space(db)["protected_files"] == 1
    assert not any(b.label == "Предпросмотр удаления" for b in ui.button)
    assert (db.files / key).exists()


def test_cleanup_only_after_resume(db):
    rid, key = artifact(db)
    ui = page("Хранилище")
    press(ui, "Предпросмотр удаления")
    cleanup = db.history()[0]["id"]
    press(ui, "Подтвердить выбор")
    assert (db.files / key).exists() and db.get(cleanup)["state"] == "READY"
    press(ui, "Продолжить")
    assert not (db.files / key).exists() and db.replay(rid)
    assert any(e["payload"].get("removed") == key for e in db.replay(cleanup))


def test_example_and_export(db):
    from comparison_ui import EXAMPLE, cell_values, load_trial
    from guide import Guide

    trial = load_trial(db, EXAMPLE)
    csv_bytes = experiments.metrics_csv(trial["rows"])
    assert csv_bytes.decode().splitlines() == EXAMPLE.with_suffix(".csv").read_text().splitlines()
    rows = list(csv.DictReader(StringIO(csv_bytes.decode())))
    for a, b in zip(rows, trial["rows"], strict=True):
        assert a == {k: str(v) for k, v in b.items()}
    for lang in ("ru", "en"):
        cells = [cell_values(Guide(lang), r) for r in trial["rows"]]
        assert [x[1].split()[0].replace(",", ".") for x in cells] == ["0.123", "8.307", "12.029"]
        assert len({x[3] for x in cells}) == 1 and cells[0][2] != cells[1][2] == cells[2][2]
        assert cells[2][6] == cells[2][7] != cells[0][7]
    ui = page("Эксперименты")
    assert any("воздержалась" in m.value for m in ui.info)
    table = next(m.value for m in ui.markdown if "trial-table" in m.value)
    assert table.count("<td>Правила</td>") == 3 and "12,029 с" in table
    assert len(ui.get("download_button")) == 2 and not db.history()
    assert ui.button(key="pilot-compare").disabled


def test_local_trial_and_bad_records(db, tmp_path):
    from comparison_ui import EXAMPLE, cell_values, load_trial
    from guide import Guide

    trial = load_trial(db, EXAMPLE)
    root = experiments.directory(db) / trial["id"]
    root.mkdir()
    target = root / "metrics.json"
    target.write_text(json.dumps(trial))
    with pytest.raises(ValueError):
        load_trial(db, target)
    for row in trial["rows"]:
        row.update(state="FAILED")
        for field in ("run", "python_rss_kib", "time_ms", "priority_origin", "model_called"):
            row.pop(field)
    target.write_text(json.dumps(trial))
    assert load_trial(db, target) == trial
    assert cell_values(Guide("en"), trial["rows"][0])[1] == "Unknown"
    other = Store(tmp_path, "other")
    with pytest.raises(ValueError):
        load_trial(other, target)
    other.db.close()
    target.write_text(json.dumps(trial | {"rows": trial["rows"][:2]}))
    with pytest.raises(ValueError, match="Incomplete"):
        load_trial(db, target)
    target.unlink()
    target.symlink_to(EXAMPLE.resolve())
    with pytest.raises(ValueError, match="Linked"):
        load_trial(db, target)


def test_control_button_uses_project(db, monkeypatch):
    calls = []

    def fake(store):
        calls.append(store.project)
        trial = {
            "id": "a" * 32,
            "at": "2026-12-20",
            "rows": [{"state": "FAILED", "variant": mode} for mode in experiments.VARIANTS],
        }
        folder = experiments.directory(store) / trial["id"]
        folder.mkdir()
        (folder / "metrics.json").write_text(json.dumps(trial))
        return trial

    db.remember("snapshot", "approved")
    monkeypatch.setattr("comparison_ui.compare", fake)
    ui = page("Эксперименты")
    press(ui, "Сравнить три режима")
    assert any("с ошибкой" in x.value for x in ui.warning)
    assert ui.selectbox(key="trial-pilot-ru").value == "a" * 32
    ui.run()
    assert calls == ["pilot"]


def test_private_control_without_ollama(db, monkeypatch):
    from comparison_ui import load_trial

    from rnaseq_assistant.knowledge import Knowledge

    def unavailable(*args):
        raise OSError("offline")

    monkeypatch.setattr(Knowledge, "verify", unavailable)
    monkeypatch.setattr(Knowledge, "retrieve", lambda *args: [])
    token = "b" * 64
    db.remember("snapshot", token)
    rows = []
    for mode in experiments.VARIANTS:
        fresh = Store(db.home, db.project)
        try:
            rows.append(experiments.trial(fresh, mode, token))
        finally:
            fresh.db.close()
    assert [r["state"] for r in rows] == ["SUCCEEDED", "FALLBACK", "FALLBACK"]
    folder = experiments.directory(db) / ("b" * 32)
    folder.mkdir()
    path = folder / "metrics.json"
    path.write_text(json.dumps({"id": folder.name, "at": "2026-12-20", "rows": rows}))
    assert load_trial(db, path)["rows"] == rows
    ui = page("Эксперименты")
    assert ui.selectbox(key="trial-pilot-ru").value == folder.name
    assert not any("воздержалась" in m.value for m in ui.info)
    ui.radio(key="lang-pilot").set_value("en").run()
    assert ui.selectbox(key="trial-pilot-en").value == folder.name
    ui.selectbox(key="trial-pilot-en").select("qc-review").run()
    assert any("abstained" in m.value for m in ui.info)
