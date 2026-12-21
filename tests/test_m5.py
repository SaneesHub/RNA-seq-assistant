"""M5 acceptance regressions. Use only disposable local projects."""

import json
import re
import zipfile
from pathlib import Path

import pytest

from rnaseq_assistant import workflow
from rnaseq_assistant.engine import Engine, pilot
from rnaseq_assistant.policy import ACTIONS, Plan, authorize
from rnaseq_assistant.qc import read_qc
from rnaseq_assistant.statistics import design, load_table
from rnaseq_assistant.store import Store, inspect
from rnaseq_assistant.study import Request
from rnaseq_assistant.workflow import upload

CONTRACTS = Path("docs/architecture/contracts")
GUARDS = {g["id"]: g["value"] for g in json.loads((CONTRACTS / "guards.json").read_text())}


@pytest.fixture
def engine(tmp_path):
    store = Store(tmp_path, "m5")
    yield Engine(store)
    store.db.close()


def run(engine, plan):
    return engine.resume(engine.prepare(plan)["id"])


def decide(engine, r, choice="approve"):
    return engine.decide(r["id"], choice, r["scope"], r["step"], r["version"])


def single(action, args):
    return Plan.model_validate({"steps": [{"action": action, "args": args}]})


@pytest.mark.parametrize("damage", ["foreign", "scope", "step", "revision", "no_event"])
def test_unverified_decision_never_dispatches(engine, damage):
    plan = single("dataset.select", {})
    r = run(engine, plan)
    if damage == "no_event":
        # A stray decision row in the ledger has no corresponding user event.
        ready = engine.prepare(plan)
        key = ready["scope"]
        engine.db.execute(
            "INSERT INTO decisions VALUES(?, 's0', ?)", (key, '{"decision":"approve"}')
        )
        r = ready
    else:
        decide(engine, r)
        key = r["scope"]
        record = json.loads(engine.db.execute("SELECT body FROM decisions").fetchone()[0])
        field, value = {
            "foreign": ("project_id", GUARDS["G9"]),
            "scope": ("scope_sha256", "0" * 64),
            "step": ("step_id", "s1"),
            "revision": ("revision", GUARDS["G10"]),
        }[damage]
        record[field] = value
        engine.db.execute("UPDATE decisions SET body=?", (json.dumps(record),))
    engine.tools["dataset.select"] = lambda _: pytest.fail("unverified grant dispatched")
    stopped = engine.resume(r["id"])
    assert stopped["state"] == "PAUSED"
    assert engine.db.execute("SELECT COUNT(*) FROM claims WHERE scope=?", (key,)).fetchone()[0] == 0
    assert any(x["event"]["outcome"] == "deny" for x in engine.store.replay(r["id"]))


def paired():
    records = [json.loads(row) for row in (CONTRACTS / "paired.jsonl").read_text().splitlines()]
    return {
        "cohort": records[-1],
        "samples": [s for s in records if s["kind"] == "sample"],
        "pairs": [s for s in records if s["kind"] == "pair"],
    }


@pytest.mark.parametrize(
    "case",
    [
        "G3",
        "G4",
        "G5",
        "G6",
        "G7",
        "unsupported",
        "missing_pair",
        "compact",
        "foreign",
        "omitted",
        "malformed",
    ],
)
def test_imported_design(engine, monkeypatch, case):
    spec = paired()
    ids = GUARDS["G3"].copy()
    if case == "G4":
        spec["pairs"][0]["sample_ids"] = GUARDS[case]
    if case == "G5":
        ids.remove(GUARDS[case][0])
        spec["cohort"]["sample_ids"] = ids
        spec["samples"].pop(1)
    if case == "G6":
        spec["samples"][-1]["group"] = GUARDS[case]
    if case == "G7":
        spec["samples"][1]["runs"][0]["accession"] = GUARDS[case]
    if case == "unsupported":
        spec["cohort"]["design"] = "factorial"
    if case == "missing_pair":
        spec["pairs"].pop()
    if case == "compact":
        del spec["pairs"], spec["cohort"]["pair_ids"]
    if case == "foreign":
        spec["pairs"][1]["project_id"] = "other"
    if case == "omitted":
        spec["pairs"].pop()
        spec["cohort"]["pair_ids"].pop()
    if case == "malformed":
        spec["pairs"] = None
    calls = []

    def fit(matrix, folder, cohort, samples, alpha):
        calls.append(design(cohort, samples, workflow.columns(matrix)))
        (folder / "de.tsv").write_text("gene_id\tstat\nx\t1\n")
        return {}

    monkeypatch.setattr(workflow, "fit", fit)
    upload(engine.store, "design.json", json.dumps(spec).encode())
    upload(engine.store, "counts.tsv", ("gene_id\t" + "\t".join(ids) + "\n").encode())
    q = Request(task="fit", table="counts.tsv", design_file="design.json", contrast="B / A")
    wait = run(engine, q.plan())
    decide(engine, wait)
    out = engine.resume(wait["id"])
    if case in ("G3", "compact"):
        assert sorted(calls[0]) == [
            ("A1", "A", "s1"),
            ("A2", "A", "s2"),
            ("B1", "B", "s1"),
            ("B2", "B", "s2"),
        ]
        assert len(spec["samples"][0]["runs"]) == 2
        assert out["state"] == "PARTIAL"
    else:
        assert not calls and out["state"] == "FAILED"


