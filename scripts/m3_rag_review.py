"""Report retrieved excerpts and model claims for small development-only probes."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from rnaseq_assistant.engine import Engine
from rnaseq_assistant.policy import Plan
from rnaseq_assistant.store import Store


def main() -> None:
    with TemporaryDirectory(prefix="m3-rag-") as home:
        e = Engine(Store(Path(home), "fixture"))

        def submit(action: str, args: dict[str, Any]) -> dict[str, Any]:
            plan = Plan.model_validate({"steps": [{"action": action, "args": args}]})
            return e.resume(e.prepare(plan)["id"])

        r = submit("knowledge.refresh", json.loads(Path("examples/m3-sources.json").read_text()))
        assert r["state"] == "WAITING"
        e.decide(r["id"], "approve", r["scope"], r["step"], r["version"])
        snapshot = e.resume(r["id"])["outputs"][0]["snapshot"]
        question = "Сколько попыток восстановления на инцидент?"
        cases = [
            ("llm", question),
            ("llm_rag", question),
            ("llm_rag", "Does Replay call a language model?"),
            ("llm_rag", "Сколько минут занял запуск пилота GSE66666 на ноутбуке?"),
        ]
        for variant, query in cases:
            answer = submit(
                "knowledge.lookup",
                {
                    "query": query,
                    "variant": variant,
                    "evaluation": True,
                    "snapshot": snapshot if variant == "llm_rag" else "",
                },
            )
            row: dict[str, Any] = {"question": query, "variant": variant, "state": answer["state"]}
            if answer["state"] == "SUCCEEDED":
                output = answer["outputs"][0]
                row.update(
                    answer=output["answer"],
                    citations=output["sources"],
                    raw_source_ids=output["model"]["response"]["sources"],
                    support=output["support"],
                    model_digest=output["model"]["digest"],
                    prompt_sha256=output["model"]["prompt_sha256"],
                    retrieval=output["retrieval"],
                )
            else:
                row["error"] = e.store.replay(answer["id"])[-2]["payload"]
            print(json.dumps(row, ensure_ascii=False), flush=True)
        e.db.close()


if __name__ == "__main__":
    main()
