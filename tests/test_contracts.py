"""Cross-check M0 provenance and M1 examples with locked infrastructure."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from rnaseq_assistant.engine import pilot


def test_contracts() -> None:
    root = Path("docs/architecture/contracts")
    schema = json.loads((root / "record.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    for name in ("pilot", "paired", "workflow"):
        for line in (root / f"{name}.jsonl").read_text().splitlines():
            validator.validate(json.loads(line))
    for case in json.loads((root / "rejected.json").read_text()):
        assert not validator.is_valid(case["record"]), case["case_id"]


def test_provenance() -> None:
    root = Path("docs/architecture/contracts")
    project, dataset, *_ = (
        json.loads(row) for row in (root / "pilot.jsonl").read_text().splitlines()
    )
    lock = json.loads(Path("locks/pilot.json").read_text())
    assert project["quota_bytes"] == lock["quota_bytes"] == 60_000_000_000
    assert pilot()["quota_bytes"] == lock["quota_bytes"]
    assert dataset["geo_series"] == lock["geo"]
    images = Path("M0-results/images-six.txt").read_text().splitlines()
    for line, item in zip(images, lock["images"], strict=True):
        image_id, size, refs = line.split()
        assert (image_id, int(size), json.loads(refs)[0]) == (
            item["id"],
            item["bytes"],
            item["ref"],
        )
    packages = json.loads(Path("renv.lock").read_text())["Packages"]
    assert packages["DESeq2"]["Version"] == "1.46.0"
    assert packages["tximport"]["Version"] == "1.34.0"
