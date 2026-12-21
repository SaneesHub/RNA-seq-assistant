"""Cohort identity checks, locked R analysis and table capabilities."""

import csv
import json
import math
import os
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from .doctor import digest
from .policy import Data
from .study import Request


def header(path: Path) -> list[str]:
    with path.open(encoding="utf-8-sig") as file:
        return next(csv.reader(file, delimiter="\t"))


def compare(expected: list[str], observed: list[str]) -> Data:
    """Compare raw labels before any reader can silently rename duplicate columns."""
    counts = Counter(observed)
    return {
        "missing": sorted(set(expected) - set(observed)),
        "unexpected": sorted(set(observed) - set(expected)),
        "duplicated": sorted(k for k, n in counts.items() if n > 1),
    }


def design(cohort: Data, samples: list[Data], columns: list[str]) -> list[tuple[str, str, str]]:
    """Match biological units by subject and ID, irrespective of matrix order."""
    ids = cohort["sample_ids"]
    levels = cohort["levels"]
    by_id = {s["sample_id"]: s for s in samples}
    if (
        len(by_id) != len(samples)
        or len(set(ids)) != len(ids)
        or set(ids) != set(by_id)
        or any(compare(ids, columns).values())
        or len(levels) != 2
        or len(set(levels)) != 2
        or cohort["design"] not in ("independent", "paired")
        or set(cohort)
        - {
            "kind",
            "v",
            "project_id",
            "dataset_id",
            "cohort_id",
            "revision",
            "design",
            "levels",
            "sample_ids",
            "pair_ids",
        }
    ):
        raise ValueError("Invalid cohort, labels or design")
    rows = [(s, by_id[s]["group"], by_id[s]["subject_id"]) for s in columns]
    units = {u for _, _, u in rows}
    runs = [r["accession"] for s in samples for r in s.get("runs", [])]
    if (
        set(g for _, g, _ in rows) != set(levels)
        or not all(units)
        or len(set(runs)) != len(runs)
        or min(Counter(g for _, g, _ in rows).values()) < 2
    ):
        raise ValueError("Missing groups, replication or inconsistent run mapping")
    if cohort["design"] == "paired":
        for unit in units:
            if sorted(g for _, g, u in rows if u == unit) != sorted(levels):
                raise ValueError("Incomplete or duplicated pair")
    elif len(units) != len(rows):
        raise ValueError("Repeated independent subject")
    return sorted(rows, key=lambda a: levels.index(a[1]))


def check_pairs(spec: Data) -> None:
    """Cross-check explicit pair records with the validated subject assignments."""
    cohort = spec["cohort"]
    ids = cohort.get("pair_ids", [])
    pairs = spec.get("pairs", [])
    if not isinstance(ids, list) or not isinstance(pairs, list):
        raise ValueError("Invalid pair manifest")
    if not ids and not pairs:
        return  # The form uses subject IDs alone.
    by_subject: dict[str, set[str]] = {}
    for sample in spec["samples"]:
        by_subject.setdefault(sample["subject_id"], set()).add(sample["sample_id"])
    if cohort["design"] != "paired" or len(ids) != len(set(ids)) or len(ids) != len(pairs):
        raise ValueError("Invalid pair references")
    remaining = set(ids)
    for pair in pairs:
        members = pair["sample_ids"]
        if (
            pair["pair_id"] not in remaining
            or not isinstance(members, list)
            or len(members) != 2
            or set(members) != by_subject.pop(pair["subject_id"], None)
            or any(pair.get(k) != cohort.get(k) for k in ("project_id", "dataset_id"))
        ):
            raise ValueError("Inconsistent pair membership")
        remaining.remove(pair["pair_id"])
    if by_subject:
        raise ValueError("Missing subject in pair manifest")


