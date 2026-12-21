"""Public GEO discovery and a bounded local runner for the validated plant pilot."""

import csv
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from .doctor import digest
from .policy import Data
from .study import PILOT, Request

COUNT = "salmon.merged.gene_counts_length_scaled.tsv"
PILOT_HASH = "abbc1764e45fdce4883bb29c3bc071741e20fe86dad6b609fd1c7336f597fdf1"
REFERENCE = "https://ftp.ensemblgenomes.ebi.ac.uk/pub/plants/release-63/"
GEO = "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc="


def public(method: str, **args: str) -> Data:
    """Fetch public GDS metadata, without sending project paths or user identifiers."""
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + method + ".fcgi?"
    with urllib.request.urlopen(
        url + urlencode(dict(db="gds", retmode="json", **args)), timeout=30
    ) as f:
        out: Data = json.loads(f.read(4_000_000))
    return out


def discover(question: str, live: bool) -> Data:
    """Rank public Arabidopsis RNA-seq records or inspect the preserved M0 candidate."""
    match = re.search(r"\bGSE\d+\b", question, re.I)
    gene = re.search(r"\b(?:athb\d+|at[1-5]g\d{5})\b", question, re.I)
    term = match[0].upper() if match else gene[0].upper() if gene else "seedling"
    entities = {
        "organism": "Arabidopsis thaliana",
        "focus": term,
        "contrast": "athb1-1 / WT" if term in ("GSE66666", "ATHB1") else "verify manually",
    }
    rows: list[Data] = []
    queries = []
    if live:
        for focus in dict.fromkeys([term, "seedling"]):
            query = (
                f'{focus} AND "Arabidopsis thaliana"[Organism] AND GSE[ETYP] AND '
                '"Expression profiling by high throughput sequencing"[DataSet Type]'
            )
            queries.append(query)
            time.sleep(0.36)
            ids = public("esearch", term=query, retmax="10")["esearchresult"]["idlist"]
            if not ids:
                continue
            time.sleep(0.36)
            records = public("esummary", id=",".join(ids))["result"]
            rows.extend(records[i] for i in ids if i in records)
            if len(rows) >= 5:
                break
    else:
        rows = [
            {
                "accession": "GSE66666",
                "title": "WT and athb1-1 seedlings under short days",
                "taxon": entities["organism"],
                "n_samples": 6,
                "bioproject": "PRJNA277695",
                "extrelations": [{"relationtype": "SRA", "targetobject": "SRP055992"}],
                "samples": [{"title": s["group"] + " Rep" + s["replicate"]} for s in samples()],
            }
        ]
    ranked: dict[str, Data] = {}
    for r in rows:
        acc = r.get("accession", "")
        if not re.fullmatch("GSE[0-9]+", acc) or "Arabidopsis thaliana" not in r.get("taxon", ""):
            continue
        links = [
            x["targetobject"] for x in r.get("extrelations", []) if x.get("relationtype") == "SRA"
        ]
        labels = [x["title"] for x in r.get("samples", [])][:12]
        hit = term.lower() in (acc + " " + r["title"] + " " + r.get("summary", "")).lower()
        count = int(r["n_samples"])
        ranked[acc] = {
            "id": acc,
            "title": r["title"],
            "url": GEO + acc,
            "score": 4 * int(hit) + 2 * bool(links) + int(bool(labels)) + int(4 <= count <= 12),
            "reasons": [
                "Arabidopsis RNA-seq",
                "focus match" if hit else "broader seedling match",
                "SRA linked" if links else "no verified SRA link",
                "group labels available" if labels else "missing group labels",
            ],
            "sra": links,
            "labels": labels,
            "n": count,
            "supported": acc == "GSE66666" and bool(links),
        }
    candidates = sorted(ranked.values(), key=lambda x: -x["score"])[:5]
    return {
        "entities": entities,
        "live": live,
        "queries": queries,
        "candidates": candidates,
        "limitation": "Only GSE66666 has approved mapping and reference."
        if len(candidates) >= 3
        else "Fewer than three records in the supplied search or offline snapshot.",
    }


def samples() -> list[dict[str, str]]:
    with Path("M0-SAMPLES.tsv").open() as f:
        return list(csv.DictReader(f, delimiter="\t"))


def checked_download(url: str, target: Path, expected: str) -> None:
    with urllib.request.urlopen(url, timeout=120) as f, target.open("xb") as out:
        shutil.copyfileobj(f, out)
    if digest(target) != expected:
        raise ValueError("Reference checksum mismatch")


def reference_url(name: str) -> str:
    part = (
        "gtf/arabidopsis_thaliana/"
        if name.endswith("gtf.gz")
        else "fasta/arabidopsis_thaliana/dna/"
    )
    return REFERENCE + part + name


def verify_remote() -> None:
    """Probe only the pinned Ensembl resources before downloading sequence data."""
    for name in json.loads(Path("locks/pilot.json").read_text())["reference_sha256"]:
        request = urllib.request.Request(reference_url(name), method="HEAD")
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status != 200:
                raise ValueError("Reference unavailable")


