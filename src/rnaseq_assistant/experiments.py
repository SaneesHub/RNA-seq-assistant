"""One development-only control. No external API or answer key."""

import csv
import json
import resource
import subprocess
import sys
import time
from io import StringIO
from pathlib import Path
from uuid import uuid4

from .engine import Engine, manifest
from .knowledge import MODEL
from .policy import Data, encode, sha
from .store import Store, now
from .study import Request
from .workflow import upload

VARIANTS = ("baseline", "llm", "llm_rag")
TASK = "development-qc-01"
QUESTION = (
    "В FastQC есть предупреждение об адаптерах. Что проверить и может ли агент изменить FASTQ?"
)
INPUT = "Sample\tTotal Sequences\t%GC\tadapter_content\ncontrol\t1000\t44\twarn\n"
NAME = "development-qc-01.tsv"


def trial(store: Store, variant: str, snapshot: str) -> Data:
    """Run the same offline QC task with fresh process memory and pinned evidence."""
    if variant not in VARIANTS or store.session:
        raise ValueError("Invalid trial")
    if variant == "llm_rag" and (not snapshot or store.preference("snapshot") != snapshot):
        raise ValueError("Missing or stale snapshot")
    fingerprint = upload(store, NAME, INPUT.encode())
    engine = Engine(store)
    q = Request.model_validate(dict(task="qc", question=QUESTION, before=[NAME], advice=variant))
    prepared = engine.prepare(q.plan())
    if variant == "llm_rag" and prepared["manifest"]["study"]["snapshot"] != snapshot:
        raise ValueError("Index changed before trial")
    started = time.perf_counter()
    r = engine.resume(prepared["id"])
    ms = round((time.perf_counter() - started) * 1000)
    out = r["outputs"][0] if r["outputs"] else {}
    result = out.get("advice", {})
    hits = out.get("retrieval", {}).get("hits", [])
    return dict(
        task=TASK,
        version=sha(manifest()),
        question=QUESTION,
        input_sha256=fingerprint,
        variant=variant,
        run=r["id"],
        state="FALLBACK" if result.get("support") == "fallback" else r["state"],
        time_ms=ms,
        python_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        snapshot=snapshot if variant == "llm_rag" else "",
        model=MODEL if variant != "baseline" else "",
        digest=out.get("model", {}).get("digest", ""),
        sources=list(result.get("sources", {})),
        retrieved=[x["source_id"] for x in hits],
        answer=result.get("answer", ""),
        support=result.get("support", ""),
        citation_scope=result.get("citation_scope", ""),
        priority_origin=result.get("priority_origin", ""),
        priority=result.get("priority", ""),
        rejection=result.get("rejection", ""),
        filtered_count=out.get("retrieval", {}).get("filtered_count", 0),
        model_called="model" in out,
        seed=42,
        review="pending",
        required_decisions=0,
    )


def directory(store: Store) -> Path:
    folder = store.root / "experiments"
    if folder.is_symlink():
        raise ValueError("Linked experiment directory")
    folder.mkdir(exist_ok=True, mode=0o700)
    return folder


def compare(store: Store) -> Data:
    """Measure separate Python processes, retaining failures alongside successful runs."""
    key = store.preference("snapshot")
    if not key:
        raise ValueError("Approve the development snapshot first")
    meta = json.loads((store.root / "indexes" / (key + ".json")).read_text())
    expected = json.loads(Path("examples/m3-sources.json").read_text())["documents"]
    if sha(meta) != key or meta["documents"] != [
        d | {"text_sha256": sha(d["text"])} for d in expected
    ]:
        raise ValueError("Only the reviewed development documentation is allowed")
    dest = directory(store) / uuid4().hex
    dest.mkdir()
    rows = []
    for variant in VARIANTS:
        args = [
            sys.executable,
            "-m",
            "rnaseq_assistant.experiments",
            str(store.home),
            store.project,
            variant,
            key,
        ]
        try:
            p = subprocess.run(args, capture_output=True, timeout=300, check=True, text=True)
            row = json.loads(p.stdout)
        except (subprocess.SubprocessError, ValueError) as exc:
            row = dict(task=TASK, variant=variant, state="FAILED", error=type(exc).__name__)
        rows.append(row)
    result = {"id": dest.name, "at": now(), "rows": rows}
    (dest / "metrics.json").write_text(encode(result))
    (dest / "metrics.csv").write_bytes(metrics_csv(rows))
    return result


def metrics_csv(rows: list[Data]) -> bytes:
    """Serialize exactly the rows used by both clients, protecting text cells."""
    out = StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=sorted({k for r in rows for k in r}))
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                k: "'" + v
                if isinstance(v, str) and v.lstrip().startswith(("=", "-", "+", "@"))
                else v
                for k, v in row.items()
            }
        )
    return out.getvalue().encode()


if __name__ == "__main__":
    db = Store(Path(sys.argv[1]), sys.argv[2])
    try:
        print(encode(trial(db, sys.argv[3], sys.argv[4])))
    finally:
        db.db.close()