def fit(counts: Path, folder: Path, cohort: Data, samples: list[Data], alpha: float) -> Data:
    """Fit the approved contrast in a network-isolated, digest-pinned R container."""
    cols = [s for s in header(counts) if s not in ("gene_id", "gene_name")]
    rows = design(cohort, samples, cols)
    shutil.copyfile(counts, folder / "counts.tsv")
    with (folder / "design.tsv").open("w") as out:
        writer = csv.writer(out, delimiter="\t", lineterminator="\n")
        writer.writerow(["sample", "condition", "subject"])
        writer.writerows(rows)
    shutil.copyfile("scripts/de.R", folder / "de.R")
    images = json.loads(Path("locks/pilot.json").read_text())["images"]
    image = next(row["ref"] for row in images if "/r-base_" in row["ref"])
    cmd = [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--pull",
        "never",
        "--read-only",
        "--tmpfs",
        "/tmp",
        "--cpus=2",
        "--memory=4g",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "-e",
        "TZ=UTC",
        "-e",
        "OPENBLAS_NUM_THREADS=1",
        "-v",
        f"{folder}:/study:rw",
        "-w",
        "/study",
        "--entrypoint",
        "Rscript",
        image,
        "de.R",
        str(alpha),
    ]
    with (folder / "fit.log").open("w") as log:
        subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=900)
    return {
        "design": cohort["design"],
        "levels": cohort["levels"],
        "rows": rows,
        "image": image,
        "matrix_sha256": digest(counts),
        "r_script": digest(folder / "de.R"),
    }


def load_table(path: Path, source: str) -> Any:
    """Normalize declared DESeq2/edgeR columns, keeping the full original file."""
    import pandas as pd

    fields = header(path)
    if not fields or len(fields) != len(set(fields)):
        raise ValueError("Duplicate or empty columns")
    data = pd.read_table(path, dtype=str, keep_default_na=False)
    mapping = {
        "DESeq2": {"log2FoldChange": "lfc", "padj": "q", "pvalue": "p", "stat": "rank"},
        "edgeR": {"logFC": "lfc", "FDR": "q", "PValue": "p", "signed_stat": "rank"},
    }[source]
    if (
        "gene_id" not in data
        or data.gene_id.duplicated().any()
        or (data.gene_id.str.strip() == "").any()
    ):
        raise ValueError("Unique gene_id required")
    result = data[["gene_id"]].set_index("gene_id")
    for start, end in mapping.items():
        if start in data:
            result[end] = pd.to_numeric(data[start], errors="coerce").to_numpy()
            result.loc[~result[end].map(math.isfinite), end] = float("nan")
            if end in ("q", "p") and not result[end].dropna().between(0, 1).all():
                raise ValueError("Probability outside [0,1]")
    return result


def selection(df: Any, q: Request) -> list[str]:
    if not {"lfc", "q"} <= set(df.columns):
        return []
    return list(df.index[(df.q < q.alpha) & (df.lfc.abs() >= q.effect)])


def capabilities(folder: Path, q: Request) -> Data:
    df = load_table(folder / "de.tsv", q.source if q.task == "post_de" else "DESeq2")
    full = q.task != "post_de" or q.complete
    selected = selection(df, q)
    bg = folder / "background.txt"
    if full and "q" in df and "lfc" in df:
        bg.write_text("\n".join(df.dropna(subset=["q", "lfc"]).index) + "\n")
    if q.task == "post_de" and not full and not len(df.columns) and bg.is_file():
        selected = list(df.index)
    background = set(bg.read_text().split()) if bg.exists() else set()
    eligible = []
    if selected and set(selected) <= background and len(background) > len(selected):
        eligible.append("ORA")
    ranks = df["rank"].dropna() if "rank" in df else []
    if full and len(ranks) >= 10 and min(ranks) < 0 < max(ranks):
        eligible.append("GSEA")
    (folder / "selected.txt").write_text("\n".join(selected))
    ranking_focus = any(
        w in q.question.lower()
        for w in ("coordinat", "согласован", "слаб", "weak", "rank", "рейтинг")
    )
    prefer_gsea = "GSEA" in eligible and (len(selected) < 30 or ranking_focus)
    return {
        "genes": len(df),
        "rank_field": ("signed_stat" if q.source == "edgeR" else "stat") if "rank" in df else None,
        "selected": len(selected),
        "eligible": eligible,
        "ranked": len(ranks),
        "background": len(background),
        "full": full,
        "sha256": digest(folder / "de.tsv"),
        "contrast": q.contrast,
        "recommendation": "GSEA" if prefer_gsea else (eligible[0] if eligible else None),
        "reason": "Use the complete signed ranking for weak coordinated shifts."
        if prefer_gsea
        else "Check selected genes against tested background or use an eligible ranking."
        if eligible
        else "Need a tested background and selection or an unfiltered signed ranking.",
    }
