"""Offline enrichment from checksummed, locally attributed annotation sets."""

import csv
import gzip
import json
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

from .doctor import digest
from .policy import Data
from .statistics import load_table
from .study import Request


def prepare_go(home: Path, download: bool = False) -> Path:
    """Download only the two explicitly pinned public files on operator request."""
    lock = json.loads(Path("locks/go.json").read_text())
    folder = home / ("go-" + str(lock["version"]))
    for name, value in lock["sha256"].items():
        target = folder / Path(name).name
        if not target.exists() and download:
            folder.mkdir(parents=True, exist_ok=True)
            url = f"https://release.geneontology.org/{lock['version']}/{name}"
            with urllib.request.urlopen(url, timeout=120) as remote:
                data = remote.read(65_000_000)
            import hashlib

            if hashlib.sha256(data).hexdigest() != value:
                raise ValueError("GO download hash mismatch")
            with target.open("xb") as out:
                out.write(data)
        if not target.is_file() or digest(target) != value:
            raise ValueError("Missing or altered GO cache. Check locks/go.json")
    return folder


def go_sets(home: Path) -> dict[str, set[str]]:
    """Use direct positive biological-process annotations, excluding NOT and ND."""
    cache = prepare_go(home)
    names = {}
    for section in (cache / "go-basic.obo").read_text().split("[Term]\n")[1:]:
        if "namespace: biological_process\n" in section and "is_obsolete: true" not in section:
            entries = dict(line.split(": ", 1) for line in section.splitlines() if ": " in line)
            if entries.get("id", "").startswith("GO:"):
                names[entries["id"]] = entries["name"]
    sets: dict[str, set[str]] = defaultdict(set)
    with gzip.open(cache / "tair.gaf.gz", "rt") as stream:
        for cols in csv.reader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
            if (
                len(cols) >= 15
                and cols[0] == "AGI_LocusCode"
                and cols[8] == "P"
                and cols[12].split("|")[0] == "taxon:3702"
                and cols[6] != "ND"
                and "NOT" not in cols[3].split("|")
                and cols[4] in names
            ):
                sets[cols[4] + " " + names[cols[4]]].add(cols[1])
    return dict(sets)


def reactome(gmt: Path, metadata: Path) -> tuple[dict[str, set[str]], Data]:
    """Accept an operator-reviewed Reactome GMT in the same gene namespace."""
    info = json.loads(metadata.read_text())
    if not all(info.get(k) for k in ("version", "license", "retrieved", "terms", "credit")) or (
        info.get("namespace") != "AGI"
        or info.get("taxon") != "3702"
        or info.get("sha256") != digest(gmt)
    ):
        raise ValueError("Missing or incompatible Reactome provenance")
    groups = {}
    for line in gmt.read_text().splitlines():
        name, _, *genes = line.split("\t")
        if not genes or name in groups:
            raise ValueError("Invalid GMT")
        groups[name] = set(genes)
    return groups, info


def analyze(
    folder: Path,
    q: Request,
    sets: dict[str, set[str]],
    label: str,
    info: Data,
    reverse_ties: bool = False,
) -> Data:
    """Run a local ORA or signed preranked GSEA with explicit overlap reporting."""
    import gseapy as gp
    import pandas as pd

    df = load_table(folder / "de.tsv", q.source if q.task == "post_de" else "DESeq2")
    if q.method == "ORA":
        genes = set((folder / "background.txt").read_text().split())
    else:
        ranking = (
            df["rank"]
            .dropna()
            .sort_index(ascending=not reverse_ties)
            .sort_values(ascending=False, kind="stable")
        )
        genes = set(ranking.index)
    annotated = genes.intersection(set().union(*sets.values()))
    usable = {name: sorted(g & genes) for name, g in sets.items() if 15 <= len(g & genes) <= 500}
    summary: Data = {
        "database": label,
        "provenance": info,
        "genes": len(genes),
        "annotated": len(annotated),
        "tested_sets": len(usable),
        "significant": 0,
        "top": [],
    }
    if not usable:
        return {**summary, "unavailable": "no sets of size 15–500 after identifier mapping"}
    results: Any
    if q.method == "GSEA":
        scores = pd.DataFrame({"gene": ranking.index, "score": ranking.values})
        run = gp.prerank(
            rnk=scores,
            gene_sets=usable,
            outdir=None,
            no_plot=True,
            threads=1,
            min_size=15,
            max_size=500,
            permutation_num=q.permutations,
            seed=q.seed,
            ascending=None,
            verbose=False,
        )
        results = run.res2d
        field = "FDR q-val"
    else:
        selected = (folder / "selected.txt").read_text().split()
        if not set(selected).issubset(genes):
            raise ValueError("Selected genes outside background")
        run = gp.enrich(
            gene_list=selected,
            gene_sets=usable,
            background=sorted(genes),
            outdir=None,
            no_plot=True,
            verbose=False,
        )
        results = run.results
        field = "Adjusted P-value"
    if not isinstance(results, pd.DataFrame) or results.empty:
        return {**summary, "note": "No overlapping terms"}
    results[field] = pd.to_numeric(results[field], errors="raise")
    results = results.sort_values(field)
    results.to_csv(folder / (label + ".tsv"), sep="\t", index=False)
    summary["significant"] = int((results[field] < q.alpha).sum())
    summary["top"] = [
        {
            "term": str(row["Term"]),
            "q": float(row[field]),
            "nes": float(row["NES"]) if "NES" in row else None,
        }
        for _, row in results.dropna(subset=[field])
        .head(min(20, max(5, summary["significant"])))
        .iterrows()
    ]
    summary["implementation"] = "gseapy " + gp.__version__
    return summary


def enrich(home: Path, folder: Path, q: Request) -> Data:
    """Run the selected method on GO and optional locally supplied Reactome data."""
    databases = [
        analyze(folder, q, go_sets(home), "GO", json.loads(Path("locks/go.json").read_text()))
    ]
    if q.reactome and q.metadata:
        sets, info = reactome(folder / "reactome.gmt", folder / "reactome.json")
        databases.append(analyze(folder, q, sets, "Reactome", info))
    result = {
        "method": q.method,
        "seed": q.seed,
        "permutations": q.permutations if q.method == "GSEA" else 0,
        "sources": databases,
        "reactome_requested": bool(q.reactome),
    }
    (folder / "enrichment.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return result
