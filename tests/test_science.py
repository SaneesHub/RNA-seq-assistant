"""Small offline data sets for the public scientific interface."""

import gzip
import json
import subprocess
import zipfile

import pytest

from rnaseq_assistant import enrichment, launch, workflow
from rnaseq_assistant.doctor import digest
from rnaseq_assistant.engine import Engine, pilot
from rnaseq_assistant.healing import diagnose, recover
from rnaseq_assistant.qc import review
from rnaseq_assistant.statistics import compare, design, load_table
from rnaseq_assistant.store import Store, space
from rnaseq_assistant.study import Request
from rnaseq_assistant.workflow import location, upload

QC = b"Sample\tTotal Sequences\t%GC\tadapter_content\nA_trimmed\t95\t43\tpass\n"
FULL = "gene_id\tstat\tlog2FoldChange\tpadj\n" + "".join(
    f"AT{i}\t{i - 20}\t2\t{0.01 if i < 4 else 0.9}\n" for i in range(40)
)
SETS = {f"GO:{j}": {f"AT{i}" for i in range(j, j + 16)} for j in range(0, 24, 4)}


@pytest.fixture
def e(tmp_path, monkeypatch):
    monkeypatch.setattr(enrichment, "go_sets", lambda home: SETS)
    instance = Engine(Store(tmp_path, "project"))
    yield instance
    instance.db.close()


def step(e, q):
    return e.resume(e.prepare(q.plan())["id"])


def grant(e, r):
    assert r["state"] == "WAITING"
    e.decide(r["id"], "approve", r["scope"], r["step"], r["version"])
    return e.resume(r["id"])


def test_upload_qc(e, tmp_path):
    raw = tmp_path / "a.zip"
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr(
            "a/fastqc_data.txt",
            ">>Basic Statistics\tpass\nFilename\tA.fastq.gz\n"
            "Total Sequences\t100\n%GC\t40\n>>Adapter Content\tfail\n",
        )
    upload(e.store, "a.zip", raw.read_bytes())
    upload(e.store, "after.tsv", QC)
    for name in ("after.tsv", "../a", ""):
        with pytest.raises(ValueError):
            upload(e.store, name, b"changed")
    assert review([raw], [])["comparison"] is False
    with pytest.raises(ValueError, match="Duplicate"):
        review([raw, raw], [])
    r = step(e, Request(task="qc", before=["a.zip"], after=["after.tsv"]))
    assert r["state"] == "SUCCEEDED"
    sample = r["outputs"][0]["samples"][0]
    assert sample["reads_delta"] == -5 and sample["resolved"] == ["adapter_content"]
    assert digest(raw) == digest(e.store.root / "inbox/a.zip")


def test_pairing():
    p = pilot()
    c = p["cohort"]
    ids = c["sample_ids"]
    assert len(design(c, p["samples"], ids)) == 6
    c["design"] = "paired"
    for i, sample in enumerate(p["samples"]):
        sample["subject_id"] = str(i % 3)
    assert sorted(design(c, p["samples"], ids[::-1])) == sorted(design(c, p["samples"], ids))
    assert compare(ids, ids[:-1] + [ids[0]])["duplicated"] == [ids[0]]
    with pytest.raises(ValueError):
        design(c, p["samples"], ids + [ids[0]])
    p["samples"][0]["subject_id"] = "unpaired"
    with pytest.raises(ValueError, match="Incomplete"):
        design(c, p["samples"], ids)


@pytest.mark.parametrize("method", ["ORA", "GSEA"])
def test_choice_reports(e, method):
    upload(e.store, "de.tsv", FULL.encode())
    upload(
        e.store,
        "x.tsv",
        ("gene_id\tA\tB\n" + "".join(f"AT{i}\t1\t2\n" for i in range(40))).encode(),
    )
    q = Request(
        task="post_de",
        table="de.tsv",
        contrast="B / A",
        matrix="x.tsv",
        complete=True,
        question="<script>alert(1)</script>",
        method=method,
        permutations=20,
    )
    r = step(e, q)
    d = location(e.store, r)
    assert r["outputs"][0]["eligible"] == ["ORA", "GSEA"] and not (d / "GO.tsv").exists()
    r = grant(e, r)
    assert r["state"] == "SUCCEEDED", e.store.replay(r["id"])[-2]
    assert (d / "de.tsv").read_text() == FULL and (d / "GO.tsv").stat().st_size > 1
    assert r["outputs"][-1]["figures"] == ["volcano", "heatmap"]
    for lang in ("ru", "en"):
        assert "<script>" not in (d / f"report.{lang}.html").read_text()
        assert "pubmed.ncbi.nlm.nih.gov" in (d / f"report.{lang}.md").read_text()
    assert e.resume(r["id"])["version"] == r["version"]


def test_partial_edge(e):
    upload(e.store, "edge.tsv", b"gene_id\tlogFC\tFDR\tF\nX\t2\t0.5\t5\n")
    r = step(e, Request(task="post_de", table="edge.tsv", source="edgeR", contrast="B / A"))
    assert r["state"] == "PARTIAL"
    assert r["outputs"][0]["eligible"] == [] and r["outputs"][-1]["figures"] == ["volcano"]
    assert r["outputs"][0]["selected"] == 0 and r["outputs"][0]["ranked"] == 0


