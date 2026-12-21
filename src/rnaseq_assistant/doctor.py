"""Read-only preflight for the locked Ubuntu pilot."""

import csv
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import tomllib
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

LOCK_FILES = (
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    "renv.lock",
    "locks/pilot.json",
    "M0-SAMPLES.tsv",
    "M0-local.config",
    "M0-results/fastq.sha256",
    "docs/architecture/contracts/record.schema.json",
)


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    observed: str
    remedy: str = ""


def digest(path: Path, method: str = "sha256") -> str:
    """Hash a file in bounded memory."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, method).hexdigest()


def probe(*args: str) -> str:
    """Return bounded local command output without invoking a shell."""
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
            env={**os.environ, "NXF_OFFLINE": "true", "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (proc.stdout or proc.stderr).strip()


def version(name: str, output: str, expected: str) -> Check:
    """Match complete dotted versions, including Java patch revisions."""
    ok = bool(re.search(r"(?<![\d.])" + re.escape(expected) + r"(?![\d.])", output))
    return Check(
        name,
        ok,
        output.splitlines()[0] if output else "missing",
        "" if ok else f"Install or restore {name} {expected}. See README.md.",
    )


def project_quota() -> int:
    """Return the shared installation limit in bytes from the same lock as doctor."""
    return int(json.loads(Path("locks/pilot.json").read_text())["quota_bytes"])


def budget(used: int, extra: int, quota: int, free: dict[str, int]) -> list[Check]:
    """Evaluate the project quota and each filesystem independently."""
    if min(used, extra, quota) < 0 or not free:
        raise ValueError("Invalid storage forecast")
    return [
        Check(
            "quota",
            used + extra <= quota,
            f"{used} + {extra} / {quota} bytes",
            "Reduce the plan or review project storage before downloading.",
        ),
        *(
            Check(
                f"disk.{name}",
                available >= extra and available > 0,
                f"{available} bytes free",
                "Check physical free space. Do not prune shared Docker resources.",
            )
            for name, available in free.items()
        ),
    ]


def storage_snapshot(
    root: Path, home: Path, pilot: Path, lock: dict[str, Any], wsl: bool
) -> tuple[dict[str, int] | None, dict[str, int | None]]:
    """One du traversal accounts for hard links once. Missing measurements stay unknown."""
    paths = {
        "pilot": pilot,
        "workspace": home,
        "m0": root / "M0-results",
        "m4": root / "M4-results",
        "evidence": root / "evidence",
        "runtime": root / ".runtime",
        "site": root / "site",
    }
    disks = {"linux": home, "checkout": root}
    if wsl:
        disks["windows"] = Path("/mnt/c")
    free: dict[str, int | None] = {}
    for name, path in disks.items():
        try:
            free[name] = (
                None if name == "windows" and not path.is_mount() else shutil.disk_usage(path).free
            )
        except OSError:
            free[name] = None
    present = {str(p): k for k, p in paths.items() if p.exists()}
    if not present or any(p.is_symlink() for p in paths.values()):
        return None, free
    raw = probe("du", "-sb", "--null", "--", *present)
    if not raw or not raw.endswith("\0"):
        return None, free
    categories = dict.fromkeys(paths, 0)
    for record in raw[:-1].split("\0"):
        size, _, key = record.partition("\t")
        if key not in present or not size.isdecimal():
            return None, free
        categories[present.pop(key)] = int(size)
    if present:
        return None, free
    categories["images"] = sum(item["bytes"] for item in lock["images"])
    categories["models"] = lock["models_bytes"]
    return categories, free


def inventory(
    root: Path, home: Path, pilot: Path, lock: dict[str, Any], extra: int, wsl: bool
) -> list[Check]:
    """Count retained pilot, working environment, images and model storage."""
    categories, free = storage_snapshot(root, home, pilot, lock, wsl)
    if categories is None:
        return [Check("quota", False, "unknown", "Check read access to project storage.")]
    return budget(
        sum(categories.values()), extra, lock["quota_bytes"], {k: v or 0 for k, v in free.items()}
    )


def engines(lock: dict[str, Any], wsl: bool) -> list[Check]:
    """Verify local engine identity, cached immutable image IDs and model volume."""
    data = probe(
        "docker",
        "info",
        "--format",
        "{{.OperatingSystem}}|{{.ServerVersion}}|{{.MemTotal}}|{{.ID}}",
    )
    if not data or (wsl and "Docker Desktop" not in data):
        return [
            Check(
                "docker",
                False,
                "unavailable or wrong engine",
                "Start Docker Desktop and enable WSL integration, or check Docker on Linux.",
            )
        ]
    checks = [Check("docker", True, data)]
    refs = [item["ref"] for item in lock["images"]]
    actual = probe("docker", "image", "inspect", "--format", "{{.Id}}", *refs)
    expected = [item["id"] for item in lock["images"]]
    checks.append(
        Check(
            "images",
            actual.splitlines() == expected,
            f"{len(actual.splitlines())}/{len(refs)} local images",
            "Check image IDs against locks/pilot.json. No automatic pulls.",
        )
    )
    volume = lock["models_volume"]
    value = probe("docker", "volume", "inspect", "--format", "{{.Name}}", volume)
    checks.append(
        Check(
            "models.volume",
            value == volume,
            value or "missing",
            "Restore the project model volume. See M0-STATUS.ru.md.",
        )
    )
    return checks


def inputs(root: Path, pilot: Path, lock: dict[str, Any], deep: bool) -> list[Check]:
    """Check pilot artifact identities without launching Nextflow."""
    repo = pilot / "nxf/assets/nf-core/rnaseq"
    rev = probe("git", "-C", str(repo), "rev-parse", "HEAD")
    checks = [
        Check(
            "nf-core/rnaseq",
            rev == lock["pipeline_commit"],
            rev or "missing",
            f"Restore nf-core/rnaseq {lock['versions']['rnaseq']} at the locked commit.",
        )
    ]
    paths = {"bin/nextflow": lock["nextflow_sha256"]}
    for name, sha in lock["plugins_sha512"].items():
        paths[f"downloads/{name}.zip"] = sha
        checks.append(
            Check(
                name,
                (pilot / "nxf/plugins" / name / "lib").is_dir(),
                "plugin directory",
                "Restore the verified plugin archive and library.",
            )
        )
    for name, sha in lock["reference_sha256"].items():
        paths[f"reference/{name}"] = sha
    lines = (root / "M0-results/fastq.sha256").read_text().splitlines()
    with (root / "M0-SAMPLES.tsv").open() as stream:
        expected_reads = {
            f"fastq/{row['sra_run']}.fastq.gz" for row in csv.DictReader(stream, delimiter="\t")
        }
    if len(expected_reads) != 6 or len(lines) != len(expected_reads):
        raise ValueError("Incomplete pilot FASTQ manifest")
    for line in lines:
        sha, name = line.split()
        if name not in expected_reads or not re.fullmatch("[a-f0-9]{64}", sha):
            raise ValueError("Unexpected FASTQ name or checksum")
        expected_reads.remove(name)
        paths[name] = sha
    for name, expected in paths.items():
        path = pilot / name
        observed = "missing"
        if path.is_file() and path.stat().st_size:
            observed = "present"
            if deep or not name.startswith("fastq/"):
                observed = digest(path, "sha512" if len(expected) == 128 else "sha256")
        checks.append(
            Check(
                name,
                observed in ("present", expected),
                observed,
                "Check --pilot and restore the locked file.",
            )
        )
    return checks


def packages(root: Path) -> Check:
    """Compare every installed distribution in the local profile to the Linux lock."""
    data = tomllib.loads((root / "uv.lock").read_text())
    problems = []
    for package in data["package"]:
        name = package["name"]
        try:
            if importlib.metadata.version(name) != package["version"]:
                problems.append(name)
        except importlib.metadata.PackageNotFoundError:
            problems.append(name)
    return Check(
        "python.lock",
        not problems,
        ", ".join(problems) or "matched",
        "Run bash scripts/install.sh --all-groups.",
    )


def diagnose(root: Path, pilot: Path, home: Path, extra: int, deep: bool) -> dict[str, Any]:
    """Create one run manifest with expected identities and live observations."""
    lock = json.loads((root / "locks/pilot.json").read_text())
    versions = lock["versions"]
    wsl = "microsoft" in platform.release().lower()
    checks = [
        packages(root),
        version(
            "python", platform.python_version(), (root / ".python-version").read_text().strip()
        ),
        version("uv", probe("uv", "--version"), versions["uv"]),
        version("java", probe("java", "-version"), versions["java"]),
        *(
            version(name, probe(name, "--version"), versions["sra"])
            for name in ("prefetch", "fasterq-dump", "vdb-validate")
        ),
        *engines(lock, wsl),
        *inventory(root, home, pilot, lock, extra, wsl),
        *inputs(root, pilot, lock, deep),
    ]
    return {
        "schema": 1,
        "run_id": str(uuid4()),
        "at": datetime.now(UTC).isoformat(),
        "revision": probe("git", "-C", str(root), "rev-parse", "HEAD") or None,
        "platform": platform.platform(),
        "deep_fastq": deep,
        "expected": lock,
        "sha256": {name: digest(root / name) for name in LOCK_FILES},
        "checks": [asdict(c) | {"remedy": "" if c.ok else c.remedy} for c in checks],
        "ok": all(c.ok for c in checks),
    }
