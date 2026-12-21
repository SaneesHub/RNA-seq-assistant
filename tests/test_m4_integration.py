"""Additional launch, pair and recovery boundaries."""

import json
from pathlib import Path

import pytest

from rnaseq_assistant import launch, workflow
from rnaseq_assistant.engine import Engine, pilot
from rnaseq_assistant.statistics import fit
from rnaseq_assistant.store import Store
from rnaseq_assistant.study import Request


def test_launch_config(tmp_path, monkeypatch):
    cfg = json.loads(Path("locks/pilot.json").read_text())
    target = tmp_path / "proof"
    target.mkdir()
    reads = {
        Path(name).name: h
        for h, name in (s.split() for s in Path("M0-results/fastq.sha256").read_text().splitlines())
    }
    hashes = reads | cfg["reference_sha256"] | {"nextflow": cfg["nextflow_sha256"]}
    old = launch.digest
    monkeypatch.setattr(launch, "digest", lambda f: hashes[f.name] if f.name in hashes else old(f))
    monkeypatch.setattr(launch, "PILOT", tmp_path)
    params = launch.inputs(target, Request(task="study", pipeline="nextflow"))
    assert len(params["samples"]) == 6
    commands = []
    monkeypatch.setattr(launch.subprocess, "check_output", lambda *a, **kw: cfg["pipeline_commit"])
    monkeypatch.setattr(launch.subprocess, "run", lambda cmd, **kw: commands.append(cmd))
    launch.launch(target, params)
    assert "-resume" not in commands[0] and "--skip_alignment" in commands[0]
    (target / ".nextflow").mkdir()
    (target / ".nextflow/history").touch()
    launch.launch(target, params, True)
    assert "-resume" in commands[1]
    assert "cpus: 1" in (target / "serial.config").read_text()
    (target / "samplesheet.csv").write_text("changed")
    with pytest.raises(ValueError):
        launch.launch(target, params)
    assert len(commands) == 2


def test_reservations(tmp_path, monkeypatch):
    monkeypatch.setattr(
        workflow, "space", lambda db: {"remaining_estimate": 0, "free_bytes": 10**11}
    )
    with pytest.raises(ValueError, match="headroom"):
        workflow.preflight(Store(tmp_path, "local"), Request(task="study", pipeline="acquire"))


def test_dry_and_reject(tmp_path, monkeypatch):
    def forbidden(*args):
        pytest.fail("No download or network authorized")

    e = Engine(Store(tmp_path, "local"))
    monkeypatch.setattr(launch, "public", forbidden)
    monkeypatch.setattr(launch, "inputs", forbidden)
    monkeypatch.setattr(workflow, "preflight", lambda *args: {})
    dry = Request(task="study", live=True, pipeline="acquire")
    assert e.resume(e.prepare(dry.plan(True))["id"])["state"] == "PREVIEWED"
    run = e.resume(e.prepare(Request(task="study").plan())["id"])
    e.decide(run["id"], "reject", run["scope"], run["step"], run["version"])
    assert e.resume(run["id"])["state"] == "PAUSED"
    with pytest.raises(ValueError, match="resolve"):
        e.prepare(Request(task="study", approved_ids=["a"], observed_sha="f" * 64).plan())


@pytest.mark.heavy
def test_paired_r(tmp_path):
    """Use simulated counts only. No pairing is inferred for the real pilot."""
    import numpy as np
    import pandas as pd

    cohort = pilot()["cohort"]
    ids = list("abcdef")
    cohort.update(sample_ids=ids, design="paired", levels=["first", "second"])
    samples = [
        {"sample_id": s, "group": cohort["levels"][i // 3], "subject_id": f"person{i % 3}"}
        for i, s in enumerate(ids)
    ]
    rng = np.random.default_rng(42)
    counts = pd.DataFrame(
        rng.negative_binomial(3, 0.12, (1500, 6)),
        columns=ids,
        index=[f"sim{i}" for i in range(1500)],
    )
    for tag, order in [("forward", ids), ("reverse", ids[::-1])]:
        source = tmp_path / (tag + ".tsv")
        counts[order].to_csv(source, sep="\t", index_label="gene_id")
        dest = tmp_path / tag
        dest.mkdir()
        fit(source, dest, cohort, samples, 0.05)
    a, b = [pd.read_table(tmp_path / name / "de.tsv") for name in ("forward", "reverse")]
    pd.testing.assert_frame_equal(a, b, check_exact=False, atol=1e-6, rtol=1e-5)


def test_output_format(tmp_path):
    directory = tmp_path / "salmon"
    directory.mkdir()
    m = directory / launch.COUNT
    assert not workflow.usable_results(tmp_path, False)
    for line in ["", "ID\t-1", "ID\tNaN", "ID\tbad", "ID\t2\nID\t3", "ID"]:
        m.write_text("gene_id\tA\n" + line)
        assert not workflow.usable_results(tmp_path, False)
    m.write_text("gene_id\tA\nID\t4")
    assert workflow.usable_results(tmp_path, False)
    assert not workflow.usable_results(tmp_path, True)


def test_partial_no_significance(tmp_path, monkeypatch):
    from rnaseq_assistant import enrichment
    from rnaseq_assistant.workflow import location, upload

    db = Store(tmp_path, "local")
    e = Engine(db)
    text = "gene_id\tstat\tlog2FoldChange\tpadj\n" + "".join(
        f"AT{i}\t{i - 20}\t0.2\t0.9\n" for i in range(40)
    )
    upload(db, "input.tsv", text.encode())
    q = Request(
        task="post_de",
        table="input.tsv",
        complete=True,
        alpha=1e-8,
        contrast="B / A",
        permutations=40,
    )
    monkeypatch.setattr(
        enrichment,
        "go_sets",
        lambda home: {f"GO:{j}": {f"AT{i}" for i in range(j, 40, 2)} for j in range(4)},
    )
    r = e.resume(e.prepare(q.plan())["id"])
    assert r["outputs"][0]["eligible"] == ["GSEA"]
    e.decide(r["id"], "approve", r["scope"], r["step"], r["version"])
    out = e.resume(r["id"])
    assert out["state"] == "PARTIAL"
    assert out["outputs"][2]["sources"][0]["significant"] == 0
    assert "No significant terms" in (location(db, out) / "report.en.md").read_text()


def test_no_advice_authority(tmp_path, monkeypatch):
    from rnaseq_assistant.workflow import upload

    db = Store(tmp_path, "local")
    e = Engine(db)
    upload(db, "log.txt", b"out of memory")
    bad = {"answer": "change method", "model": {"digest": "fixture"}, "retrieval": {"hits": []}}
    monkeypatch.setattr(workflow.Knowledge, "answer", lambda *a: bad)
    q = Request(task="incident", log="log.txt", advice="llm")
    r = e.resume(e.prepare(q.plan())["id"])
    info = r["outputs"][0]
    assert info["advice"]["answer"] == "change method" and not info["retry_permitted"]
    assert info["diagnostic_only"] and info["category"] == "memory"