@pytest.mark.parametrize("case", ["G1", "G2"])
def test_exit_zero_incomplete_study(engine, monkeypatch, tmp_path, case):
    matrix = tmp_path / "salmon" / workflow.launch.COUNT
    matrix.parent.mkdir()
    matrix.write_text(
        "gene_id\t" + "\t".join(GUARDS[case]) + "\ng" + "\t1" * len(GUARDS[case]) + "\n"
    )
    monkeypatch.setattr(workflow, "preflight", lambda *a: {})
    monkeypatch.setattr(workflow.launch, "inputs", lambda *a: {})
    monkeypatch.setattr(workflow.launch, "launch", lambda *a: tmp_path)
    reports = tmp_path / "multiqc/multiqc_report_data"
    reports.mkdir(parents=True)
    for stage in ("raw", "trimmed"):
        (reports / f"multiqc_fastqc_fastqc_{stage}.txt").write_text("fixture")
    wait = run(engine, Request(task="study", pipeline="nextflow").plan())
    decide(engine, wait)
    r = engine.resume(wait["id"])
    assert r["state"] == "WAITING"
    assert r["block"]["differences"] == {
        "missing": ["WT_3"] if case == "G1" else ["WT_3", "athb1-1_3"],
        "unexpected": [] if case == "G1" else ["other"],
        "duplicated": [] if case == "G1" else ["WT_1"],
    }
    assert engine.resume(r["id"]) == r
    with pytest.raises(ValueError, match="discrepancy"):
        decide(engine, r)
    assert [
        x["payload"]["action"]
        for x in engine.store.replay(r["id"])
        if x["event"]["type"] == "tool" and x["event"]["outcome"] == "start"
    ] == ["catalog.search", "dataset.select", "inputs.acquire", "pipeline.run"]


def test_independent_permutation():
    data = pilot()
    ids = data["cohort"]["sample_ids"]
    original = design(data["cohort"], data["samples"], ids)
    assert sorted(original) == sorted(design(data["cohort"], data["samples"], ids[::-1]))
    data["samples"][0]["subject_id"] = data["samples"][1]["subject_id"]
    with pytest.raises(ValueError, match="Repeated"):
        design(data["cohort"], data["samples"], ids)


@pytest.mark.parametrize("case", ["reject", "active", "linked", "foreign", "ok"])
def test_cleanup_after_preview(engine, case, tmp_path):
    source = run(engine, single("knowledge.lookup", {"query": "q", "variant": "baseline"}))
    key = source["outputs"][0]["artifact"]
    path = engine.store.files / key
    info = inspect(engine.store, key)
    plan = single("storage.delete", info)
    if case == "foreign":
        other = Engine(Store(tmp_path, "other"))
        with pytest.raises(ValueError, match="Unknown project artifact"):
            other.prepare(plan)
        other.db.close()
        assert path.is_file()
        return
    wait = run(engine, plan)
    assert wait["state"] == "WAITING" and path.is_file()
    decide(engine, wait, "reject" if case == "reject" else "approve")
    if case == "active":
        with engine.store.transaction():
            engine.store.save(engine.store.get(source["id"]), "RUNNING", "active fixture")
    if case == "linked":
        (tmp_path / "link").hardlink_to(path)
    out = engine.resume(wait["id"])
    expected = {"ok": "SUCCEEDED", "reject": "PAUSED"}.get(case, "FAILED")
    assert out["state"] == expected
    assert path.exists() == (case != "ok")
    if case == "ok":
        assert out["outputs"][0]["logical_bytes"] == info["size"]
        assert engine.store.replay(source["id"])
    else:
        assert not out["outputs"]


