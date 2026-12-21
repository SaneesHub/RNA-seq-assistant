"""Observe real Nextflow cache behavior on private copies, preserving the original study."""

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from rnaseq_assistant.doctor import digest
from rnaseq_assistant.store import Store, now
from rnaseq_assistant.study import PILOT
from rnaseq_assistant.workflow import location


def probe(store: Store, run_id: str, dest: Path) -> None:
    r = store.get(run_id)
    if not store.project.startswith("m52") or r["state"] != "SUCCEEDED":
        raise ValueError("Use a completed M5 test project")
    folder = location(store, r)
    binary = PILOT / "bin/nextflow"
    if digest(binary) != json.loads(Path("locks/pilot.json").read_text())["nextflow_sha256"]:
        raise ValueError("Changed Nextflow binary")
    dest.mkdir(parents=True, exist_ok=False)
    work = Path(tempfile.mkdtemp(prefix="cache-probe-", dir=store.root))
    inputs = work / "inputs"
    inputs.mkdir()
    tables = ["design.tsv", "de.tsv"]
    original = {f: digest(folder / f) for f in tables}
    for f in tables:
        shutil.copyfile(folder / f, inputs / f)
    shutil.copyfile("tests/acceptance/m52-cache.nf", work / "probe.nf")
    observations = []
    for case, expected in [
        ("cold", tables),
        ("warm", []),
        ("lost_output", ["design.tsv"]),
        ("input_changed", ["de.tsv"]),
        ("cache_unavailable", tables),
    ]:
        # Keep the displaced copies for inspection. Never touch the real nf-core cache.
        if case == "lost_output":
            outputs = list((work / "work").glob("*/*/design.tsv.sha256"))
            if len(outputs) != 1 or outputs[0].is_symlink():
                raise ValueError("Missing or ambiguous probe output")
            outputs[0].rename(work / "held-design.sha256")
        if case == "input_changed":
            with (inputs / "de.tsv").open("ab") as stream:
                stream.write(b"\n")
        if case == "cache_unavailable":
            (work / ".nextflow").rename(work / "held-cache")
        trace = dest / (case + ".tsv")
        args = [
            str(binary),
            "run",
            "probe.nf",
            "-ansi-log",
            "false",
            "-with-trace",
            str(trace.resolve()),
        ]
        if case != "cold":
            args.append("-resume")
        started = time.monotonic()
        result = subprocess.run(
            args,
            cwd=work,
            text=True,
            capture_output=True,
            timeout=180,
            env={**os.environ, "NXF_HOME": str(PILOT / "nxf"), "NXF_OFFLINE": "true"},
        )
        if result.returncode:
            raise RuntimeError(result.stdout[-1000:] + result.stderr[-1000:])
        duration = time.monotonic() - started
        with trace.open() as handle:
            rows = list(csv.DictReader(handle, delimiter="\t"))
        if len(rows) != 2:
            raise ValueError("Expected two independent tasks")
        observed = {}
        for f in tables:
            (row,) = [item for item in rows if item["name"].endswith(f"({f})")]
            state = "COMPLETED" if f in expected else "CACHED"
            observed[f] = row["status"]
            if row["status"] != state or row["exit"] != "0":
                raise ValueError((case, f, row))
            checksum = digest(inputs / f)
            outputs = list((work / "work").glob(row["hash"] + "*/" + f + ".sha256"))
            if len(outputs) != 1 or outputs[0].read_text().split()[0] != checksum:
                raise ValueError("Probe checksum mismatch")
        observations.append(
            dict(
                case=case,
                observed=observed,
                expected_recompute=expected,
                seconds=round(duration, 3),
                at=now(),
                inputs={f: digest(inputs / f) for f in tables},
            )
        )
        print(case, observed, flush=True)
    if original != {f: digest(folder / f) for f in tables} or store.get(run_id) != r:
        raise ValueError("Source altered")
    (dest / "probe.json").write_text(
        json.dumps(
            {
                "workflow_sha256": digest(work / "probe.nf"),
                "source_run": run_id,
                "source_unchanged": True,
                "cases": observations,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    db = Store(Path(os.environ["RNA_HOME"]), sys.argv[1], readonly=True)
    try:
        probe(db, sys.argv[2], Path(sys.argv[3]))
    finally:
        db.db.close()
