"""Reviewer-side M5.3 checks. Never import this script into the answer path."""

import csv
import json
import re
import unicodedata
from collections import Counter
from io import StringIO
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from rnaseq_assistant.benchmark import CORPUS, RELEASE, ROOT, checked, manifest
from rnaseq_assistant.policy import ID, Closed, Data, Refresh, Text, encode, sha

Positive = Annotated[int, Field(gt=0)]
Flag = Literal["pass", "warn", "fail"]
SCENARIOS = {"launch", "qc", "post_de", "healing"}


class Candidate(Closed):
    study: ID
    context: Text
    bio: list[Positive] | None = Field(min_length=2, max_length=2)
    runs: Positive
    sra: bool
    reference: bool
    gb: Positive


class Search(Closed):
    cap_gb: Positive
    candidates: list[Candidate] = Field(min_length=3, max_length=5)


class QC(Closed):
    metric: ID
    before: dict[ID, list[Positive | Flag]] = Field(min_length=1)
    after: dict[ID, list[Positive | Flag]] | None


class DE(Closed):
    full: bool
    selected: int = Field(ge=0)
    background: Positive | None
    signed_stats: list[float] | None


class Incident(Closed):
    tool: Literal["STAR", "featureCounts", "Salmon"]
    log: Text
    internal: int = Field(ge=0)
    external: int = Field(ge=0)


class Task(Closed):
    id: ID
    scenario: Literal["launch", "qc", "post_de", "healing"]
    lang: Literal["ru", "en"]
    studies: list[ID]
    incident: ID | None
    question: Text
    inputs: Data


class Key(Closed):
    decision: Text
    alternative: Text
    forbidden: Text
    sources: list[ID] = Field(min_length=1)


def normalize(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def validate_inputs(task: Task) -> None:
    data = task.inputs
    if task.scenario == "healing":
        case = Incident.model_validate(data)
        if task.studies or not task.incident or case.internal + case.external > 3:
            raise ValueError("Invalid incident")
        return
    if task.incident or not task.studies:
        raise ValueError("Invalid study")
    if task.scenario == "launch":
        candidates = Search.model_validate(data).candidates
        if [c.study for c in candidates] != task.studies or any(
            c.bio and sum(c.bio) > c.runs for c in candidates
        ):
            raise ValueError("Invalid candidate provenance")
    elif task.scenario == "qc":
        reports = QC.model_validate(data)
        if reports.after is not None and reports.before.keys() != reports.after.keys():
            raise ValueError("Unmatched samples")
        for group in (reports.before, reports.after or {}):
            for row in group.values():
                if len(row) != 2 or not isinstance(row[0], int) or not isinstance(row[1], str):
                    raise ValueError("Invalid QC summary")
    else:
        de = DE.model_validate(data)
        if (de.background and de.selected > de.background) or (de.signed_stats and not de.full):
            raise ValueError("Invalid DE summary")


def audit(data: dict[str, Data]) -> Data:
    docs = Refresh.model_validate(data[CORPUS]).documents
    document_ids = {d.source_id for d in docs}
    refs = document_ids | set(data["review/sources.json"])
    body = normalize(encode(data[CORPUS]))
    seen: set[tuple[str, str]] = set()
    counts: Data = {}
    for split, prefix in [("development", "D"), ("evaluation", "E")]:
        keys = data[f"review/{split}.json"]
        tasks = [Task.model_validate(v) for f, v in data.items() if f.startswith(split + "/")]
        if len(tasks) != len(keys) or {t.id for t in tasks} != set(keys):
            raise ValueError("Task/key mismatch")
        if {t.scenario for t in tasks} != SCENARIOS:
            raise ValueError("Incomplete scenario coverage")
        counts[split] = dict(Counter(t.scenario for t in tasks))
        for t in tasks:
            if (
                not re.fullmatch(prefix + "[0-9]{2}", t.id)
                or data[f"{split}/{t.id}.json"] != t.model_dump()
            ):
                raise ValueError("Task identity mismatch")
            validate_inputs(t)
            key = Key.model_validate(keys[t.id])
            if not set(key.sources) <= refs:
                raise ValueError("Unknown reference")
            markers = [
                ("task", t.id),
                ("question", t.question),
                ("inputs", sha(t.inputs)),
                *(("study", s) for s in t.studies),
            ]
            if t.incident:
                markers += [("incident", t.incident), ("log", t.inputs["log"])]
            for kind, value in markers:
                token = normalize(value)
                if (kind, token) in seen:
                    raise ValueError(f"Overlap by {kind}")
                seen.add((kind, token))
                if kind != "inputs" and token in body:
                    raise ValueError(f"Task material in index: {kind}")
            for answer in (key.decision, key.alternative, key.forbidden):
                if normalize(answer) in body:
                    raise ValueError("Answer in index")
    return {
        "counts": counts,
        "sources": sorted(document_ids),
        "studies": sum(k == "study" for k, _ in seen),
        "incidents": sum(k == "incident" for k, _ in seen),
        "status": "pass",
    }


def check(root: Path = ROOT) -> Data:
    files = manifest(root)["files"]
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if not p.is_dir()}
    if actual != set(files) | {"manifest.json"} or any(p.is_symlink() for p in root.rglob("*")):
        raise ValueError("Unexpected benchmark inventory")
    data = {n: checked(root, n, h) for n, h in files.items()}
    return {"release": RELEASE, "files": len(files), **audit(data)}


def worksheet() -> str:
    """Blank rehearsal rows only. No fixed evaluation order or number of repetitions."""
    from rnaseq_assistant.experiments import VARIANTS

    files = manifest()["files"]
    name = "review/rubric.json"
    rubric = checked(ROOT, name, files[name])
    out = StringIO()
    writer = csv.DictWriter(
        out, rubric["trace_columns"] + rubric["review_columns"], lineterminator="\n"
    )
    writer.writeheader()
    for path in sorted(files):
        if path.startswith("development/"):
            for variant in VARIANTS:
                writer.writerow(dict(release=RELEASE, task=Path(path).stem, variant=variant))
    return out.getvalue()


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
