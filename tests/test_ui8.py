"""Final engineering checks before handing the study panel to a user."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from rnaseq_assistant.store import Store


@pytest.fixture(autouse=True)
def script_path(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))


def test_new_workspace_needs_consent(tmp_path, monkeypatch):
    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    ui = AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=70).run()
    for name in ("../escape", "piolt"):
        ui.text_input(key="workspace").set_value(name).run()
        assert not ui.exception and ui.text_input(key="workspace").value == "pilot"
        assert not (tmp_path / "projects" / name).exists()
        ui.button(key="cancel-project").click().run()
    ui.text_input(key="workspace").set_value("new").run()
    ui.button(key="create-project").click().run()
    assert not ui.exception and ui.text_input(key="workspace").value == "new"
    ui.text_input(key="workspace").set_value("pilot").run()
    assert not ui.exception and ui.text_input(key="workspace").value == "pilot"


def test_readiness_is_local(tmp_path, monkeypatch):
    import readiness

    db = Store(tmp_path, "pilot")
    monkeypatch.setattr(readiness, "PILOT", tmp_path)
    calls = []

    def inspect(*args):
        calls.append(args)
        return ""

    monkeypatch.setattr(readiness, "probe", inspect)
    monkeypatch.setattr(readiness, "space", lambda _: dict(remaining_estimate=0, free_bytes=0))
    assert readiness.checks(db) == dict.fromkeys(("M0", "Docker", "GO", "disk"), False)
    assert len(calls) == 1 and "inspect" in calls[0] and "run" not in calls[0]
    assert not db.history()
    db.db.close()


def test_stand_rejects_working_project(tmp_path):
    import ui8_seed

    with pytest.raises(ValueError):
        ui8_seed.seed(tmp_path / "work")
    assert not (tmp_path / "work").exists()


def test_context_and_missing_pair(monkeypatch):
    import guide
    from assistant_ui import reply

    messages = []
    tables = []
    monkeypatch.setattr(guide.st, "info", messages.append)
    monkeypatch.setattr(guide.st, "dataframe", lambda data, **kw: tables.append(data))
    for language, phrase, missing in [("ru", "памяти", "Нет пары"), ("en", "memory", "No pair")]:
        g = guide.Guide(language)
        answer = reply(g, "m4ui", None)
        assert answer["guide_example"] and "task" not in answer
        g.incident("memory")
        assert phrase in messages[-1]
        g.quality(
            {
                "comparison": True,
                "samples": [dict(sample="S1", reads_delta=None, outstanding={}, resolved=[])],
            }
        )
        assert missing in tables[-1][0].values()
