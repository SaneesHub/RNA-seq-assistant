"""M5.2 recovery boundaries for the local Nextflow adapter."""

import json
import subprocess
from pathlib import Path

import pytest

from rnaseq_assistant.doctor import digest
from rnaseq_assistant.healing import missing_sheet_error, recover
from rnaseq_assistant.launch import restore_sheet


@pytest.fixture
def receipt(tmp_path):
    sheet = tmp_path / "samplesheet.csv"
    sheet.write_text('sample,fastq_1,fastq_2,strandedness\nWT_1,"/reads/a,b.gz",,auto\n')
    data = {"samples": [["WT_1", "/reads/a,b.gz", "", "auto"]], "samplesheet": digest(sheet)}
    sheet.rename(tmp_path / "held.csv")
    return data


def validation_error(path):
    return (
        "ERROR ~ Validation of pipeline parameters failed!\n"
        f"* --input ({path}): the file or directory '{path}' does not exist\n"
    )


def events(folder):
    return [json.loads(row) for row in (folder / "incidents.jsonl").read_text().splitlines()]


@pytest.mark.parametrize("when", ["before", "after"])
def test_missing_sheet_recovery(tmp_path, receipt, when):
    calls = []
    path = tmp_path / "samplesheet.csv"

    def start(serial):
        calls.append(serial)
        if len(calls) == 1 and when == "after":
            (tmp_path / "nextflow.log").write_text(validation_error(path))
            raise subprocess.CalledProcessError(1, ["nextflow"])
        assert digest(path) == receipt["samplesheet"]
        return tmp_path

    def retry():
        return recover(
            tmp_path,
            start,
            lambda folder: (folder / "samplesheet.csv").is_file(),
            restore_sheet=lambda: restore_sheet(tmp_path, receipt),
        )

    assert retry() == tmp_path
    assert path.read_bytes() == (tmp_path / "held.csv").read_bytes()
    assert [e["result"] for e in events(tmp_path)] == ["reserved", "restored", "verified"]
    assert events(tmp_path)[0]["exit"] == (1 if when == "after" else None)
    assert events(tmp_path)[-1]["attempt"] == 1
    with pytest.raises(ValueError, match="reconciliation"):
        retry()
    assert calls == [False, False]


@pytest.mark.parametrize("case", ["changed", "link", "modified_receipt"])
def test_sheet_identity(tmp_path, receipt, case):
    path = tmp_path / "samplesheet.csv"
    if case == "changed":
        path.write_text("foreign content")
    elif case == "link":
        path.symlink_to(tmp_path / "outside")
    else:
        receipt["samples"][0][0] = "other"
    with pytest.raises(ValueError):
        restore_sheet(tmp_path, receipt)
    assert not (tmp_path / "outside").exists()
    assert digest(tmp_path / "held.csv") == receipt["samplesheet"]
    if case == "changed":
        assert path.read_text() == "foreign content"
    else:
        assert not path.exists()


@pytest.mark.parametrize(
    "extra",
    [
        "retrying process",
        "Submitted process > job",
        "Cached process > job",
        "incompatible version",
        "attempt 2",
        "attempt 10",
        "* --other: missing file",
        "ERROR ~ unexpected failure",
        "out of memory",
    ],
)
def test_ambiguous_fault_stops(tmp_path, extra):
    def start(serial):
        (tmp_path / "nextflow.log").write_text(
            validation_error(tmp_path / "samplesheet.csv") + extra + "\n"
        )
        raise subprocess.CalledProcessError(1, ["nextflow"])

    with pytest.raises(subprocess.CalledProcessError):
        recover(tmp_path, start, lambda _: True, restore_sheet=lambda: pytest.fail("not eligible"))
    assert [e["result"] for e in events(tmp_path)] == ["stopped"]


def test_wrong_sheet(tmp_path):
    path = tmp_path / "samplesheet.csv"
    assert not missing_sheet_error(validation_error(path.with_suffix(".csv.old")), path)
    assert not missing_sheet_error(f"Unexpected error: {path} does not exist", path)


def test_recorded_validation_failure():
    root = Path("evidence/m52-20261220")
    manifest = json.loads((root / "manifest.json").read_text())
    study = Path("$HOME/.local/share/pet-test-m2/projects/m52local/studies") / manifest["scope"]
    first, second = (root / "T10/nextflow.txt").read_text().split("N E X T F L O W")[1:]
    assert missing_sheet_error(first, study / "samplesheet.csv")
    assert "Submitted process" not in first
    assert not missing_sheet_error(second, study / "samplesheet.csv")
    assert "Pipeline completed successfully" in second
    evidence = json.loads((root / "T10/downstream.json").read_text())
    assert evidence["sheet_sha256"] == evidence["held_sha256"]
    assert evidence["matrix_sha256"] == evidence["de_input_sha256"]
    assert not any(evidence["differences"].values())


def test_receipt_mismatch_cannot_retry(tmp_path, receipt):
    calls = []

    def start(serial):
        calls.append(serial)
        (tmp_path / "samplesheet.csv").read_bytes()
        return tmp_path

    receipt["samplesheet"] = "0" * 64
    with pytest.raises(ValueError, match="reproduce"):
        recover(
            tmp_path, start, lambda _: True, restore_sheet=lambda: restore_sheet(tmp_path, receipt)
        )
    assert calls == [False]
    assert [e["result"] for e in events(tmp_path)] == ["reserved", "restore rejected"]


def test_unrelated_file_not_repaired(tmp_path):
    def start(serial):
        (tmp_path / "other").read_bytes()
        return tmp_path

    with pytest.raises(FileNotFoundError):
        recover(
            tmp_path, start, lambda _: True, restore_sheet=lambda: pytest.fail("unrelated file")
        )
    assert not (tmp_path / "incidents.jsonl").exists()


def test_loss_on_second_attempt_cannot_reset_budget(tmp_path, receipt):
    def start(serial):
        raise FileNotFoundError(2, "No such file or directory", str(tmp_path / "samplesheet.csv"))

    with pytest.raises(FileNotFoundError):
        recover(
            tmp_path, start, lambda _: True, restore_sheet=lambda: restore_sheet(tmp_path, receipt)
        )
    assert [e["result"] for e in events(tmp_path)] == ["reserved", "restored", "stopped"]
