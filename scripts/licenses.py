"""Inventory declared license metadata without redistributing package contents."""

import csv
import importlib.metadata as md
import re
import sys
import tomllib
from pathlib import Path


def main() -> None:
    """Emit one TSV record per locked distribution in the full environment."""
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(("Package", "Version", "Declared license"))
    for package in tomllib.loads(Path("uv.lock").read_text())["package"]:
        if package["name"] == "rnaseq-assistant":
            continue
        metadata = md.metadata(package["name"])
        if metadata["Version"] != package["version"]:
            raise ValueError(f"Version mismatch for {package['name']}")
        names = [
            c.rsplit(" :: ", 1)[-1]
            for c in metadata.get_all("Classifier", [])
            if c.startswith("License :: ") and not c.endswith("OSI Approved")
        ]
        label = metadata.get("License-Expression") or " OR ".join(names)
        if not label:
            label = (metadata.get("License") or "REVIEW").strip().splitlines()[0][:90]
        writer.writerow((package["name"], package["version"], re.sub(r"\s+", " ", label)))


if __name__ == "__main__":
    main()
