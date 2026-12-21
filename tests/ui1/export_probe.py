"""Exercise local rendering on synthetic data without touching app projects or app dependencies."""

import hashlib
import json
import platform
import re
import socket
import xml.etree.ElementTree as ET
from datetime import datetime
from html.parser import HTMLParser
from importlib.metadata import metadata, version
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import matplotlib as mpl
import openpyxl
import plotly.graph_objects as go
import plotly.io as pio
import pypdfium2 as pdfium
import xlsxwriter
from matplotlib.figure import Figure
from matplotlib.font_manager import findfont
from matplotlib.ft2font import FT2Font
from PIL import Image, ImageStat
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

OUT = Path(".runtime/ui1/output")
TITLE = "Проверка экспорта"
LABELS = ["Первый", "Второй", "Третий"]
VALUES = [8, 12, 5]
TEAL = "#0F766E"
ALT = "#4F46E5"


def static_charts():
    """Render a vector PDF and two image formats with bundled DejaVu Sans."""
    with mpl.rc_context(
        {
            "font.family": "DejaVu Sans",
            "pdf.fonttype": 42,
            "svg.fonttype": "path",
            "svg.hashsalt": "ui1",
        }
    ):
        fig = Figure(figsize=(7, 4), layout="constrained")
        ax = fig.subplots()
        ax.set_title(TITLE, loc="left", fontsize=18, pad=18)
        ax.set_ylabel("Значение")
        ax.set_ylim(0, 15)
        ax.spines[["right", "top"]].set_visible(False)
        bars = ax.bar(LABELS, VALUES, width=0.56, color=[TEAL, ALT, TEAL])
        ax.bar_label(bars, padding=4)
        fig.savefig(OUT / "sample.pdf", metadata={"CreationDate": None})
        fig.savefig(OUT / "sample.png", dpi=160)
        fig.savefig(OUT / "sample.svg", metadata={"Date": None})

    (page,) = PdfReader(OUT / "sample.pdf").pages
    text = page.extract_text()
    assert all(t in text for t in (TITLE, "Значение", *LABELS))
    fonts = page["/Resources"]["/Font"].get_object()
    for ref in fonts.values():
        font = ref.get_object()["/DescendantFonts"][0].get_object()
        assert font["/FontDescriptor"]["/FontFile2"].get_data()
    assert fonts

    with pdfium.PdfDocument(str(OUT / "sample.pdf")) as doc:
        raster = doc[0].render(scale=2).to_pil()
        assert ImageStat.Stat(raster.convert("L")).stddev[0] > 10
        raster.save(OUT / "pdf-preview.png")
    with Image.open(OUT / "sample.png") as png:
        assert png.format == "PNG" and png.size == (1120, 640)
        assert ImageStat.Stat(png.convert("L")).stddev[0] > 10

    root = ET.parse(OUT / "sample.svg").getroot()
    assert root.tag.endswith("}svg") and root.findall(".//{*}path")
    assert not root.findall(".//{*}image")
    ids = {e.get("id") for e in root.iter() if e.get("id")}
    targets = [u.attrib["{http://www.w3.org/1999/xlink}href"] for u in root.findall(".//{*}use")]
    assert all(ref.startswith("#") and ref[1:] in ids for ref in targets)
    # Matplotlib 3.11 names paths by font glyph index, not Unicode code point.
    font = FT2Font(findfont("DejaVu Sans"))
    for char in set(TITLE + "Значение" + "".join(LABELS)) - {" "}:
        glyph = font.get_char_index(ord(char))
        assert glyph and f"#DejaVuSans-{glyph:x}" in targets, char
    return {
        "pdf": "embedded TrueType, Cyrillic extracted, PDFium rendered",
        "png": "1120x640, nonblank",
        "svg": "vector paths, local Cyrillic glyphs",
    }


