"""Tabular exports preserve literal identifiers and the original decimal fields."""

import csv
import gzip
import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from io import BytesIO, StringIO
from typing import Any

import xlsxwriter
from findings import Findings
from guide import Guide

from rnaseq_assistant.policy import SECRET

type Row = tuple[Any, ...]
DE_FIELDS = {
    "gene_id",
    "baseMean",
    "log2FoldChange",
    "lfcSE",
    "stat",
    "pvalue",
    "padj",
    "logFC",
    "logCPM",
    "LR",
    "F",
    "PValue",
    "FDR",
    "signed_stat",
}
SET_FIELDS = {
    "Name",
    "Term",
    "ES",
    "NES",
    "NOM p-val",
    "FDR q-val",
    "FWER p-val",
    "Tag %",
    "Gene %",
    "Lead_genes",
    "Gene_set",
    "Overlap",
    "P-value",
    "Adjusted P-value",
    "Odds Ratio",
    "Combined Score",
    "Genes",
}
SET_NUMERIC = {
    "ES",
    "NES",
    "NOM p-val",
    "FDR q-val",
    "FWER p-val",
    "P-value",
    "Adjusted P-value",
    "Odds Ratio",
    "Combined Score",
}


@dataclass
class Sheet:
    slug: str
    title: str
    columns: tuple[str, ...]
    rows: Iterable[Row]
    numeric: frozenset[int] = frozenset()


