"""Read FastQC archives or MultiQC FastQC module tables without opening FASTQ."""

import csv
import io
import re
import zipfile
from pathlib import Path

from .policy import Data

MODULES = {
    "per_base_sequence_quality": "Inspect the quality profile before changing trimming.",
    "per_base_sequence_content": "Review library preparation bias and compare replicates.",
    "sequence_length_distribution": "Check read lengths against the reported processing stage.",
    "sequence_duplication_levels": "Compare library complexity and expression across replicates.",
    "adapter_content": "Inspect the adapter profile and the nf-core trimming report.",
    "overrepresented_sequences": "Review sequence origin before drawing conclusions.",
    "per_sequence_gc_content": "Compare GC profiles between replicates and controls.",
}


def normalize(name: str) -> str:
    return re.sub(
        r"(?:_(?:raw|trimmed|fastqc))+$", "", re.sub(r"\.(?:fastq|fq)(?:\.gz)?$", "", name)
    )


def read_qc(path: Path) -> list[Data]:
    """Accept FastQC zip/data text and MultiQC exported module TSV files."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            members = [i for i in archive.infolist() if i.filename.endswith("fastqc_data.txt")]
            if len(members) != 1 or members[0].file_size > 16_000_000:
                raise ValueError("Invalid QC archive")
            raw = archive.read(members[0]).decode()
    else:
        raw = path.read_text()
    if ">>Basic Statistics" in raw:
        values = dict(line.split("\t", 1) for line in raw.splitlines() if "\t" in line)
        statuses = {
            re.sub(r"\W+", "_", name.lower()): flag
            for name, flag in re.findall(r"^>>([^\t\n]+)\t(pass|fail|warn)", raw, re.M)
        }
        rows = [{**values, **statuses, "Sample": values["Filename"]}]
    else:
        rows = list(csv.DictReader(io.StringIO(raw), delimiter="\t"))
    output = []
    for row in rows:
        flags = {
            k: v.lower() for k, v in row.items() if v and v.lower() in ("pass", "warn", "fail")
        }
        if not flags or not row.get("Sample"):
            raise ValueError("Expected FastQC or a MultiQC FastQC table")
        output.append(
            {
                "sample": normalize(row["Sample"]),
                "reads": int(float(row["Total Sequences"])),
                "gc": float(row["%GC"]) if row.get("%GC") else None,
                "flags": flags,
            }
        )
    if not output:
        raise ValueError("Empty QC report")
    return output


def review(before: list[Path], after: list[Path]) -> Data:
    """Report only comparable changes, outstanding flags and sample-level advice."""

    def group(paths: list[Path]) -> dict[str, Data]:
        rows = [row for path in paths for row in read_qc(path)]
        by_id = {row["sample"]: row for row in rows}
        if len(rows) != len(by_id):
            raise ValueError("Duplicate QC sample")
        return by_id

    first, second = group(before), group(after)
    items = []
    for name in sorted(first.keys() | second.keys()):
        old, new = first.get(name), second.get(name)
        flags = (new or old or {})["flags"]
        shared = set(old["flags"]) & set(flags) if old and new else set()
        fixed = sorted(
            k for k in shared if old and old["flags"][k] != "pass" and flags[k] == "pass"
        )
        issues = {k: v for k, v in flags.items() if v != "pass"}
        items.append(
            {
                "sample": name,
                "before": old,
                "after": new,
                "compared": bool(shared),
                "reads_delta": new["reads"] - old["reads"] if old and new else None,
                "resolved": fixed,
                "outstanding": issues,
                "advice": [
                    {
                        "metric": k,
                        "status": v,
                        "review": MODULES.get(k, "Review this FastQC module."),
                    }
                    for k, v in issues.items()
                ],
            }
        )
    return {
        "samples": items,
        "comparison": bool(first.keys() & second.keys()),
        "unmatched": sorted(first.keys() ^ second.keys()) if after else [],
        "note": "Advisory only. Changes reflect nf-core processing."
        if after
        else "Single collection. No comparison available.",
    }