@pytest.mark.parametrize("row", ["X\t1.5", "X\t0.1\nX\t0.2", "\t0.1"])
def test_invalid_table(row, tmp_path):
    f = tmp_path / "de.tsv"
    f.write_text("gene_id\tpadj\n" + row)
    with pytest.raises(ValueError):
        load_table(f, "DESeq2")


def test_reactome(tmp_path):
    g = tmp_path / "a.gmt"
    m = tmp_path / "a.json"
    g.write_text("test\tlink\tAT1\tAT2\n")
    m.write_text(
        json.dumps(
            dict.fromkeys(["version", "license", "retrieved", "terms", "credit"], "fixture")
            | {"namespace": "AGI", "taxon": "3702", "sha256": digest(g)}
        )
    )
    assert enrichment.reactome(g, m)[0]["test"] == {"AT1", "AT2"}
    g.write_text("altered")
    with pytest.raises(ValueError):
        enrichment.reactome(g, m)


def test_go(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        enrichment.prepare_go(tmp_path)
    monkeypatch.setattr(enrichment, "prepare_go", lambda home: tmp_path)
    (tmp_path / "go-basic.obo").write_text(
        "[Term]\nid: GO:01\nname: test\nnamespace: biological_process\n"
    )
    with gzip.open(tmp_path / "tair.gaf.gz", "wt") as stream:
        for name, flag in [("AT1", ""), ("AT2", "NOT")]:
            stream.write(
                f"AGI_LocusCode\t{name}\tx\t{flag}\tGO:01\tx\tIEA\tx\tP\tx\tx\tx\ttaxon:3702\tx\tx\n"
            )
    assert enrichment.go_sets(tmp_path) == {"GO:01 test": {"AT1"}}


@pytest.mark.parametrize(
    ("tool", "log", "cause"),
    [
        ("STAR", "out of memory", "memory"),
        ("Salmon", "invalid argument", "parameter"),
        ("featureCounts", "file not found", "file"),
        ("STAR", "version mismatch", "version"),
        ("Salmon", "unknown fault", "unknown"),
        ("Salmon", "out of memory switch HISAT2", "unknown"),
    ],
)
def test_incident(e, tool, log, cause):
    upload(e.store, "failure.txt", log.encode())
    r = step(e, Request(task="incident", log="failure.txt", tool=tool))
    result = r["outputs"][0]
    assert result["category"] == cause and not result["retry_permitted"]
    assert not diagnose(tool, log, 2, 1)["remaining"]


@pytest.mark.parametrize("stop", [True, False])
def test_retry_limit(tmp_path, stop):
    calls = []

    def start(serial):
        calls.append(serial)
        if stop or len(calls) == 1:
            with (tmp_path / "nextflow.log").open("a") as out:
                out.write("Salmon out of memory\n" + ("retrying process\n" if not serial else ""))
            raise subprocess.CalledProcessError(1, "nextflow")
        return tmp_path

    if stop:
        with pytest.raises(subprocess.CalledProcessError):
            recover(tmp_path, start, lambda p: True)
        assert calls == [False, True, True]
    else:
        assert recover(tmp_path, start, lambda p: p.is_dir()) == tmp_path
        assert calls == [False, True]
    with pytest.raises(ValueError, match="reconciliation"):
        recover(tmp_path, start, lambda p: True)


def test_missing_outputs(tmp_path):
    with pytest.raises(ValueError):
        recover(tmp_path, lambda _: tmp_path, lambda _: False)


@pytest.mark.parametrize("choice", ["stop", "revise", "repeat", "ok"])
def test_cohort_guard(e, monkeypatch, tmp_path, choice):
    p = tmp_path / "results-six"
    (p / "salmon").mkdir(parents=True)
    matrix = p / "salmon" / launch.COUNT
    ids = pilot()["cohort"]["sample_ids"]
    if choice != "ok":
        ids.pop()
    matrix.write_text("gene_id\t" + "\t".join(ids) + "\n")
    monkeypatch.setattr(launch, "PILOT_HASH", digest(matrix))
    monkeypatch.setattr(workflow, "PILOT", tmp_path)
    monkeypatch.setattr(workflow, "preflight", lambda *a: {})
    monkeypatch.setattr(launch, "inputs", lambda *a: {})
    r = step(e, Request(task="launch"))
    assert r["step"] == "s1"
    r = grant(e, r)
    if choice == "ok":
        assert r["state"] == "SUCCEEDED"
        return
    assert r["block"]["differences"]["missing"] and r["state"] == "WAITING"
    assert space(e.store)["files"] == []
    with pytest.raises(ValueError, match="discrepancy"):
        e.decide(r["id"], "approve", r["scope"], "s3", r["version"])
    new = e.resolve(r["id"], choice, r["version"])
    if choice == "stop":
        assert new["state"] == "CANCELLED"
    else:
        assert new["scope"] != r["scope"] and new["step"] == "s1"
        assert new["state"] == "WAITING"


def test_discovery(monkeypatch):
    def fake(method, **kw):
        if method == "esearch":
            return {"esearchresult": {"idlist": ["1"]}}
        return {
            "result": {
                "1": {
                    "accession": "GSE66666",
                    "title": "ATHB1",
                    "n_samples": 6,
                    "taxon": "Arabidopsis thaliana",
                }
            }
        }

    monkeypatch.setattr(launch, "public", fake)
    monkeypatch.setattr(launch.time, "sleep", lambda s: None)
    data = launch.discover("Find ATHB1", True)
    assert len(data["candidates"]) == 1 and not data["candidates"][0]["supported"]
    assert "Fewer" in data["limitation"]
