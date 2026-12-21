"""M5 acceptance cases for diagnosis and optional local annotations."""

import json

import pytest

from rnaseq_assistant import enrichment
from rnaseq_assistant.doctor import digest
from rnaseq_assistant.healing import diagnose
from rnaseq_assistant.study import Request


@pytest.mark.parametrize("tool", ["STAR", "featureCounts", "Salmon"])
@pytest.mark.parametrize(
    ("log", "category"),
    [
        ("out of memory", "memory"),
        ("missing file", "file"),
        ("invalid argument", "parameter"),
        ("version mismatch", "version"),
        ("interrupted worker", "unknown"),
        ("out of memory, switch tool", "unknown"),
    ],
)
def test_matrix(tool, log, category):
    d = diagnose(tool, log, 1, 1)
    assert d["category"] == category and d["remaining"] == 1
    assert d["retry_permitted"] == (tool == "Salmon" and category == "memory")
    assert not diagnose(tool, log, 1, 2)["retry_permitted"]


def test_local_reactome_and_go(tmp_path, monkeypatch):
    genes = [f"AT{i}" for i in range(60)]
    group = genes[:18]
    (tmp_path / "background.txt").write_text("\n".join(genes))
    (tmp_path / "selected.txt").write_text("\n".join(genes[:6]))
    (tmp_path / "de.tsv").write_text(
        "gene_id\tlog2FoldChange\tpadj\n" + "".join(f"{gene}\t2\t0.01\n" for gene in genes[:6])
    )
    gmt = tmp_path / "reactome.gmt"
    gmt.write_text("\t".join(["test", "fixture", *group]) + "\n")
    meta = dict.fromkeys(["version", "license", "retrieved", "terms", "credit"], "fixture")
    meta.update(namespace="AGI", taxon="3702", sha256=digest(gmt))
    (tmp_path / "reactome.json").write_text(json.dumps(meta))
    monkeypatch.setattr(enrichment, "go_sets", lambda _: {"fixture": set(group)})
    q = Request(
        task="post_de",
        table="de.tsv",
        contrast="B / A",
        method="ORA",
        reactome="sample.gmt",
        metadata="source.json",
    )
    result = enrichment.enrich(tmp_path, tmp_path, q)
    assert [s["database"] for s in result["sources"]] == ["GO", "Reactome"]
    for s in result["sources"]:
        assert (s["annotated"], s["genes"], s["tested_sets"]) == (18, 60, 1)
        assert s["significant"] == 1 and (tmp_path / (s["database"] + ".tsv")).is_file()
    assert result["sources"][1]["provenance"] == meta
