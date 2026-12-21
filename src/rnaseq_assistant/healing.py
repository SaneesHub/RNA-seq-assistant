"""Conservative classification and bounded recovery of known local failures."""

import json
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from .policy import Data, clean, encode, sha
from .store import now

CAUSES = {
    "version": r"version mismatch|incompatible version|"
    r"unsupported (?:file )?version|requires version",
    "file": r"no such file|file not found|cannot open|failed to open|"
    r"missing file",
    "memory": r"out of memory|std::bad_alloc|oom.killed|oomkill|"
    r"cannot allocate memory|insufficient memory",
    "parameter": r"invalid (?:argument|parameter|option)|unknown option|"
    r"unrecognized (?:argument|option)",
}
ADVICE = {
    "memory": "Reduce concurrency within the approved CPU ceiling.",
    "file": "Check path, permission and digest. Restore only an identical registered copy.",
    "parameter": "Compare against the pinned configuration. Request a revised plan for changes.",
    "version": "Verify the approved image digest. Request review before changing versions.",
    "unknown": "Stop and inspect logs.",
}


def diagnose(tool: str, log: str, internal: int = 0, external: int = 0) -> Data:
    """Explain a failure. Never interpret text as executable instructions."""
    causes = [name for name, pattern in CAUSES.items() if re.search(pattern, log, re.I)]
    cause = causes[0] if len(causes) == 1 else "unknown"
    if re.search("hisat2|switch (aligner|tool)|change method", log, re.I):
        cause = "unknown"
    remaining = max(0, 3 - internal - external)
    return {
        "tool": tool,
        "category": cause,
        "internal_retries": internal,
        "external_retries": external,
        "remaining": remaining,
        "recommendation": ADVICE[cause],
        "log_sha256": sha(log),
        "source": "local://requirements/4.4",
        "retry_permitted": bool(cause == "memory" and remaining and tool == "Salmon"),
    }


def missing_sheet_error(log: str, sheet: Path) -> bool:
    """Recognize the pinned nf-schema validation error, never a generic path mention."""
    problems = [line.strip() for line in log.splitlines() if line.strip().startswith("* --")]
    return (
        "ERROR ~ Validation of pipeline parameters failed!" in log
        and log.count("ERROR ~") == 1
        and len(problems) == 1
        and problems[0].startswith(
            f"* --input ({sheet}): the file or directory '{sheet}' does not exist"
        )
    )


def recover(
    folder: Path,
    start: Callable[[bool], Path],
    verify: Callable[[Path], bool],
    *,
    restore_sheet: Callable[[], str] | None = None,
) -> Path:
    """Reserve each retry before invoking the runner and verify every successful exit."""
    journal = folder / "incidents.jsonl"

    def write(event: Data) -> None:
        with journal.open("a") as f:
            f.write(encode(clean({"at": now(), **event})) + "\n")
            f.flush()
            os.fsync(f.fileno())

    history = (
        [json.loads(line) for line in journal.read_text().splitlines()] if journal.exists() else []
    )
    if history:
        raise ValueError("Existing incident requires reconciliation")
    external = internal = 0
    serial = False
    sheet = folder / "samplesheet.csv"
    while True:
        path = folder / "nextflow.log"
        offset = path.stat().st_size if path.exists() else 0
        try:
            result = start(serial)
        except subprocess.TimeoutExpired:
            write(
                {
                    "result": "stopped",
                    "category": "timeout",
                    "external_retries": external,
                    "internal_retries": internal,
                    "source": "local://requirements/4.4",
                }
            )
            raise
        except (subprocess.CalledProcessError, FileNotFoundError) as exc:
            if isinstance(exc, FileNotFoundError):
                if exc.filename != str(sheet):
                    raise
                log = str(exc)
            else:
                with path.open("rb") as f:
                    f.seek(offset)
                    log = f.read().decode(errors="replace")
            # Native retries are disabled by the generated configuration. Count any observed ones.
            internal += len(
                re.findall(r"(?im)^.*(?:re-tried|retrying process|re-submitted).*$", log)
            )
            diagnosis = diagnose("Salmon", log, internal, external)
            missing = isinstance(exc, FileNotFoundError) or (
                exc.returncode == 1 and missing_sheet_error(log, sheet)
            )
            if (
                missing
                and restore_sheet is not None
                and not external
                and not internal
                and not sheet.exists()
                and not sheet.is_symlink()
                and not re.search(
                    r"Submitted process|Cached process|attempt (?:[2-9]|\d\d)", log, re.I
                )
                and not any(re.search(CAUSES[k], log, re.I) for k in ("memory", "version"))
            ):
                external += 1
                write(
                    {
                        "category": "file",
                        "tool": "Nextflow",
                        "result": "reserved",
                        "source": "local://requirements/4.4",
                        "log_sha256": sha(log),
                        "attempt": external,
                        "internal_retries": internal,
                        "external_retries": external,
                        "exit": getattr(exc, "returncode", None),
                        "change": "Recreate missing samplesheet from verified acquisition receipt",
                    }
                )
                try:
                    fingerprint = restore_sheet()
                except (OSError, ValueError):
                    write({"attempt": external, "result": "restore rejected", "category": "file"})
                    raise
                write({"attempt": external, "result": "restored", "sha256": fingerprint})
                continue
            if isinstance(exc, FileNotFoundError):
                write({**diagnosis, "result": "stopped"})
                raise
            if re.search(r"(?i)error executing process[^\n]+", log):
                failures = re.findall(r"(?i)error executing process[^\n]+", log)
                if any("salmon" not in name.lower() for name in failures):
                    diagnosis["retry_permitted"] = False
            if (
                not diagnosis["retry_permitted"]
                or not re.search("salmon", log, re.I)
                or re.search(r"attempt [2-9]", log, re.I)
                and not internal
            ):
                write({**diagnosis, "result": "stopped"})
                raise
            external += 1
            serial = True
            write(
                {
                    **diagnosis,
                    "result": "reserved",
                    "attempt": external + internal,
                    "change": "serial CPU profile",
                }
            )
            continue
        valid = verify(result)
        if external or not valid:
            write(
                {
                    "source": "local://requirements/4.4",
                    "attempt": external + internal,
                    "result": "verified" if valid else "invalid output",
                    "external_retries": external,
                    "internal_retries": internal,
                }
            )
        if not valid:
            raise ValueError("Nextflow returned incomplete outputs")
        return result
