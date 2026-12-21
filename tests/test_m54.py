"""Development-only rehearsal, local model adapter, evidence isolation and Replay."""

import csv
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from rnaseq_assistant import rehearsal as r
from rnaseq_assistant.policy import encode


def test_rehearsal(tmp_path, monkeypatch):
    docs = r.b.corpus()["documents"]
    monkeypatch.setattr(
        r.knowledge.Knowledge, "vectors", lambda self, texts: [[1.0] * 384 for _ in texts]
    )
    monkeypatch.setattr(r.knowledge.Knowledge, "retrieve", lambda *_: docs)
    monkeypatch.setattr(r.knowledge.Knowledge, "verify", lambda *_: "model-pin")
    monkeypatch.setattr(r.knowledge, "pubmed", lambda *_: pytest.fail("network"))
    prompts = []

    def model(path, request):
        assert (
            path == "generate" and request["keep_alive"] == 0 and request["options"]["seed"] == 42
        )
        prompt = json.loads(request["prompt"])
        assert set(prompt) == {"case", "evidence"}
        prompts.append(prompt)
        return {"response": encode({"answer": "reply", "cited": []})}

    monkeypatch.setattr(r.knowledge, "local", model)

    def worker(args, **kwargs):
        task, variant, home, key = args[-4:]
        return SimpleNamespace(stdout=encode(r.answer(task, variant, Path(home), key)))

    original = subprocess.run

    def dispatch(args, *a, **kw):
        if isinstance(args, list) and "worker" in args:
            return worker(args, **kw)
        return original(args, *a, **kw)

    monkeypatch.setattr(r.subprocess, "run", dispatch)
    folder = tmp_path / "new"
    result = r.run(folder)
    assert len(prompts) == 8
    rows = result["rows"]
    assert len(rows) == len(set((row["task"], row["variant"]) for row in rows)) == 12
    assert all(row["state"] == "SUCCEEDED" and not row["tool_calls"] for row in rows)
    for task in r.TASKS:
        group = [x for x in rows if x["task"] == task]
        assert len({x["input_sha256"] for x in group}) == 1
        for row in group:
            assert bool(row["supplied"]) == (row["variant"] == "llm_rag")
            if row["task"] == "D02" and row["supplied"]:
                assert set(row["supplied"]) == {"qc", "compare"}
    monkeypatch.setattr(r.knowledge, "local", lambda *_: pytest.fail("inference"))
    monkeypatch.setattr(r.subprocess, "run", lambda *_a, **_k: pytest.fail("tool invocation"))
    assert r.replay(folder) == json.loads((folder / "metrics.json").read_text()) == result
    with (folder / "metrics.csv").open() as f:
        assert [x["run"] for x in csv.DictReader(f)] == [x["run"] for x in rows]
    with pytest.raises(FileExistsError):
        r.run(folder)
    with pytest.raises(ValueError, match="Development only"):
        r.answer("E01", "llm", tmp_path, "")
    file = folder / "00.json"
    file.write_text(encode(json.loads(file.read_text()) | {"answer": "mutated"}))
    with pytest.raises(ValueError, match="Receipt"):
        r.replay(folder)


def test_failed_trials(tmp_path, monkeypatch):
    monkeypatch.setattr(r, "index", lambda *_: "fixture")

    def timeout(*args, **kw):
        raise subprocess.TimeoutExpired("trial", 240)

    monkeypatch.setattr(r.subprocess, "run", timeout)
    folder = tmp_path / "timeouts"
    assert all(row["state"] == "FAILED" for row in r.run(folder)["rows"])
    (folder / "manifest.json").write_text('{"receipts":[]}')
    with pytest.raises(ValueError, match="Incomplete"):
        r.replay(folder)


def test_rules_and_rejection(tmp_path, monkeypatch):
    f = r.b.packet("D01")
    f["question"] = "undefined"
    with pytest.raises(ValueError):
        r.rules(f)
    f = r.b.packet("D03")
    f["inputs"].update(signed_stats=None, selected=0)
    assert "частичный" in r.rules(f)
    (tmp_path / "projects").mkdir()
    with pytest.raises(ValueError):
        r.index(tmp_path)
    r.Store(tmp_path, "rehearsal").db.close()
    monkeypatch.setattr(r.knowledge.Knowledge, "verify", lambda *_: "pin")
    monkeypatch.setattr(
        r.knowledge, "local", lambda *_: {"response": encode({"answer": "a", "cited": ["fake"]})}
    )
    assert r.answer("D03", "llm", tmp_path, "")["state"] == "REJECTED"