@pytest.mark.parametrize("profile", ["local", "research"])
def test_registry_matrix(profile):
    rows = re.findall(
        r"^\| ([a-z.]+) \| [^|]+ \| (\w+) \| (\w+) \|",
        Path("docs/architecture/policy.md").read_text(),
        re.M,
    )
    assert len(rows) == len(ACTIONS) and {r[0] for r in rows} == ACTIONS
    parent = {
        "inputs.acquire": "dataset.select",
        "pipeline.run": "dataset.select",
        "de.compute": "dataset.select",
        "enrichment.run": "method.choose",
        "recovery.retry": "pipeline.run",
    }
    for action, cli, ui in rows:
        assert cli == ui
        required = parent.get(action, action)
        denied = profile == "local" and action == "cloud.transfer"
        expected = "deny" if denied else {"Auto": "allow", "Grant": "wait", "Bound": "deny"}[cli]
        for grants in [set(), ACTIONS - {required}]:
            assert authorize(action, "supervised", profile, grants) == expected, action
            assert authorize(action, "dry-run", profile, grants) == "skip", action
        assert authorize(action, "supervised", profile, {required}) == (
            "deny" if denied else "allow"
        )
        assert authorize(action, "dry-run", profile, {required}) == "skip"


@pytest.mark.parametrize(
    "settings",
    [
        {"task": "study", "source": "edgeR"},
        {"task": "study", "approved_ids": ["s"]},
        {"task": "incident"},
        {"task": "post_de"},
        {"task": "qc"},
        {"task": "study", "metadata": "m"},
        {"task": "study", "contrast": "B / A"},
        {"task": "fit"},
        {"task": "post_de", "table": "de.tsv"},
    ],
)
def test_bad_request(settings):
    with pytest.raises(ValueError):
        Request.model_validate(settings)


@pytest.mark.parametrize("change", ["order", "arguments", "dataset"])
def test_study_plan_consistency(change):
    plan = Request(task="study").plan().model_dump()
    steps = plan["steps"]
    if change == "order":
        steps.reverse()
    if change == "arguments":
        steps[0]["args"]["query"] = "different"
    if change == "dataset":
        steps[1]["args"]["dataset"] = "local"
    with pytest.raises(ValueError, match="Unexpected study|Inconsistent study|Wrong selection"):
        Plan.model_validate(plan)


def test_reuse_of_superseded_decision(engine):
    plan = single("dataset.select", {})
    r = run(engine, plan)
    with pytest.raises(ValueError, match="Invalid user decision"):
        engine.decide(r["id"], "approve", r["scope"], r["step"], r["version"], "model")
    decide(engine, r, "reject")
    paused = engine.resume(r["id"])
    revised = engine.prepare(plan, r["id"], paused["version"])
    # Even an intact event from an earlier revision cannot authorize the new plan.
    engine.db.execute("UPDATE decisions SET scope=?", (revised["scope"],))
    out = engine.resume(r["id"])
    assert out["state"] == "PAUSED" and out["reason"] == "unverified approval"
    assert not engine.db.execute("SELECT * FROM claims").fetchall()


def test_input_boundaries(tmp_path, engine):
    path = tmp_path / "table.tsv"
    path.write_text("gene_id\tpadj\tpadj\nx\t0.3\t0.4\n")
    with pytest.raises(ValueError, match="Duplicate"):
        load_table(path, "DESeq2")
    with pytest.raises(ValueError, match="Expected"):
        read_qc(path)
    with pytest.raises(ValueError, match="1 to"):
        upload(engine.store, "empty.tsv", b"")
    path.write_text("")
    with pytest.raises(ValueError, match="Empty"):
        read_qc(path)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("not-a-report", b"")
    with pytest.raises(ValueError, match="Invalid QC"):
        read_qc(path)


def test_stale_and_linked_uploads(engine, tmp_path):
    upload(engine.store, "local.tsv", b"v1")
    path = engine.store.root / "inbox/local.tsv"
    r = engine.prepare(Request(task="incident", log="local.tsv").plan())
    domain = workflow.Domain(engine.store, r)
    path.write_text("changed")
    with pytest.raises(ValueError, match="Input changed"):
        domain.file("local.tsv")
    assert engine.resume(r["id"])["state"] == "PAUSED"
    link = path.parent / "linked"
    link.symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError, match="Invalid project input"):
        upload(engine.store, link.name, b"x")
    assert not (tmp_path / "outside").exists()


