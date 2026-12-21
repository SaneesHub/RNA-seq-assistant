"""Exercise the CLI in separate processes using a disposable fixture. No live permissions."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any


def main() -> None:
    """Compare process boundaries, same-scope grants and offline replay."""
    with TemporaryDirectory(prefix="m3-demo-") as home:

        def call(*args: str) -> Any:
            response = subprocess.run(
                ["rnaseq", "core", "--project", "fixture", *args],
                env={**os.environ, "RNA_HOME": home},
                check=True,
                text=True,
                capture_output=True,
                timeout=40,
            )
            return json.loads(response.stdout)

        preview = call("plan", "Найди GSE66666", "--dry-run")
        assert preview["state"] == "PREVIEWED" and not preview["outputs"]
        rejected = call("plan", "Find GSE66666")

        def decide(r: dict[str, Any], answer: str) -> Any:
            return call("decide", r["id"], answer, r["scope"], r["step"], str(r["version"]))

        paused = decide(rejected, "reject")
        assert call("resume", rejected["id"])["state"] == paused["state"] == "PAUSED"
        waiting = call("plan", "Найди GSE66666")
        rid = waiting["id"]
        assert call("resume", rid)["state"] == "WAITING"
        grant = decide(waiting, "approve")
        assert grant == decide(waiting, "approve")
        result = call("resume", rid)
        assert call("resume", rid) == result
        events = call("replay", rid)
        kinds = [row["event"]["type"] for row in events]
        assert kinds.count("approval") == 1 and "model" not in kinds
        assert result["state"] == "SUCCEEDED" and len(result["outputs"]) == 2
        artifact = result["outputs"][-1]["artifact"]
        cleanup = call("cleanup", artifact)
        assert call("storage")["files"][0]["artifact"] == artifact
        decide(cleanup, "approve")
        assert call("resume", cleanup["id"])["state"] == "SUCCEEDED"
        assert not call("storage")["files"] and call("replay", rid) == events
        print(
            json.dumps(
                {
                    "fixture": True,
                    "revision": subprocess.check_output(
                        ["git", "rev-parse", "HEAD"], text=True
                    ).strip()
                    if Path(".git").exists()
                    else None,
                    "source": result["manifest"]["source"],
                    "preview": preview["state"],
                    "rejection": paused["state"],
                    "transitions": [
                        row["payload"]["after"] for row in events if row["event"]["type"] == "state"
                    ],
                    "user_decisions": kinds.count("approval"),
                    "recorded_model_events": kinds.count("model"),
                    "verified_replay_after_cleanup": True,
                    "tool_completions": [
                        row["payload"]["action"]
                        for row in events
                        if row["event"]["type"] == "tool" and row["event"]["outcome"] == "ok"
                    ],
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
