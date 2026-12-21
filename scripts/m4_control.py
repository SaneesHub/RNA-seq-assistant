"""Build the offline control in a disposable fixture, leaving user indexes unchanged."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from rnaseq_assistant.engine import Engine
from rnaseq_assistant.experiments import compare
from rnaseq_assistant.policy import Plan
from rnaseq_assistant.store import Store


def main() -> None:
    with TemporaryDirectory(prefix="m4-development-") as tmp:
        store = Store(Path(tmp), "fixture")
        e = Engine(store)
        docs = json.loads(Path("examples/m3-sources.json").read_text())
        plan = Plan.model_validate({"steps": [{"action": "knowledge.refresh", "args": docs}]})
        r = e.resume(e.prepare(plan)["id"])
        assert r["state"] == "WAITING"
        e.decide(r["id"], "approve", r["scope"], r["step"], r["version"])
        assert e.resume(r["id"])["state"] == "SUCCEEDED"
        control = compare(store)
        folder = store.root / "experiments" / control["id"]
        target = Path("M4-results/qc-review")
        target.mkdir(parents=True, exist_ok=True)
        for ext in ("json", "csv"):
            shutil.copyfile(folder / ("metrics." + ext), target / ("metrics." + ext))
        for row in control["rows"]:
            print(row["variant"], row["state"], row.get("answer"), row.get("sources"))
            if "run" in row:
                events = store.replay(row["run"])
                (target / (row["variant"] + ".jsonl")).write_text(
                    "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)
                )
        store.db.close()
        for row in control["rows"]:
            assert row["state"] in ("SUCCEEDED", "FALLBACK")
            assert "не изменяет FASTQ" in row["answer"]
            assert row["priority"] == "adapter_content"
            assert set(row["sources"]) <= ({"qc"} if row["variant"] == "llm_rag" else set())


if __name__ == "__main__":
    main()
