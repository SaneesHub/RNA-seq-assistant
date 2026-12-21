"""Scientific handlers for the same scoped executor used by CLI and Streamlit."""

import csv
import math
import re
import shutil
from pathlib import Path
from typing import Any

from . import launch
from .doctor import digest
from .engine import pilot
from .enrichment import enrich
from .healing import diagnose, recover
from .knowledge import Knowledge
from .policy import Data, Lookup, encode, read_object
from .qc import review
from .statistics import capabilities, check_pairs, compare, design, fit, header
from .store import Store, now, space
from .study import PILOT, Request


def inbox(store: Store, name: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", name):
        raise ValueError("Invalid input ID")
    path = store.root / "inbox" / name
    if path.parent.is_symlink() or path.is_symlink() or path.is_dir():
        raise ValueError("Invalid project input")
    return path


def upload(store: Store, name: str, data: bytes) -> str:
    """Stage an explicit client upload without overwriting an existing file."""
    path = inbox(store, name)
    if not 0 < len(data) <= 100_000_000:
        raise ValueError("Expected 1 to 100 MB per input")
    path.parent.mkdir(exist_ok=True, mode=0o700)
    if not path.exists():
        with path.open("xb") as f:
            f.write(data)
    if path.read_bytes() != data:
        raise ValueError("Filename already exists, choose another name")
    return digest(path)


def location(store: Store, r: Data) -> Path:
    parent = store.root / "studies"
    path = parent / str(r["scope"])
    if path.is_symlink() or parent.is_symlink() or path.resolve().parent != parent:
        raise ValueError("Invalid study directory")
    return path


def pins(store: Store, settings: Data) -> Data:
    q = Request.model_validate(settings)
    return {
        "uploads": {n: digest(inbox(store, n)) for n in q.files()},
        "snapshot": store.preference("snapshot") if q.advice == "llm_rag" else "",
        "go": digest(Path("locks/go.json")),
        "script": digest(Path("scripts/de.R")),
    }


def columns(matrix: Path) -> list[str]:
    return [s for s in header(matrix) if s not in ("gene_id", "gene_name")]


def usable_results(out: Path, need_qc: bool) -> bool:
    """Check that the matrix is rectangular and usable before reporting recovery."""
    matrix = out / "salmon" / launch.COUNT
    if not matrix.is_file() or not columns(matrix):
        return False
    if need_qc:
        folder = out / "multiqc/multiqc_report_data"
        for stage in ("raw", "trimmed"):
            report = folder / f"multiqc_fastqc_fastqc_{stage}.txt"
            if not report.is_file() or not report.stat().st_size:
                return False
    with matrix.open() as handle:
        reader = csv.reader(handle, delimiter="\t")
        names = next(reader)
        if names[0] != "gene_id":
            return False
        positions = [i for i, n in enumerate(names) if n not in ("gene_id", "gene_name")]
        genes: set[str] = set()
        for row in reader:
            if len(row) != len(names) or not row[0] or row[0] in genes:
                return False
            genes.add(row[0])
            try:
                if not all(math.isfinite(float(row[i])) and float(row[i]) >= 0 for i in positions):
                    return False
            except ValueError:
                return False
        return bool(genes)


RESERVES = {"reuse": 10**9, "nextflow": 8 * 10**9, "acquire": 18 * 10**9}


def limits(storage: Data, mode: str) -> list[str]:
    """The same feasibility test powers the storage page and the executor."""
    values = {
        "quota": storage["remaining_estimate"],
        **storage.get("disks", {"linux": storage["free_bytes"]}),
    }
    return [k for k, v in values.items() if v is None or v < RESERVES[mode]]


def preflight(store: Store, q: Request) -> Data:
    """Verify local resources and the approved accessions before acquisition."""
    storage = space(store)
    reserve = RESERVES[q.pipeline]
    available = storage["remaining_estimate"]
    if limits(storage, q.pipeline):
        raise ValueError("Insufficient headroom for this plan")
    if q.pipeline == "acquire":
        if not all(shutil.which(x) for x in ("prefetch", "vdb-validate", "fasterq-dump")):
            raise ValueError("Missing SRA Toolkit")
        launch.verify_remote()
    else:
        paths = [PILOT / "fastq" / (s["sra_run"] + ".fastq.gz") for s in launch.samples()]
        paths.extend((PILOT / "reference").glob("*.gz"))
        if len(paths) < 8 or not all(p.is_file() for p in paths):
            raise ValueError("Pilot input unavailable")
    return {"reserved_estimate": reserve, "remaining_estimate": available, "mode": q.pipeline}


class Domain:
    """A dispatch object lives for one claim and holds no permissions of its own."""

    def __init__(self, store: Store, r: Data):
        self.store = store
        self.r = r
        self.q = Request.model_validate(r["plan"]["study"])
        self.folder = location(store, r)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.outputs = {
            s["action"]: v for s, v in zip(r["plan"]["steps"], r["outputs"], strict=False)
        }

    def file(self, name: str) -> Path:
        p = inbox(self.store, name)
        if digest(p) != self.r["manifest"]["study"]["uploads"][name]:
            raise ValueError("Input changed")
        return p

    def execute(self, action: str) -> Data:
        funcs = {
            "catalog.search": self.search,
            "dataset.select": self.select,
            "inputs.acquire": self.acquire,
            "pipeline.run": self.pipeline,
            "qc.review": self.qc,
            "de.compute": self.compute,
            "de.import": self.load,
            "method.choose": self.choose,
            "enrichment.run": self.enrichment,
            "report.render": self.report,
            "incident.diagnose": self.incident,
        }
        result = funcs[action]()
        (self.folder / (action + ".json")).write_text(encode(result))
        return result

    def search(self) -> Data:
        """Retrieve candidates and display whether pilot execution is possible."""
        result = launch.discover(self.q.question, self.q.live)
        if self.q.task != "search":
            result["forecast"] = preflight(self.store, self.q)
        return result

    def select(self) -> Data:
        """Bind the explicit choice to current public metadata and the six approved labels."""
        if self.q.task == "fit":
            return {"dataset": "local", "contrast": self.q.contrast}
        if not any(
            row["supported"]
            and row["n"] == 6
            and "SRP055992" in row["sra"]
            and len(row["labels"]) == 6
            for row in self.outputs["catalog.search"]["candidates"]
        ):
            raise ValueError("Missing supported public candidate")
        return {
            "dataset": "GSE66666",
            "mapping": pilot()["samples"],
            "approved": self.q.approved_ids,
        }

    def acquire(self) -> Data:
        """Prepare local verified inputs only after dataset selection."""
        preflight(self.store, self.q)
        return launch.inputs(self.folder, self.q)

    def pipeline(self) -> Data:
        """Run pinned Nextflow or use checked pilot results and compare header multiplicities."""
        q = self.q
        out = PILOT / "results-six"
        if q.pipeline != "reuse":
            out = recover(
                self.folder,
                lambda serial: launch.launch(self.folder, self.outputs["inputs.acquire"], serial),
                lambda p: usable_results(p, q.task == "study"),
                restore_sheet=lambda: launch.restore_sheet(
                    self.folder, self.outputs["inputs.acquire"]
                ),
            )
        matrix = out / "salmon" / launch.COUNT
        observed = columns(matrix)
        expected = q.approved_ids or pilot()["cohort"]["sample_ids"]
        delta = compare(expected, observed)
        key = digest(matrix)
        if q.observed_sha and key != q.observed_sha:
            raise ValueError("Matrix changed after revision")
        if (
            q.pipeline == "reuse"
            and not any(delta.values())
            and not q.observed_sha
            and key != launch.PILOT_HASH
        ):
            raise ValueError("Unverified cached matrix")
        result = {
            "mode": q.pipeline,
            "matrix": str(matrix),
            "sha256": key,
            "results": str(out),
            "observed": observed,
            "expected": expected,
            "differences": delta,
            "blocked": any(delta.values()),
            "consequence": "DE suspended. Review replication and group identity before proceeding."
            if any(delta.values())
            else "",
            "status": "reused" if q.pipeline == "reuse" else "completed",
        }
        return result

    def qc(self) -> Data:
        """Read one or two QC stages with no modifications to the input data."""
        if self.q.task == "qc":
            result = review(
                [self.file(n) for n in self.q.before], [self.file(n) for n in self.q.after]
            )
        else:
            folder = Path(self.outputs["pipeline.run"]["results"]) / "multiqc/multiqc_report_data"
            result = review(
                [folder / "multiqc_fastqc_fastqc_raw.txt"],
                [folder / "multiqc_fastqc_fastqc_trimmed.txt"],
            )
        from .qc_advice import advise

        q = Lookup(
            query=self.q.question,
            variant=self.q.advice,
            snapshot=self.r["manifest"]["study"]["snapshot"],
        )
        guidance = advise(Knowledge(self.store), q, result["samples"])
        for key in ("retrieval", "model"):
            if key in guidance:
                result[key] = guidance.pop(key)
        result["advice"] = guidance
        result["advice_status"] = guidance["support"]
        return result

    def compute(self) -> Data:
        """Fit two independent or paired groups after validating the exact design."""
        if self.q.task == "fit":
            spec = read_object(self.file(str(self.q.design_file)).read_text())
            matrix = self.file(str(self.q.table))
            levels = spec["cohort"]["levels"]
            if self.q.contrast != f"{levels[1]} / {levels[0]}":
                raise ValueError("Contrast mismatch")
        else:
            spec = pilot()
            record = self.outputs["pipeline.run"]
            matrix = Path(record["matrix"])
            if record["blocked"] or digest(matrix) != record["sha256"]:
                raise ValueError("Unverified cohort or changed matrix")
            if self.q.approved_ids:
                spec["cohort"]["sample_ids"] = self.q.approved_ids
                spec["samples"] = [
                    s for s in spec["samples"] if s["sample_id"] in self.q.approved_ids
                ]
        design(spec["cohort"], spec["samples"], columns(matrix))
        if self.q.task == "fit":
            check_pairs(spec)
        info = fit(matrix, self.folder, spec["cohort"], spec["samples"], self.q.alpha)
        return self.summary(info)

    def load(self) -> Data:
        """Copy the original DE table unchanged and preserve any supplied companions."""
        for n, dest in [
            (self.q.table, "de.tsv"),
            (self.q.matrix, "expression.tsv"),
            (self.q.background, "background.txt"),
        ]:
            if n:
                shutil.copyfile(self.file(n), self.folder / dest)
        return self.summary({"imported": self.q.source})

    def summary(self, info: Data) -> Data:
        status = capabilities(self.folder, self.q)
        return self.advise({**info, **status}, "method recommendation", status)

    def advise(self, result: Data, task: str, context: Any) -> Data:
        if self.q.advice != "baseline":
            result["advice_status"] = (
                "Unverified suggestion. Decisions follow validated rules only."
            )
            prompt = f"{task}. {self.q.question[:500]} {encode(context)[:2200]}"
            try:
                suggestion = Knowledge(self.store).answer(
                    {
                        "query": prompt,
                        "variant": self.q.advice,
                        "snapshot": self.r["manifest"]["study"]["snapshot"],
                    }
                )
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                result["advice_status"] = "Unavailable: " + type(exc).__name__
                return result
            result.update({k: v for k, v in suggestion.items() if k in ("model", "retrieval")})
            result["advice"] = {
                k: v for k, v in suggestion.items() if k not in ("model", "retrieval")
            }
        return result

    def choose(self) -> Data:
        """Accept only a method that is eligible for the actual imported or fitted table."""
        cap = self.outputs.get("de.compute") or self.outputs["de.import"]
        if self.q.method not in cap["eligible"]:
            raise ValueError("Method not eligible")
        return {"method": self.q.method, "table_sha256": cap["sha256"]}

    def enrichment(self) -> Data:
        """Invoke a fixed local implementation after verifying the selected table."""
        if digest(self.folder / "de.tsv") != self.outputs["method.choose"]["table_sha256"]:
            raise ValueError("DE input changed")
        for n, dest in [(self.q.reactome, "reactome.gmt"), (self.q.metadata, "reactome.json")]:
            if n:
                shutil.copyfile(self.file(n), self.folder / dest)
        return enrich(self.store.home, self.folder, self.q)

    def report(self) -> Data:
        """Publish both language versions from the same measurements."""
        from .report import render

        return render(self.folder, self.q, self.outputs)

    def incident(self) -> Data:
        """Diagnose supplied log text. An imported log cannot trigger execution."""
        log = self.file(str(self.q.log)).read_text(errors="replace")[-200000:]
        info = diagnose(self.q.tool, log)
        info["retry_permitted"] = False
        info["diagnostic_only"] = True
        result = self.advise(info, "technical diagnosis", info)
        (self.folder / "incidents.jsonl").write_text(
            encode({"result": "diagnosis only", "action": "stop", "at": now(), **result}) + "\n"
        )
        return result
