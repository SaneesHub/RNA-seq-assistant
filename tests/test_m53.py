"""M5.3 release integrity, materialized corpus and reviewer separation."""

import csv
import json
import os
import shutil
from io import StringIO
from pathlib import Path

import pytest

from rnaseq_assistant import benchmark as b
from rnaseq_assistant import knowledge
from rnaseq_assistant.engine import Engine
from rnaseq_assistant.policy import Plan
from rnaseq_assistant.store import Store


@pytest.fixture
def reviewer(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import check_benchmark

    return check_benchmark


@pytest.fixture
def data():
    return {f: json.loads((b.ROOT / f).read_text()) for f in b.manifest()["files"]}


def test_release(reviewer):
    record = reviewer.check()
    assert record["release"] == b.RELEASE
    assert record["counts"] == {
        "development": dict.fromkeys(reviewer.SCENARIOS, 1),
        "evaluation": dict.fromkeys(reviewer.SCENARIOS, 3),
    }
    assert len(record["sources"]) == 8
    rows = list(csv.DictReader(StringIO(reviewer.worksheet())))
    assert len(rows) == 12 and len({(r["task"], r["variant"]) for r in rows}) == 12
    assert all(r["task"].startswith("D") and not r["decision"] for r in rows)
    assert reviewer.worksheet() == Path("docs/learning/m53-review.csv").read_text()


@pytest.mark.parametrize("kind", ["question", "study", "log", "incident", "inputs"])
def test_split_overlap(reviewer, data, kind):
    src = data["development/D04.json"]
    dst = data["evaluation/E10.json"]
    if kind == "study":
        data["evaluation/E05.json"]["studies"] = data["development/D02.json"]["studies"]
    elif kind == "log":
        dst["inputs"]["log"] = src["inputs"]["log"].upper()
    else:
        dst[kind] = src[kind]
    with pytest.raises(ValueError, match=f"Overlap by {kind}"):
        reviewer.audit(data)


@pytest.mark.parametrize(
    "kind", ["decision", "alternative", "forbidden", "question", "study", "log"]
)
def test_no_answer_documents(reviewer, data, kind):
    t = data["evaluation/E10.json"]
    leak = {
        "study": data["evaluation/E01.json"]["studies"][0],
        "log": t["inputs"]["log"],
        "question": t["question"],
        **data["review/evaluation.json"][t["id"]],
    }[kind]
    data[b.CORPUS]["documents"][1]["text"] += " " + leak.upper()
    with pytest.raises(ValueError, match="in index"):
        reviewer.audit(data)


@pytest.mark.parametrize("kind", ["qc", "de", "incident", "provenance", "sources", "key", "extra"])
def test_bad_fixtures(reviewer, data, kind):
    if kind == "qc":
        data["evaluation/E04.json"]["inputs"]["after"] = {}
    if kind == "de":
        data["evaluation/E07.json"]["inputs"]["background"] = 1
    if kind == "incident":
        data["evaluation/E10.json"]["inputs"]["internal"] = 5
    if kind == "provenance":
        data["evaluation/E01.json"]["studies"] = []
    if kind == "sources":
        data["review/evaluation.json"]["E02"]["sources"] = ["unverified"]
    if kind == "key":
        del data["review/evaluation.json"]["E05"]
    if kind == "extra":
        data["evaluation/E04.json"]["answer"] = "leak"
    with pytest.raises(ValueError):
        reviewer.audit(data)


def test_drift(reviewer, tmp_path):
    root = shutil.copytree(b.ROOT, tmp_path / "copy")
    p = root / b.CORPUS
    p.write_text("{}")
    with pytest.raises(ValueError, match="drift"):
        b.corpus(root)
    with pytest.raises(ValueError, match="drift"):
        reviewer.check(root)
    (root / "knowledge_base" / "extra.txt").write_text("extra")
    with pytest.raises(ValueError, match="inventory"):
        reviewer.check(root)
    (root / "manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="drift"):
        b.packet("D01", root)


def test_packet_isolation(tmp_path):
    root = tmp_path / "inputs"
    root.mkdir()
    for name in ("manifest.json", "context.json", "development/D01.json"):
        (root / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(b.ROOT / name, root / name)
    prompt = b.packet("D01", root)
    assert set(prompt) == {"instructions", "scenario", "lang", "question", "inputs"}
    for invalid in ("../review", "D99"):
        with pytest.raises(ValueError):
            b.packet(invalid, root)
    p = root / "development/D01.json"
    p.unlink()
    p.symlink_to((b.ROOT / "development/D01.json").resolve())
    with pytest.raises(ValueError, match="Linked"):
        b.packet("D01", root)


def materialize(tmp_path):
    engine = Engine(Store(tmp_path, "isolated"))
    plan = Plan.model_validate({"steps": [{"action": "knowledge.refresh", "args": b.corpus()}]})
    r = engine.resume(engine.prepare(plan)["id"])
    assert r["state"] == "WAITING"
    engine.decide(r["id"], "approve", r["scope"], r["step"], r["version"])
    indexed = engine.resume(r["id"])
    assert indexed["state"] == "SUCCEEDED", engine.store.replay(r["id"])[-2:]
    return knowledge.Knowledge(engine.store), indexed["outputs"][0]["snapshot"]


def test_checked_context(tmp_path, monkeypatch):
    monkeypatch.setattr(
        knowledge.Knowledge, "vectors", lambda self, texts: [[1.0] * 384 for _ in texts]
    )
    monkeypatch.setattr(knowledge, "pubmed", lambda *_: pytest.fail("network"))
    monkeypatch.setattr(knowledge, "local", lambda *_: pytest.fail("model"))
    kb, key = materialize(tmp_path)
    for variant, kwargs in [
        ("other", {}),
        ("llm_rag", {}),
        ("llm", {"key": key}),
        ("llm_rag", {"kb": kb, "key": "0" * 64}),
    ]:
        with pytest.raises(ValueError):
            b.trial_context("D02", variant, **kwargs)
    a = b.trial_context("D02", "baseline")
    c = b.trial_context("D02", "llm")
    d = b.trial_context("D02", "llm_rag", kb, key)
    assert a["input_sha256"] == c["input_sha256"] == d["input_sha256"]
    assert a["prompt"] == c["prompt"] and not c["retrieved"]
    assert d["retrieved"] and d["retrieved"] == [x["source_id"] for x in d["prompt"]["evidence"]]
    kb.collection(key, False).upsert(
        ids=["extra.0"], documents=["not approved"], embeddings=[[1.0] * 384]
    )
    with pytest.raises(ValueError, match="Unreviewed"):
        b.trial_context("D02", "llm_rag", kb, key)
    (kb.store.root / "indexes" / (key + ".json")).write_text("{}")
    with pytest.raises(ValueError, match="metadata"):
        b.verify_index(kb, key)
    kb.store.db.close()


@pytest.mark.heavy
@pytest.mark.skipif(not os.environ.get("RNA_OLLAMA_PORT"), reason="Local embedding server required")
def test_real_reviewed_index(tmp_path, monkeypatch):
    kb, key = materialize(tmp_path)
    monkeypatch.setattr(knowledge, "pubmed", lambda *_: pytest.fail("network"))
    result = b.verify_index(kb, key)
    assert len(result["sources"]) == result["chunks"] == 8
    ctx = b.trial_context("D02", "llm_rag", kb, key)
    assert set(ctx["retrieved"]) <= set(result["sources"])
    print(
        json.dumps({**result, "release": b.RELEASE, "task": "D02", "retrieved": ctx["retrieved"]})
    )
    kb.store.db.close()
