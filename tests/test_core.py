"""M3 authority, storage, crash and contract regressions."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from typer.testing import CliRunner

from rnaseq_assistant import knowledge
from rnaseq_assistant.cli import app
from rnaseq_assistant.engine import Engine
from rnaseq_assistant.policy import ACTIONS, Plan, authorize, clean
from rnaseq_assistant.store import Store, inspect, space
from rnaseq_assistant.supervisor import route


def tool(action, **args):
    return Plan.model_validate({"steps": [{"action": action, "args": args}]})


def advance(e, p):
    return e.resume(e.prepare(p)["id"])


def reply(e, r, decision="approve"):
    return e.decide(r["id"], decision, r["scope"], r["step"], r["version"])


@pytest.fixture
def engine(tmp_path):
    return Engine(Store(tmp_path, "one"))


@pytest.mark.parametrize(
    ("entry", "ru", "en"),
    [
        ("smart_launch", "Найди данные", "Find a dataset"),
        ("adaptive_qc", "Проверь качество", "Check FastQC"),
        ("post_de", "Обогащение", "Interpret DESeq2"),
        ("self_healing", "Сбой Salmon", "STAR failed"),
    ],
)
def test_routes(engine, entry, ru, en):
    for query in (ru, en):
        r = advance(engine, route(query, True))
        assert r["plan"]["entry"] == entry and r["state"] == "PREVIEWED"
        assert not any(x["event"]["type"] == "tool" for x in engine.store.replay(r["id"]))
    with pytest.raises(ValueError):
        route("QC and DESeq2")


def test_policy():
    schema = json.loads(Path("docs/architecture/contracts/record.schema.json").read_text())
    assert set(schema["$defs"]["step"]["properties"]["action"]["enum"]) == ACTIONS
    for action in ACTIONS:
        assert authorize(action, "dry-run", "research", set()) == "skip"
    assert authorize("storage.delete", "supervised", "local", set()) == "wait"
    assert authorize("pipeline.run", "supervised", "local", set()) == "deny"
    assert authorize("pipeline.run", "supervised", "local", {"dataset.select"}) == "allow"
    assert authorize("cloud.transfer", "supervised", "local", {"cloud.transfer"}) == "deny"
    assert authorize("arbitrary", "supervised", "local", set()) == "deny"
    assert authorize("storage.delete", "auto", "local", set()) == "deny"
    assert clean({"password": "abcdef", "details": ["Bearer abcdef"]}) == {
        "password": "[redacted]",
        "details": ["[redacted]"],
    }


def test_malformed():
    for action, args in [
        ("shell", {}),
        ("dataset.select", {"cmd": "go"}),
        ("de.compute", {"query": "x"}),
        ("catalog.search", {"query": "token=abcdef"}),
        ("knowledge.refresh", {"documents": []}),
        ("knowledge.lookup", {"query": "x", "evaluation": True}),
        (
            "knowledge.lookup",
            {"query": "x", "evaluation": True, "online_term": "x", "variant": "llm"},
        ),
    ]:
        with pytest.raises(ValueError):
            tool(action, **args)


def test_scoped(engine, tmp_path):
    e = engine
    r = advance(e, route("Find GSE66666"))
    assert r["state"] == "WAITING" and r["step"] == "s1"
    assert e.resume(r["id"]) == r
    new = e.prepare(route("Find Arabidopsis"), r["id"], r["version"])
    with pytest.raises(ValueError):
        reply(e, r)
    wait = e.resume(new["id"])
    assert wait["scope"] != r["scope"] and wait["revision"] == 2
    with pytest.raises(ValueError):
        reply(e, {**wait, "version": 0})
    refused = reply(e, wait, "reject")
    assert e.resume(r["id"])["state"] == refused["state"] == "PAUSED"
    with pytest.raises(ValueError):
        reply(e, wait)
    other = Engine(Store(tmp_path, "two"))
    with pytest.raises(ValueError):
        other.resume(r["id"])
    with pytest.raises(ValueError):
        Store(tmp_path, "../two")


def test_restart_replay(engine, tmp_path, monkeypatch):
    e = engine
    r = advance(e, route("Find GSE66666"))
    ready = reply(e, r)
    assert ready["state"] == "READY" and reply(e, r) == ready
    e.store.db.close()
    e = Engine(Store(tmp_path, "one"))
    done = e.resume(r["id"])
    assert done["state"] == "SUCCEEDED" and done["cursor"] == 2
    assert e.resume(r["id"]) == done
    assert e.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
    assert e.db.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 2
    validator = Draft202012Validator(
        json.loads(Path("docs/architecture/contracts/record.schema.json").read_text()),
        format_checker=FormatChecker(),
    )
    validator.validate(done["contract"])
    monkeypatch.setattr(knowledge, "local", lambda *a: pytest.fail("model"))
    monkeypatch.setattr(knowledge, "pubmed", lambda *a: pytest.fail("network"))
    events = Store(tmp_path, "one", True).replay(r["id"])
    for row in events:
        validator.validate(row["event"])
        if row["event"]["type"] == "approval":
            validator.validate(row["payload"])
    assert events[-1]["payload"]["after"] == "SUCCEEDED"
    path = e.store.logs / (r["id"] + ".jsonl")
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(lines[:-1]))
    with pytest.raises(ValueError):
        e.store.replay(r["id"])
    e.store.flush(r["id"])
    assert e.store.replay(r["id"]) == events
    path.write_text("bad\n")
    with pytest.raises(ValueError):
        e.store.replay(r["id"])


def test_interrupted(engine, monkeypatch):
    e = engine
    r = e.prepare(tool("catalog.search", query="x"))
    e._claim(r["id"])
    e.tools["catalog.search"] = lambda args: pytest.fail("duplicate submission")
    assert e.resume(r["id"])["state"] == "RECONCILING"
    assert e.resume(r["id"])["state"] == "RECONCILING"
    current = e.store.get(r["id"])
    e._record(current, {"receipt": "ok"}, 5)
    assert e.resume(r["id"])["outputs"] == [{"receipt": "ok"}]
    assert advance(e, route("Salmon failed"))["state"] == "PAUSED"
    stale = e.prepare(tool("dataset.select"))
    monkeypatch.setattr("rnaseq_assistant.engine.manifest", lambda: {"changed": True})
    assert e.resume(stale["id"])["state"] == "PAUSED"


def test_cleanup(engine, tmp_path):
    e = engine
    result = advance(e, tool("knowledge.lookup", query="q", variant="baseline"))
    artifact = result["outputs"][0]["artifact"]
    info = inspect(e.store, artifact)
    assert space(e.store)["files"] == [info]
    path = e.store.files / artifact
    request = advance(e, tool("storage.delete", **info))
    assert path.exists() and request["state"] == "WAITING"
    reply(e, request)
    assert e.resume(request["id"])["state"] == "SUCCEEDED"
    assert not path.exists()
    assert e.store.replay(result["id"])
    with pytest.raises(ValueError):
        inspect(e.store, artifact)
    with pytest.raises(ValueError):
        inspect(Store(tmp_path, "two"), artifact)


def test_protected_cleanup(engine, tmp_path):
    e = engine
    result = advance(e, tool("knowledge.lookup", query="q", variant="baseline"))
    artifact = result["outputs"][0]["artifact"]
    path = e.store.files / artifact
    request = advance(e, tool("storage.delete", **inspect(e.store, artifact)))
    reply(e, request)
    with e.store.transaction():
        e.store.save(e.store.get(result["id"]), "RUNNING", "simulate active lease")
    with pytest.raises(ValueError, match="Active"):
        inspect(e.store, artifact)
    with e.store.transaction():
        e.store.save(e.store.get(result["id"]), "SUCCEEDED", "release fixture")
    path.write_text("changed")
    assert e.resume(request["id"])["state"] == "FAILED"
    path.rename(tmp_path / "outside")
    path.symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError):
        inspect(e.store, artifact)
    assert (tmp_path / "outside").read_text() == "changed"


def test_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("RNA_HOME", str(tmp_path))
    runner = CliRunner()

    def call(*args):
        r = runner.invoke(app, ["core", *args])
        assert r.exit_code == 0, (r.stdout, r.exception)
        return json.loads(r.stdout)

    assert call("locale", "ru") == {"locale": "ru"}
    chat = runner.invoke(app, ["core", "chat"], input="Find GSE66666\n+ WT\n/exit\n")
    assert chat.exit_code == 0 and "Find GSE66666 WT" in chat.stdout
    r = call("plan", "Найди GSE66666")
    assert call("status", r["id"]) == r
    assert call("history")[0]["state"] == "WAITING"
    assert (
        call("decide", r["id"], "approve", r["scope"], r["step"], str(r["version"]))["state"]
        == "READY"
    )
    assert call("resume", r["id"])["state"] == "SUCCEEDED"
    assert call("replay", r["id"])[-1]["payload"]["after"] == "SUCCEEDED"
    assert call("ask", "hello", "--variant", "baseline")["state"] == "SUCCEEDED"
    assert (
        call("cleanup", call("storage")["files"][0]["artifact"], "--dry-run")["state"]
        == "PREVIEWED"
    )
    assert call("index", "examples/m3-sources.json", "--dry-run")["state"] == "PREVIEWED"
    assert runner.invoke(app, ["core", "status", "missing"]).exit_code == 2
    path = tmp_path / "plan.json"
    for bad in ('{"steps":[],"steps":[]}', "[]"):
        path.write_text(bad)
        assert runner.invoke(app, ["core", "submit", str(path)]).exit_code == 2
    path.write_text('{"steps":[]}')
    assert runner.invoke(app, ["core", "submit", str(path)]).exit_code == 2
    path.write_text(tool("dataset.select").model_dump_json())
    wait = call("submit", str(path))
    assert call("revise", wait["id"], str(path), str(wait["version"]))["revision"] == 2
