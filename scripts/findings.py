"""Read one completed study. No tool dispatch or writes to result directories."""

import csv
import gzip
import json
from dataclasses import dataclass, field
from functools import cached_property
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
import pandas as pd

from rnaseq_assistant.doctor import digest
from rnaseq_assistant.policy import Data
from rnaseq_assistant.statistics import load_table, selection
from rnaseq_assistant.study import Request

READ_ERRORS = (OSError, EOFError, ValueError, KeyError, TypeError, csv.Error, StopIteration)


@dataclass
class Findings:
    folder: Path
    q: Request
    cap: Data
    qc: Data
    enrichment: Data
    report: Data
    hashes: Data = field(default_factory=dict)
    actions: tuple[str, ...] = ()

    @classmethod
    def example(cls) -> "Findings":
        base = Path("M4-results/pilot")
        pilot = json.loads(base.with_suffix(".json").read_text())

        def read(name: str) -> Data:
            path = base / name
            if path.is_symlink() or not path.is_file():
                return {}
            try:
                result: Data = json.loads(path.read_text())
                return result
            except READ_ERRORS:
                return {}

        return cls(
            base,
            Request.model_validate(pilot["pilot"]),
            pilot["stats"],
            read("qc.review.json"),
            read("enrichment.json"),
            read("report.render.json"),
            pilot["matching_hashes"],
            tuple(pilot["actions"]),
        )

    @classmethod
    def from_run(cls, folder: Path, r: Data) -> "Findings":
        completed = {
            s["action"]: out
            for s, out in zip(r["plan"]["steps"], r["outputs"], strict=False)
            if not out.get("skipped")
        }
        q = Request.model_validate(r["plan"]["study"])
        hashes = {}
        if q.matrix:
            hashes["expression.tsv"] = (
                r.get("manifest", {}).get("study", {}).get("uploads", {}).get(q.matrix)
            )
        return cls(
            folder,
            q,
            completed.get("de.compute") or completed.get("de.import", {}),
            completed.get("qc.review", {}),
            completed.get("enrichment.run", {}),
            completed.get("report.render", {}),
            hashes,
            tuple(completed),
        )

    @property
    def groups(self) -> tuple[str, str]:
        levels = self.cap.get("levels")
        if levels and len(levels) == 2:
            return levels[1], levels[0]
        parts = [v.strip() for v in self.q.contrast.split("/")]
        return (parts[0], parts[1]) if len(parts) == 2 and all(parts) else ("", "")

    @property
    def sources(self) -> list[Data]:
        sources: list[Data] = self.enrichment.get("sources", [])
        return sources

    @property
    def method(self) -> str:
        return str(self.enrichment.get("method", ""))

    def local(self, name: str) -> Path:
        path = self.folder / name
        if (
            path.parent != self.folder
            or path.is_symlink()
            or not path.is_file()
            or path.stat().st_nlink != 1
        ):
            raise ValueError("Missing or linked result")
        return path

    def table(self, name: str) -> Any:
        """Only the portable example contains compressed, fingerprinted copies."""
        expected = self.cap.get("sha256") if name == "de.tsv" else self.hashes.get(name)
        if "de.tsv" in self.hashes:
            with gzip.open(self.local(name + ".gz"), "rb") as stream:
                raw = stream.read(10_000_001)
            if len(raw) > 10_000_000 or sha256(raw).hexdigest() != expected:
                raise ValueError("Changed example")
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / name
                path.write_bytes(raw)
                return self.parse(path)
        path = self.local(name)
        if expected and digest(path) != expected:
            raise ValueError("Changed result")
        return self.parse(path)

    def parse(self, path: Path) -> Any:
        if path.name == "de.tsv":
            return load_table(path, self.q.source if self.q.task == "post_de" else "DESeq2")
        with path.open() as stream:
            columns = next(csv.reader(stream, delimiter="\t"))
        if (
            len(columns) < 3
            or len(set(columns)) != len(columns)
            or not all(c.strip() for c in columns[1:])
        ):
            raise ValueError("Ambiguous samples")
        frame = pd.read_table(path, dtype=str, keep_default_na=False).set_index(columns[0])
        if not frame.index.is_unique or (frame.index.str.strip() == "").any():
            raise ValueError("Ambiguous genes")
        return frame.apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan)

    @cached_property
    def de(self) -> Any:
        try:
            frame = self.table("de.tsv")
            if len(frame) == self.cap.get("genes"):
                return frame
        except READ_ERRORS:
            pass
        return None

    @cached_property
    def usable(self) -> Any:
        if self.de is None or not {"q", "lfc"} <= set(self.de.columns):
            return None
        return self.de.dropna(subset=["q", "lfc"])

    @cached_property
    def chosen(self) -> Any:
        if self.usable is None or self.usable.empty:
            return None
        ids = selection(self.usable, self.q)
        if len(ids) != self.cap.get("selected"):
            return None
        return self.usable.loc[ids]

    @property
    def selected_count(self) -> int | None:
        if self.chosen is not None or self.cap.get("selected", 0) > 0:
            return int(self.cap["selected"])
        return None

    @property
    def rank_count(self) -> int | None:
        if not self.cap.get("rank_field") or not self.cap.get("full"):
            return None
        return int(self.cap["ranked"])

    @property
    def directions(self) -> tuple[int, int] | None:
        if self.chosen is None:
            return None
        return int((self.chosen.lfc > 0).sum()), int((self.chosen.lfc < 0).sum())

    @cached_property
    def expression(self) -> Any:
        try:
            matrix = self.table("expression.tsv")
            ids = [row[0] for row in self.cap.get("rows", [])]
            if ids:
                if set(ids) != set(matrix.columns) or len(set(ids)) != len(ids):
                    return None
                matrix = matrix[ids]
            matrix = matrix.dropna()
            return None if matrix.empty else matrix
        except READ_ERRORS:
            return None

    @cached_property
    def heat(self) -> Any:
        if self.expression is None or self.de is None:
            return None
        values = self.expression.reindex(self.de.index).dropna()
        if self.chosen is not None:
            preferred = values.index.intersection(self.chosen.index)
            if len(preferred):
                values = values.loc[preferred]
        sd = values.std(axis=1)
        values = values.loc[sd[sd > 0].nlargest(20).index]
        if values.empty:
            return None
        return values.sub(values.mean(axis=1), axis=0).div(values.std(axis=1), axis=0)

    @cached_property
    def pca(self) -> Any:
        """Project centered expression without selecting genes by differential expression."""
        if not self.cap.get("rows") or self.expression is None:
            return None
        x = self.expression.to_numpy(dtype=float, copy=True).T
        if min(x.shape) < 2 or x.shape[0] < 3:
            return None
        x -= x.mean(axis=0)
        try:
            # Gram matrix is samples × samples, even for tens of thousands of genes.
            values, vectors = np.linalg.eigh(x @ x.T)
        except np.linalg.LinAlgError:
            return None
        if not np.isfinite(values).all() or values[-2] <= max(0, values[-1]) * 1e-12:
            return None
        top = values[:-3:-1]
        scores = vectors[:, :-3:-1] * np.sqrt(top)
        for column in scores.T:
            if column[np.argmax(abs(column))] < 0:
                column *= -1
        return scores, 100 * top / values.clip(min=0).sum()

    @cached_property
    def sensitivity(self) -> tuple[int, int] | None:
        """The saved check covers the original hits only, not the full universe."""
        if self.method != "GSEA":
            return None
        try:
            df = pd.read_table(self.local("sensitivity.tsv"))
            go = next(s for s in self.sources if s["database"] == "GO")
            original = {row["term"] for row in go["top"] if row["q"] < self.q.alpha}
            if (
                "Term" not in df
                or not original
                or len(df) != go["significant"]
                or set(df.Term) != original
            ):
                return None
            if not df["FDR q-val_main"].between(0, self.q.alpha, inclusive="left").all():
                return None
            other = df["FDR q-val_reverse"]
            if other.between(0, 1).all():
                return int((other < self.q.alpha).sum()), len(df)
        except READ_ERRORS:
            pass
        return None
