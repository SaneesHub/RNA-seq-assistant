"""Record offline CLI receipts for the four entry points in a disposable project."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def check(dest: Path, home: Path) -> None:
    def cli(*args):
        p = subprocess.run(
            ["rnaseq", "core", "--project", "entries", *args],
            env=os.environ | {"RNA_HOME": str(home)},
            capture_output=True,
            text=True,
        )
        if p.returncode:
            raise RuntimeError(p.stderr or p.stdout[-500:])
        return json.loads(p.stdout)

    files = {
        "before.tsv": "Sample\tTotal Sequences\t%GC\tadapter_content\nA\t100\t42\tfail\n",
        "after.tsv": "Sample\tTotal Sequences\t%GC\tadapter_content\nA_trimmed\t95\t43\tpass\n",
        "edge.tsv": "gene_id\tlogFC\tFDR\tF\nX\t2\t0.5\t5\n",
        "issue.txt": "featureCounts: file not found",
    }
    hashes = {}
    for name, value in files.items():
        path = home / name
        path.write_text(value)
        hashes[name] = cli("stage", str(path))["sha256"]
    probes = [
        (dict(task="search"), "SUCCEEDED", "catalog.search"),
        (dict(task="qc", before=["before.tsv"]), "SUCCEEDED", "qc.review"),
        (dict(task="qc", before=["before.tsv"], after=["after.tsv"]), "SUCCEEDED", "qc.review"),
        (
            dict(task="post_de", table="edge.tsv", source="edgeR", contrast="B / A"),
            "PARTIAL",
            "de.import",
        ),
        (
            dict(task="incident", log="issue.txt", tool="featureCounts"),
            "SUCCEEDED",
            "incident.diagnose",
        ),
    ]
    records = []
    for req, state, action in probes:
        path = home / "request.json"
        path.write_text(json.dumps(req))
        result = cli("study", str(path))
        assert result["state"] == state, result["state"]
        trace = cli("replay", result["id"])
        calls = [e["payload"] for e in trace if e["event"]["type"] == "tool"]
        assert action in json.dumps(calls)
        if req["task"] == "qc":
            assert result["outputs"][0]["comparison"] == bool(req.get("after"))
            assert [step["action"] for step in result["plan"]["steps"]] == ["qc.review"]
        if req["task"] == "search":
            assert (
                len(result["outputs"][0]["candidates"]) == 1 and result["outputs"][0]["limitation"]
            )
        records.append(
            dict(
                request=req,
                state=state,
                run=result["id"],
                calls=calls,
                outputs=result["outputs"],
                events=[e["event"] for e in trace],
            )
        )
    for name, value in hashes.items():
        assert (
            hashlib.sha256((home / "projects/entries/inbox" / name).read_bytes()).hexdigest()
            == value
        )
    data = json.dumps(
        dict(inputs=files, sha256=hashes, unchanged=True, records=records),
        ensure_ascii=False,
        indent=2,
    ).replace(str(home), "$TEMP")
    dest.write_text(data + "\n")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        check(Path(sys.argv[1]), Path(tmp))
