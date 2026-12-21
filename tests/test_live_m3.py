"""Run only with the explicit loopback Ollama test launcher."""

import json
import os
from pathlib import Path

import pytest

from rnaseq_assistant.engine import Engine
from rnaseq_assistant.policy import Plan
from rnaseq_assistant.store import Store


@pytest.mark.heavy
@pytest.mark.skipif(not os.environ.get("RNA_OLLAMA_PORT"), reason="Explicit local Ollama test")
def test_local_ollama(tmp_path: Path) -> None:
    engine = Engine(Store(tmp_path, "fixture"))
    docs = json.loads(Path("examples/m3-sources.json").read_text())
    plan = Plan.model_validate({"steps": [{"action": "knowledge.refresh", "args": docs}]})
    run = engine.resume(engine.prepare(plan)["id"])
    assert run["state"] == "WAITING"
    engine.decide(run["id"], "approve", run["scope"], run["step"], run["version"])
    indexed = engine.resume(run["id"])
    assert indexed["state"] == "SUCCEEDED", engine.store.replay(run["id"])[-2:]
    key = indexed["outputs"][0]["snapshot"]
    print("Index", key)
    for question in (
        "Сколько попыток восстановления на инцидент?",
        "Does Replay call a language model?",
    ):
        lookup = Plan.model_validate(
            {
                "steps": [
                    {
                        "action": "knowledge.lookup",
                        "args": {"snapshot": key, "query": question, "evaluation": True},
                    }
                ]
            }
        )
        reply = engine.resume(engine.prepare(lookup)["id"])
        assert reply["state"] == "SUCCEEDED", engine.store.replay(reply["id"])[-2:]
        out = reply["outputs"][0]
        print(question, out["answer"], out["sources"])
        assert out["retrieval"]["hits"]
        assert set(out["sources"]) <= {h["source_id"] for h in out["retrieval"]["hits"]}
        assert engine.store.replay(reply["id"])[-1]["payload"]["after"] == "SUCCEEDED"
