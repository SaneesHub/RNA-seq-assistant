"""Read the actual bundles offline, including partial local runs and literal cells."""

import csv
import json
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from streamlit.testing.v1 import AppTest

from rnaseq_assistant.engine import Engine
from rnaseq_assistant.store import Store
from rnaseq_assistant.study import Request
from rnaseq_assistant.workflow import location, upload


@pytest.fixture(autouse=True)
def paths(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    monkeypatch.setenv("RNA_HOME", str(tmp_path))


def checked(raw):
    with ZipFile(BytesIO(raw)) as z:
        data = {name: z.read(name) for name in z.namelist()}
    sums = data.pop("SHA256SUMS").decode().splitlines()
    assert sums == [f"{sha256(b).hexdigest()}  {n}" for n, b in sorted(data.items())]
    assert all(not Path(k).is_absolute() and ".." not in Path(k).parts for k in data)
    return data


def test_pilot_bundle():
    from exports import build
    from findings import Findings
    from guide import Guide

    f = Findings.example()
    files = checked(build(f, Guide("ru"), "reproduce"))
    assert [s["step_id"] for s in json.loads(files["decisions.json"])] == ["s1", "s6"]
    assert [s["action"] for s in json.loads(files["plan.json"])] == list(f.actions)
    assert len(json.loads(files["sources.json"])["fastq_sha256"]) == 6
    assert "question" not in json.loads(files["parameters.json"])
    assert json.loads(files["versions.json"])["export"]["xlsxwriter"] == "3.3.6"
    assert files["report.ru.pdf"].startswith(b"%PDF-")
    html = files["report.ru.html"].decode()
    assert "5 из 6" in html and "https://pubmed.ncbi.nlm.nih.gov/25516281/" in html
    assert html.count('src="data:image/png;base64,') == 7 and "<script" not in html
    summary = json.loads(files["summary.json"])
    assert [x[1] for x in summary["metrics"]] == [32309, 19, 25507, 7, 12, 6, 6]
    for name in json.loads(files["figures/index.json"]):
        base = "figures/" + name
        assert files[base + ".png"].startswith(b"\x89PNG")
        assert base + ".png" in files["report.ru.md"].decode()
        assert ElementTree.fromstring(files[base + ".svg"]).tag.endswith("}svg")
    for name, count in (("de", 32309), ("selected", 19), ("GO", 499)):

        def rows(fmt, sep, name=name):
            return list(csv.reader(StringIO(files[f"tables/{name}.{fmt}"].decode()), delimiter=sep))

        values = rows("tsv", "\t")
        assert len(values) == count + 1 and values == rows("csv", ",")
        if name == "selected":
            assert {row[0] for row in values[1:]} == set(f.chosen.index)
    with ZipFile(BytesIO(files["tables/results.xlsx"])) as book:
        sheets = [n for n in book.namelist() if n.startswith("xl/worksheets/sheet")]
        assert len(sheets) == 9
        for name in sheets:
            sheet = book.read(name)
            assert b'state="frozen"' in sheet and b"<autoFilter" in sheet


def test_text_and_precision():
    from export_data import Sheet, data_files

    exact = "0.00000000012345678912345"
    sheet = Sheet(
        "de", "DE", ("gene_id", "q"), [(v, exact) for v in ("001", "=1+1", "'x", "@x")], {1}
    )
    files = data_files([sheet])
    lines = files["tables/de.tsv"].decode().splitlines()
    assert lines[1:] == [name + "\t" + exact for name in ("001", "'=1+1", "''x", "'@x")]
    with ZipFile(BytesIO(files["tables/results.xlsx"])) as book:
        text = book.read("xl/worksheets/sheet1.xml")
        assert b"<f>" not in text and b">001<" in text and b">=1+1<" in text
    with pytest.raises(ValueError, match="credential"):
        data_files([Sheet("test", "Test", ("sample",), [("token=hidden",)])])


@pytest.fixture
def partial(tmp_path):
    db = Store(tmp_path, "pilot")
    try:
        upload(db, "private.tsv", b"gene_id\tlogFC\n001\t2\n")
        e = Engine(db)
        q = Request(task="post_de", table="private.tsv", source="edgeR", contrast="B / A")
        r = e.resume(e.prepare(q.plan())["id"])
        assert r["state"] == "PARTIAL"
        yield db, r
    finally:
        db.db.close()


def test_partial_is_scoped(partial):
    from exports import build
    from findings import Findings
    from guide import Guide

    db, r = partial
    folder = location(db, r)
    (folder / "other.txt").write_text("do-not-copy")
    f = Findings.from_run(folder, r)
    g = Guide("en")
    files = checked(build(f, g, "reproduce", db, r))
    assert json.loads(files["summary.json"])["metrics"][1][1] is None
    assert "Partial report" in files["report.en.html"].decode()
    assert "figures/heat.png" not in files and "tables/selected.tsv" not in files
    assert "tables/de.tsv" in files and not json.loads(files["decisions.json"])
    assert not any(b"private.tsv" in b or b"do-not-copy" in b for b in files.values())
    assert Engine(db).status(r["id"]) == r
    for changes in ({"project": "other"}, {"version": -1}):
        with pytest.raises(ValueError, match="Stale"):
            build(f, g, "data", db, {**r, **changes})
    with pytest.raises(ValueError):
        build(f, g, "data")
    (folder / "de.tsv").write_text("gene_id\tlogFC\nWRONG\t2\n")
    files = checked(build(f, g, "data", db, r))
    assert "tables/de.tsv" not in files and b"missing or changed" in files["summary.json"]


def test_prepare_only_on_demand(partial):
    db, r = partial
    ui = AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=70).run()
    ui.radio(key="pilot-page").set_value("История").run()
    box = next(b for b in ui.selectbox if b.label == "Что сохранить в ZIP?")
    assert len(box.options) == 4
    box.select("Данные для анализа").run()

    def downloads():
        return [b for b in ui.get("download_button") if b.label.startswith("Скачать ZIP")]

    assert not downloads()
    next(b for b in ui.button if b.label == "Подготовить комплект").click().run()
    assert not ui.exception and len(downloads()) == 1
    next(b for b in ui.selectbox if b.label == "Что сохранить в ZIP?").select("Иллюстрации").run()
    assert not downloads()
    assert Engine(db).status(r["id"]) == r