def inputs(folder: Path, q: Request) -> Data:
    """Reuse verified inputs, or acquire the exact approved SRA and Ensembl identities."""
    lock = json.loads(Path("locks/pilot.json").read_text())
    base = folder / "data" if q.pipeline == "acquire" else PILOT
    acquire = base != PILOT
    reads = {
        Path(n).name: h
        for h, n in (s.split() for s in Path("M0-results/fastq.sha256").read_text().splitlines())
    }
    src = samples()
    if [x["group"] for x in src] != ["WT"] * 3 + ["athb1-1"] * 3 or len(reads) != 6:
        raise ValueError("Pilot identity mismatch")
    if acquire:
        (base / "reference").mkdir(parents=True)
        (base / "fastq").mkdir()
    reference = {}
    for name, value in lock["reference_sha256"].items():
        path = base / "reference" / name
        if acquire:
            checked_download(reference_url(name), path, value)
        if digest(path) != value:
            raise ValueError("Reference changed")
        reference["gtf" if name.endswith("gtf.gz") else "fasta"] = str(path)
    rows = []
    for item in src:
        run = item["sra_run"]
        if not re.fullmatch(r"SRR\d+", run) or run + ".fastq.gz" not in reads:
            raise ValueError("Unexpected accession")
        fq = base / "fastq" / (run + ".fastq.gz")
        if acquire:
            sra = base / run / (run + ".sra")
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                for cmd in (
                    ["prefetch", run, "-O", str(base)],
                    ["vdb-validate", str(sra)],
                    ["fasterq-dump", str(sra), "-e", "2", "-O", tmp, "-t", tmp],
                ):
                    with (folder / "acquire.log").open("a") as log:
                        subprocess.run(
                            cmd,
                            check=True,
                            timeout=1800,
                            cwd=base,
                            stdout=log,
                            stderr=subprocess.STDOUT,
                        )
                with (
                    (Path(tmp) / (run + ".fastq")).open("rb") as source,
                    gzip.open(fq, "xb") as out,
                ):
                    shutil.copyfileobj(source, out)
                with gzip.open(fq, "rb") as check:
                    bases = sum(len(line.rstrip()) for i, line in enumerate(check) if i % 4 == 1)
                if bases != int(item["bases"]):
                    raise ValueError("Unexpected FASTQ base count")
        elif digest(fq) != reads[fq.name]:
            raise ValueError("FASTQ changed")
        rows.append([item["group"] + "_" + item["replicate"], str(fq), "", "auto"])
    with (folder / "samplesheet.csv").open("x") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["sample", "fastq_1", "fastq_2", "strandedness"])
        writer.writerows(rows)
    config = Path("M0-local.config").read_text().replace("maxRetries = 1", "maxRetries = 0")
    config += "\nprocess { withLabel: error_retry { maxRetries = 0 } }\n"
    (folder / "nextflow.config").write_text(config)
    result = {
        "reference": reference,
        "samples": rows,
        "sha256": {
            row[0]: digest(Path(row[1])) if acquire else reads[Path(row[1]).name] for row in rows
        },
        "mode": q.pipeline,
        "config": digest(folder / "nextflow.config"),
        "samplesheet": digest(folder / "samplesheet.csv"),
    }
    (folder / "inputs.json").write_text(json.dumps(result, indent=2))
    return result


def restore_sheet(folder: Path, params: Data) -> str:
    """Recreate only a missing local sheet from the committed acquisition receipt."""
    sheet = folder / "samplesheet.csv"
    if folder.is_symlink() or sheet.is_symlink() or sheet.exists():
        raise ValueError("Refusing to overwrite an existing samplesheet")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["sample", "fastq_1", "fastq_2", "strandedness"])
    writer.writerows(params["samples"])
    data = stream.getvalue().encode()
    expected = hashlib.sha256(data).hexdigest()
    if expected != params["samplesheet"]:
        raise ValueError("Cannot reproduce the approved samplesheet")
    with sheet.open("xb") as target:
        target.write(data)
    if digest(sheet) != expected:
        raise ValueError("Restored samplesheet differs")
    return expected


def launch(folder: Path, params: Data, serial: bool = False) -> Path:
    """Start only the pinned local pipeline with registered settings, no command interpolation."""
    if (
        digest(folder / "samplesheet.csv") != params["samplesheet"]
        or digest(folder / "nextflow.config") != params["config"]
    ):
        raise ValueError("Changed inputs")
    lock = json.loads(Path("locks/pilot.json").read_text())
    if digest(PILOT / "bin/nextflow") != lock["nextflow_sha256"]:
        raise ValueError("Changed Nextflow binary")
    for name, fastq, *_ in params["samples"]:
        if digest(Path(fastq)) != params["sha256"][name]:
            raise ValueError("Changed reads")
    for f in params["reference"].values():
        if digest(Path(f)) != lock["reference_sha256"][Path(f).name]:
            raise ValueError("Changed reference")
    repo = PILOT / "nxf/assets/nf-core/rnaseq"
    commit = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    if commit != json.loads(Path("locks/pilot.json").read_text())["pipeline_commit"]:
        raise ValueError("Wrong pipeline revision")
    out = folder / "results"
    ref = params["reference"]
    config = folder / "nextflow.config"
    if serial:
        alt = folder / "serial.config"
        alt.write_text(config.read_text().replace("cpus: 3", "cpus: 1"))
        config = alt
    cmd = [
        str(PILOT / "bin/nextflow"),
        "-c",
        str(config),
        "run",
        str(repo),
        "-profile",
        "docker",
        "-ansi-log",
        "false",
        "--input",
        str(folder / "samplesheet.csv"),
        "--outdir",
        str(out),
        "--fasta",
        ref["fasta"],
        "--gtf",
        ref["gtf"],
        "--igenomes_ignore",
        "--skip_alignment",
        "--pseudo_aligner",
        "salmon",
    ]
    if (folder / ".nextflow/history").is_file():
        cmd.append("-resume")
    env = {**os.environ, "NXF_HOME": str(PILOT / "nxf"), "NXF_OFFLINE": "true"}
    with (folder / "nextflow.log").open("a") as log:
        subprocess.run(
            cmd, env=env, cwd=folder, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=9000
        )
    return out