def spreadsheet():
    """Check types, safety of literal strings and workbook layout with a separate reader."""
    path = OUT / "sample.xlsx"
    with xlsxwriter.Workbook(
        path, {"strings_to_formulas": False, "strings_to_urls": False}
    ) as book:
        book.set_properties({"created": datetime(2026, 12, 15)})
        sheet = book.add_worksheet("Итоги")
        head = book.add_format({"bold": True, "bg_color": TEAL, "font_color": "white"})
        sheet.set_column(0, 2, 20)
        sheet.write_row(0, 0, ["Код", "Название", "Значение"], head)
        for i, (name, value) in enumerate(zip(LABELS, VALUES, strict=True), 1):
            sheet.write_row(i, 0, [f"{i:04d}", name, value])
        sheet.freeze_panes(1, 0)
        sheet.autofilter("A1:C4")
        info = book.add_worksheet("Проверка")
        info.write_row(0, 0, ["=1+1", "https://example.invalid", 0.000123456789])
        info.set_column(0, 2, 26)
    with ZipFile(path) as archive:
        assert archive.testzip() is None
    reader = openpyxl.load_workbook(path, data_only=False)
    try:
        table, note = reader.worksheets
        assert reader.sheetnames == ["Итоги", "Проверка"]
        assert table.freeze_panes == "A2" and table.auto_filter.ref == "A1:C4"
        assert list(table.values)[1:] == [
            (f"{i:04d}", name, value)
            for i, (name, value) in enumerate(zip(LABELS, VALUES, strict=True), 1)
        ]
        assert note["A1"].data_type == "s" and note["A1"].value == "=1+1"
        assert not note["B1"].hyperlink and note["C1"].value == 0.000123456789
    finally:
        reader.close()
    return {"xlsx": "two sheets, Unicode, numeric precision, literal IDs and formula-like text"}


class LocalScripts(HTMLParser):
    def handle_starttag(self, tag, attrs):
        if tag == "script":
            assert "src" not in dict(attrs)


def interactive():
    """Check a standalone HTML bundle and the actual Streamlit chart payload."""
    fig = go.Figure(
        go.Scatter(
            x=LABELS,
            y=VALUES,
            mode="markers+lines",
            marker={"size": 14, "color": TEAL},
            name="Пример",
            hovertemplate="%{x} · %{y}<extra></extra>",
        )
    )
    fig.update_layout(title=TITLE, dragmode="zoom", yaxis_title="Значение")
    html = pio.to_html(
        fig,
        include_plotlyjs=True,
        full_html=True,
        div_id="ui1",
        config={"displayModeBar": True, "scrollZoom": True},
    )
    parser = LocalScripts()
    parser.feed(html)
    parser.close()
    assert "Plotly.newPlot" in html and TITLE in html
    (OUT / "sample.html").write_text(html, encoding="utf-8")
    demo = AppTest.from_string(
        "import streamlit as st\nimport plotly.io as pio\n"
        f"st.plotly_chart(pio.from_json({fig.to_json()!r}), key='chart', on_select='rerun')",
        default_timeout=30,
    ).run()
    assert not demo.exception and not demo.error
    (widget,) = demo.get("plotly_chart")
    payload = json.loads(widget.proto.spec)
    assert payload["layout"]["title"]["text"] == TITLE
    (trace,) = payload["data"]
    assert trace["x"] == LABELS and trace["y"] == VALUES and "%{y}" in trace["hovertemplate"]
    return {"plotly": "inline JavaScript, three data points and hover in Streamlit payload"}


def main():
    if not __debug__:
        raise RuntimeError("The export probe requires enabled assertions")
    OUT.mkdir(exist_ok=True, parents=True)
    evidence = OUT / "checks.json"
    evidence.unlink(missing_ok=True)
    pins = dict(
        re.findall(
            r"^([\w-]+)==([\w.]+)",
            Path("tests/ui1/requirements.txt").read_text(),
            flags=re.MULTILINE,
        )
    )
    assert pins and all(version(name) == pin for name, pin in pins.items())
    result = {
        "python": platform.python_version(),
        "base": {
            n: version(n) for n in ("matplotlib", "pillow", "streamlit", "packaging", "narwhals")
        },
        "overlay": {
            n: {
                "version": v,
                "license": metadata(n).get("License-Expression") or metadata(n).get("License"),
            }
            for n, v in pins.items()
        },
    }
    with patch.object(socket.socket, "connect", side_effect=AssertionError("network disabled")):
        result["checks"] = static_charts() | spreadsheet() | interactive()
    result["files"] = {
        file.name: {
            "bytes": file.stat().st_size,
            "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
        }
        for file in [OUT / f"sample.{ext}" for ext in ("pdf", "png", "svg", "xlsx", "html")]
    }
    evidence.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(evidence)


if __name__ == "__main__":
    main()