def literal(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    if SECRET.search(text):
        raise ValueError("Possible credential in result")
    return text


def number(value: Any) -> float | None:
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def original(f: Findings, name: str, fields: set[str]) -> tuple[tuple[str, ...], list[Row]]:
    """Only allow scientific fields of the current run, never user notes or arbitrary files."""
    compressed = name in ("de.tsv", "expression.tsv") and "de.tsv" in f.hashes
    path = f.local(name + ".gz" if compressed else name)
    if path.suffix == ".gz":
        with gzip.open(path, "rb") as stream:
            raw = stream.read(10_000_001)
    else:
        raw = path.read_bytes()
    expected = f.cap.get("sha256") if name == "de.tsv" else f.hashes.get(name)
    if expected and sha256(raw).hexdigest() != expected:
        raise ValueError("Modified result")
    reader = csv.reader(StringIO(raw.decode("utf-8-sig")), delimiter="\t")
    header = next(reader, [])
    if name == "expression.tsv" and header:
        header[0] = "gene_id"
    keep = [i for i, k in enumerate(header) if k in fields]
    if not keep or len(set(header)) != len(header):
        raise ValueError("Invalid columns")
    data = []
    for row in reader:
        if not row:
            continue
        if len(row) != len(header):
            raise ValueError("Invalid row")
        data.append(tuple(row[i] for i in keep))
    return tuple(header[i] for i in keep), data


def tables(f: Findings, g: Guide, metrics: list[Row]) -> Iterator[Sheet]:
    t = g.t
    yield Sheet(
        "summary",
        t("Сводка", "Summary"),
        (
            t("Показатель", "Measure"),
            t("Значение", "Value"),
            t("Единица или пояснение", "Unit or meaning"),
        ),
        metrics,
        frozenset({1}),
    )
    if f.cap.get("rows"):
        yield Sheet(
            "samples",
            t("Образцы", "Samples"),
            ("sample_id", "group", "subject_id"),
            (tuple(x) for x in f.cap["rows"]),
        )
    if f.qc.get("samples"):
        yield Sheet(
            "qc",
            "QC",
            ("sample_id", "stage", "reads", "GC (%)", "module", "status"),
            (
                (r["sample"], stage, part.get("reads"), part.get("gc"), module, status)
                for r in f.qc["samples"]
                for stage in ("before", "after")
                if (part := r.get(stage))
                for module, status in (part.get("flags") or {"": ""}).items()
            ),
            frozenset({2, 3}),
        )
    if f.de is not None:
        columns, rows = original(f, "de.tsv", DE_FIELDS)
        idx = columns.index("gene_id")
        if [row[idx] for row in rows] != list(f.de.index):
            raise ValueError("Input changed")
        numeric = frozenset(i for i in range(len(columns)) if i != idx)
        yield Sheet("de", t("Все гены", "All genes"), columns, rows, numeric)
        if f.chosen is not None:
            selected = set(f.chosen.index)
            yield Sheet(
                "selected",
                t("Отбор", "Selected"),
                columns,
                (row for row in rows if row[idx] in selected),
                numeric,
            )
        del rows
    if f.expression is not None:
        columns, raw_matrix = original(f, "expression.tsv", {"gene_id", *f.expression.columns})
        if "gene_id" not in columns:
            raise ValueError("Missing expression identifiers")
        order = [columns.index(name) for name in ("gene_id", *f.expression.columns)]
        valid = set(f.expression.index)
        yield Sheet(
            "expression",
            t("Экспрессия", "Expression"),
            ("gene_id", *f.expression.columns),
            (tuple(row[i] for i in order) for row in raw_matrix if row[order[0]] in valid),
            frozenset(range(1, 1 + len(f.expression.columns))),
        )
    if f.pca is not None:
        coords, ratios = f.pca
        yield Sheet(
            "pca",
            "PCA",
            ("sample_id", "group", *(f"PC{i + 1} ({v:.2f}%)" for i, v in enumerate(ratios))),
            ((row[0], row[1], *xy) for row, xy in zip(f.cap["rows"], coords, strict=True)),
            frozenset({2, 3}),
        )
    for s in f.sources:
        db = s["database"]
        if db not in ("GO", "Reactome") or not s.get("top"):
            continue
        path = f.folder / (db + ".tsv")
        if path.is_file():
            headers, entries = original(f, db + ".tsv", SET_FIELDS)
            field = "FDR q-val" if f.method == "GSEA" else "Adjusted P-value"
            j = headers.index(field)
            if (
                sum(float(row[j]) < f.q.alpha for row in entries if number(row[j]) is not None)
                != s["significant"]
            ):
                raise ValueError("Mismatched enrichment")
            numeric = frozenset(i for i, k in enumerate(headers) if k in SET_NUMERIC)
            yield Sheet(db, db, headers, entries, numeric)
        else:
            yield Sheet(
                db + "_top",
                db + " top",
                ("Term", "q", "NES"),
                ((x["term"], x["q"], x.get("nes")) for x in s["top"]),
                frozenset({1, 2}),
            )
    if f.sensitivity:
        headers, entries = original(
            f,
            "sensitivity.tsv",
            {"Term", "NES_main", "NES_reverse", "FDR q-val_main", "FDR q-val_reverse"},
        )
        yield Sheet(
            "sensitivity",
            t("Проверка порядка", "Tied ranks"),
            headers,
            entries,
            frozenset(i for i, k in enumerate(headers) if k != "Term"),
        )


def protected(text: str) -> str:
    """Quote formula-like text in delimited files. XLSX uses explicit literal cells."""
    return (
        "'" + text
        if text.lstrip().startswith(("=", "+", "-", "@", "'"))
        or text.startswith(("\t", "\r", "\n"))
        else text
    )


def data_files(sheets: Iterable[Sheet]) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    book = BytesIO()
    options = {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    with xlsxwriter.Workbook(book, options) as workbook:
        workbook.set_properties({"title": "RNA-seq", "created": datetime(2000, 1, 1)})
        header = workbook.add_format(
            {
                "bold": True,
                "font_color": "white",
                "bg_color": "#133144",
                "valign": "vcenter",
                "text_wrap": True,
            }
        )
        styles = [workbook.add_format({"bg_color": color}) for color in ("#FFFFFF", "#EFF7F7")]
        for table in sheets:
            ws = workbook.add_worksheet(table.title)
            ws.freeze_panes(1, 1)
            ws.set_tab_color("#00766D")
            ws.hide_gridlines(2)
            ws.set_row(0, 34)
            buffers = [StringIO(newline=""), StringIO(newline="")]
            writers = [
                csv.writer(b, delimiter=sep, lineterminator="\r\n")
                for b, sep in zip(buffers, (",", "\t"), strict=True)
            ]
            for j, label in enumerate(table.columns):
                if ws.write_string(0, j, literal(label), header) != 0:
                    raise ValueError("Worksheet column limit")
                width = (
                    54
                    if label in ("Term", "Lead_genes", "Genes")
                    else max(18, min(40, len(label) + 6))
                )
                if table.slug == "summary":
                    width = (34, 28, 66)[j]
                ws.set_column(j, j, width)
            for writer in writers:
                writer.writerow([protected(label) for label in table.columns])
            count = 0
            for count, row in enumerate(table.rows, 1):
                line = []
                for j, item in enumerate(row):
                    text = literal(item)
                    value = number(item) if j in table.numeric else None
                    style = styles[count % 2]
                    if value is None:
                        status = ws.write_string(count, j, text, style)
                        line.append(protected(text))
                    else:
                        status = ws.write_number(count, j, value, style)
                        line.append(text)
                    if status != 0:
                        raise ValueError("Excel limits exceeded")
                for writer in writers:
                    writer.writerow(line)
            ws.autofilter(0, 0, count, len(table.columns) - 1)
            for suffix, buf in zip(("csv", "tsv"), buffers, strict=True):
                out[f"tables/{table.slug}.{suffix}"] = buf.getvalue().encode("utf-8")
    out["tables/results.xlsx"] = book.getvalue()
    return out
