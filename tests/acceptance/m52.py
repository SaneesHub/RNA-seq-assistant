"""Measure an explicitly approved M5 study. Run from the checkout in Ubuntu."""

import argparse
import csv
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from rnaseq_assistant.doctor import digest
from rnaseq_assistant.engine import Engine
from rnaseq_assistant.policy import encode
from rnaseq_assistant.store import Store, now, space
from rnaseq_assistant.study import Request
from rnaseq_assistant.workflow import location


def withhold(folder: Path, dest: Path) -> None:
    """Simulate a lost derived file exactly once in a new, dedicated study."""
    sheet = folder / "samplesheet.csv"
    held = folder / "held-sheet.csv"
    expected = json.loads((folder / "inputs.json").read_text())["samplesheet"]
    if (
        sheet.is_symlink()
        or not sheet.is_file()
        or sheet.stat().st_nlink != 1
        or held.exists()
        or held.is_symlink()
        or digest(sheet) != expected
    ):
        raise ValueError("Unexpected fault target")
    sheet.rename(held)
    if digest(held) != expected:
        raise ValueError("Unexpected backup identity")
    record = dict(
        at=now(),
        original_sha256=expected,
        held_sha256=digest(held),
        action="withhold derived samplesheet once after launch checks",
    )
    (dest / "fault.json").write_text(encode(record))


def measure(db: Store, run_id: str, dest: Path, inject: bool) -> None:
    run = Engine(db).status(run_id)
    request = Request.model_validate_json(Path("examples/m5-local.json").read_text())
    folder = location(db, run)
    if (
        not db.project.startswith("m52")
        or len(db.history()) != 1
        or run["plan"] != request.plan().model_dump()
        or run["state"] != "READY"
        or run["step"] != ("s1" if inject else "s6")
        or run["revision"] != 1
    ):
        raise ValueError("Expected a single, approved local M5 study at the requested step")
    log = folder / "nextflow.log"
    if inject and (log.exists() or (folder / "work").exists()):
        raise ValueError("Fault injection requires a new work directory")
    base = space(db)
    if (
        base["remaining_estimate"] is None
        or min(base["remaining_estimate"], *(v or 0 for v in base["disks"].values()))
        < (8 if inject else 1) * 10**9
    ):
        raise ValueError("Insufficient headroom")
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "base.json").write_text(encode(base))
    start = time.monotonic()
    stop = threading.Event()
    injected = threading.Event()
    steps = [step["action"] for step in run["plan"]["steps"]]

    def monitor():
        with (dest / "usage.csv").open("x") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(
                [
                    "utc",
                    "elapsed_s",
                    "wsl_total_B",
                    "wsl_used_B",
                    "swap_used_B",
                    "project_B",
                    "linux_free_B",
                    "windows_free_B",
                    "estimated_B",
                    "phase",
                ]
            )
            while True:
                final = stop.is_set()
                mem = {
                    line.split(":")[0]: int(line.split()[1]) * 1024
                    for line in Path("/proc/meminfo").read_text().splitlines()
                    if "kB" in line
                }
                # A task may retire its own temporary file during traversal.
                du = subprocess.run(["du", "-sb", "--", db.root], capture_output=True)
                if du.returncode == 0:
                    disk = int(du.stdout.split()[0])
                    phase = next(
                        (s for s in steps if not (folder / (s + ".json")).exists()), "done"
                    )
                    writer.writerow(
                        [
                            now(),
                            round(time.monotonic() - start, 3),
                            mem["MemTotal"],
                            mem["MemTotal"] - mem["MemAvailable"],
                            mem["SwapTotal"] - mem["SwapFree"],
                            disk,
                            shutil.disk_usage(db.home).free,
                            shutil.disk_usage("/mnt/c").free,
                            base["retained_estimate"] - base["project_bytes"] + disk,
                            phase,
                        ]
                    )
                    stream.flush()
                if final:
                    return
                stop.wait(3)

    def simulate_loss():
        while not stop.wait(0.05):
            if log.is_file():
                withhold(folder, dest)
                injected.set()
                return

    workers = [threading.Thread(target=monitor)]
    if inject:
        workers.append(threading.Thread(target=simulate_loss))
    with (dest / "result.json").open("x") as output:
        for thread in workers:
            thread.start()
        try:
            subprocess.run(
                ["rnaseq", "core", "--project", db.project, "resume", run_id],
                stdout=output,
                check=True,
            )
        finally:
            stop.set()
            for thread in workers:
                thread.join()
    (dest / "after.json").write_text(encode(space(db)))
    status = Engine(db).status(run_id)
    if inject:
        if not injected.is_set() or status["state"] != "WAITING" or status.get("step") != "s6":
            raise ValueError("Recovery did not reach the method decision")
        history = [
            json.loads(line) for line in (folder / "incidents.jsonl").read_text().splitlines()
        ]
        if [row["result"] for row in history] != ["reserved", "restored", "verified"]:
            raise ValueError("Review recovery evidence")
    elif status["state"] != "SUCCEEDED":
        raise ValueError("Study did not complete")
    print(run_id, status["state"], dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("run")
    parser.add_argument("output", type=Path)
    parser.add_argument("--withhold-sheet", action="store_true")
    args = parser.parse_args()
    store = Store(Path(os.environ["RNA_HOME"]), args.project, readonly=True)
    try:
        measure(store, args.run, args.output, args.withhold_sheet)
    finally:
        store.db.close()