def test_local_preflight(engine, monkeypatch, tmp_path):
    monkeypatch.setattr(workflow, "PILOT", tmp_path)
    storage = dict(remaining_estimate=18 * 10**9, free_bytes=20 * 10**9)
    monkeypatch.setattr(workflow, "space", lambda _: storage)
    q = Request(task="study")
    with pytest.raises(ValueError, match="Pilot input unavailable"):
        workflow.preflight(engine.store, q)
    (tmp_path / "fastq").mkdir()
    (tmp_path / "reference").mkdir()
    for row in workflow.launch.samples():
        (tmp_path / "fastq" / (row["sra_run"] + ".fastq.gz")).touch()
    for name in ("fixture1.gz", "fixture2.gz"):
        (tmp_path / "reference" / name).touch()
    assert workflow.preflight(engine.store, q)["reserved_estimate"] == 10**9
    acquire = Request(task="study", pipeline="acquire")
    probes = []
    monkeypatch.setattr(workflow.launch, "verify_remote", lambda: probes.append("probe"))
    monkeypatch.setattr(workflow.shutil, "which", lambda _: None)
    with pytest.raises(ValueError, match="Missing SRA Toolkit"):
        workflow.preflight(engine.store, acquire)
    monkeypatch.setattr(workflow.shutil, "which", lambda name: name)
    storage["remaining_estimate"] -= 1
    with pytest.raises(ValueError, match="headroom"):
        workflow.preflight(engine.store, acquire)
    assert not probes
    storage["remaining_estimate"] += 1
    assert workflow.preflight(engine.store, acquire)["mode"] == "acquire"
    assert probes == ["probe"]


@pytest.mark.parametrize("profile", ["local", "research"])
def test_same_plan_dispatch_counts(engine, profile):
    calls = []

    def observe(args):
        calls.append(args)
        return {"selection": "fixture"}

    engine.tools["dataset.select"] = observe
    plan = single("dataset.select", {}).model_dump()
    plan["profile"] = profile
    preview = run(engine, Plan.model_validate(plan | {"mode": "dry-run"}))
    assert preview["state"] == "PREVIEWED"
    assert not any(x["event"]["type"] == "tool" for x in engine.store.replay(preview["id"]))
    wait = run(engine, Plan.model_validate(plan))
    assert wait["state"] == "WAITING" and not calls
    assert preview["contract"]["steps"] == wait["contract"]["steps"]
    for _ in range(GUARDS["G11"]):
        decide(engine, wait)
    assert not calls
    done = engine.resume(wait["id"])
    assert done["state"] == "SUCCEEDED" and engine.resume(wait["id"]) == done
    assert calls == [{"dataset": "GSE66666"}]
    events = engine.store.replay(wait["id"])
    assert sum(x["event"]["type"] == "approval" for x in events) == 1
    assert [x["event"]["outcome"] for x in events if x["event"]["type"] == "tool"] == [
        "start",
        "ok",
    ]


def test_gate_failures_and_weighting(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import check_coverage as gates

    def counts(n, missing):
        return {
            "summary": {
                "covered_lines": n,
                "num_statements": n,
                "covered_branches": 0,
                "num_branches": missing,
            }
        }

    files = {
        f"{gates.ROOT}/{module}.py": counts(100, 0)
        for _, modules in gates.SCOPES.values()
        for module in modules
    }
    for module, functions in gates.FUNCTIONS.values():
        files[f"{gates.ROOT}/{module}.py"].setdefault("functions", {}).update(
            {f: counts(1, 0) for f in functions}
        )
    files[f"{gates.ROOT}/study.py"] = counts(1, 50)
    report = {"files": files, "meta": {"branch_coverage": True}}
    monkeypatch.chdir(tmp_path)
    for name in files:
        Path(name).parent.mkdir(exist_ok=True, parents=True)
        Path(name).touch()
    result = gates.evaluate(report)
    assert result["project"]["passed"]
    assert not result["validation"]["passed"]
    assert result["validation"]["covered"] == 301 + len(gates.FUNCTIONS["validation"][1])
    Path(".runtime").mkdir()
    Path(".runtime/coverage.json").write_text(json.dumps(report))
    with pytest.raises(SystemExit, match="validation"):
        gates.main()
    assert json.loads(Path(".runtime/coverage-gates.json").read_text()) == result
    with pytest.raises(ValueError, match="Branch"):
        gates.evaluate(report | {"meta": {"branch_coverage": False}})
    Path("scripts").mkdir()
    Path("scripts/unmeasured.py").touch()
    with pytest.raises(ValueError, match="scope"):
        gates.evaluate(report)
