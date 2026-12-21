"""On-demand local checks for the guided example. Never download or run tools on data."""

import json
from pathlib import Path

from rnaseq_assistant import launch
from rnaseq_assistant.doctor import digest, probe
from rnaseq_assistant.enrichment import prepare_go
from rnaseq_assistant.store import Store, space
from rnaseq_assistant.study import PILOT
from rnaseq_assistant.workflow import limits


def checks(store: Store) -> dict[str, bool]:
    """Report each prerequisite independently before a guided preview."""
    try:
        matrix = PILOT / "results-six" / "salmon" / launch.COUNT
        data = digest(matrix) == launch.PILOT_HASH and all(
            (PILOT / "fastq" / (row["sra_run"] + ".fastq.gz")).is_file() for row in launch.samples()
        )
    except (OSError, ValueError):
        data = False
    try:
        prepare_go(store.home)
        go = True
    except (OSError, ValueError):
        go = False
    images = json.loads(Path("locks/pilot.json").read_text())["images"]
    r = next(item for item in images if "/r-base_" in item["ref"])
    image = probe(
        "docker",
        "--host",
        "unix:///var/run/docker.sock",
        "image",
        "inspect",
        "--format",
        "{{.Id}}",
        r["ref"],
    )
    return {
        "M0": data,
        "Docker": image == r["id"],
        "GO": go,
        "disk": not limits(space(store), "reuse"),
    }
