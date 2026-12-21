"""UI-5 uses a pinned example and small independent records, without a model."""

from pathlib import Path

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from rnaseq_assistant.doctor import digest
from rnaseq_assistant.study import Request


@pytest.fixture(autouse=True)
def paths(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    monkeypatch.setenv("RNA_HOME", str(tmp_path))


def test_pilot_measurements_and_plots():
    from figures import PLOTS
    from findings import Findings
    from guide import Guide

    f = Findings.example()
    assert f.groups == ("athb1-1", "WT")
    assert len(f.de) == 32309 and f.selected_count == 19 and f.rank_count == 25507
    assert f.directions == (7, 12)
    assert f.sensitivity == (5, 6)
    assert f.sources[0]["significant"] == 6 and f.sources[0]["tested_sets"] == 499
    assert set(f.chosen.index) == set((f.folder / "selected.txt").read_text().split())
    assert f.heat.shape == (19, 6)
    assert np.allclose(f.heat.mean(axis=1), 0)
    assert np.allclose(f.heat.std(axis=1), 1)
    original = f.expression.copy()
    scores, ratios = f.pca
    assert f.expression.equals(original)
    centered = original.values.T - original.values.T.mean(axis=0)
    reference = np.linalg.svd(centered, compute_uv=False) ** 2
    assert np.allclose(ratios, 100 * reference[:2] / reference.sum())
    assert scores.shape == (6, 2)
    assert len(PLOTS) == 7
    charts = {name: fn(f, Guide("ru"))[0] for name, fn in PLOTS.items()}
    assert all(chart and chart.to_json() for chart in charts.values())
    assert sum(len(s.x) for s in charts["volcano"].data) == len(f.usable)
    assert [len(s.x) for s in charts["pca"].data] == [3, 3]
    assert len(charts["dot"].data[0].x) == 6
    assert list(charts["qc"].data[0].x) == list(original.columns)
    assert sum(map(int, charts["counts"].data[0].text)) == len(f.de)
    assert len(charts["flow"].layout.annotations) == 5


def imported(tmp_path, table, selected=0):
    from findings import Findings

    q = Request(
        task="post_de",
        table="genes.tsv",
        source="edgeR",
        contrast="B / A",
        complete=True,
        method="ORA",
    )
    path = tmp_path / "de.tsv"
    path.write_text(table)
    return Findings(
        tmp_path,
        q,
        dict(
            genes=len(table.splitlines()) - 1,
            selected=selected,
            full=True,
            ranked=0,
            sha256=digest(path),
        ),
        {},
        {},
        {"partial": True},
    )


def test_zero_is_not_missing(tmp_path):
    from figures import PLOTS
    from guide import Guide
    from report_ui import limitations

    g = Guide("ru")
    f = imported(tmp_path, "gene_id\tlogFC\tFDR\n001\t2\t0.05\nX\t0.2\t0.04\n")
    assert f.selected_count == 0 and f.directions == (0, 0)
    assert list(f.de.index) == ["001", "X"]
    assert PLOTS["volcano"](f, g)[0] is not None
    assert not PLOTS["dot"](f, g)[0]
    assert any("не проверялись" in s for s in limitations(f, g))
    assert f.sensitivity is None
    partial = imported(tmp_path, "gene_id\tlogFC\n001\t3\n")
    assert partial.selected_count is None and partial.rank_count is None
    for name in ("counts", "qc", "heat", "pca", "dot", "volcano"):
        plot, message = PLOTS[name](partial, g)
        assert plot is None and message
    assert partial.groups == ("B", "A")


def test_ora_and_one_qc_collection(tmp_path):
    from figures import dot, qc
    from guide import Guide
    from report_ui import limitations

    g = Guide("en")
    f = imported(tmp_path, "gene_id\tlogFC\tFDR\nx\t1\t0.01\ny\t-2\t0.3\n", 1)
    f.enrichment = {
        "method": "ORA",
        "sources": [
            dict(
                database="GO",
                tested_sets=1,
                significant=0,
                top=[dict(term="GO:1 term", q=0.1, nes=None)],
            )
        ],
    }
    f.qc = {
        "comparison": False,
        "samples": [dict(sample="one", before={"flags": {"adapter_content": "warn"}}, after=None)],
    }
    assert f.directions == (1, 0)
    fig, why = dot(f, g)
    assert list(fig.data[0].x) == [0.1] and "ORA" in why and "NES" not in why
    assert len(qc(f, g)[0].data) == 1
    assert any("before/after" in msg for msg in limitations(f, g))
    assert not any("not tested" in msg for msg in limitations(f, g))


@pytest.mark.parametrize("names", ["a\tb\tb", "a\tb\twrong"])
def test_matrix_mismatch_and_changed_results(tmp_path, names):
    f = imported(tmp_path, "gene_id\tlogFC\tFDR\nx\t1\t0.01\n", 1)
    f.cap["rows"] = [(sample, "A", "unit") for sample in "abc"]
    (tmp_path / "expression.tsv").write_text(f"gene_id\t{names}\nx\t1\t2\t3\n")
    (tmp_path / "de.tsv").write_text("gene_id\tlogFC\tFDR\nx\t-1\t0.01\n")
    assert f.pca is None and f.heat is None and f.directions is None
    assert f.selected_count == 1


def test_lazy_example_sections(tmp_path):
    from report_ui import SECTIONS

    ui = AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=70).run()
    next(b for b in ui.button if b.label == "Открыть готовый отчёт").click().run()
    assert not ui.exception and not ui.error
    assert [tab.label for tab in ui.tabs] == [ru for ru, _ in SECTIONS]
    assert [m.value for m in ui.metric][:3] == ["32 309", "19", "25 507"]
    assert any("5 из 6" in w.value for w in ui.warning)
    assert len(ui.get("plotly_chart")) == 2
    assert not list(tmp_path.rglob("de.tsv"))


@pytest.mark.parametrize(
    "table,title",
    [
        ("gene_id\tlogFC\tFDR\nX\t2\t0.5\n", "Ни один ген"),
        ("gene_id\tlogFC\nX\t2\n", "Число отобранных генов неизвестно"),
    ],
)
def test_partial_history_with_or_without_selection(tmp_path, table, title):
    from rnaseq_assistant.engine import Engine
    from rnaseq_assistant.store import Store
    from rnaseq_assistant.workflow import upload

    db = Store(tmp_path, "pilot")
    try:
        upload(db, "edge.tsv", table.encode())
        e = Engine(db)
        q = Request(task="post_de", table="edge.tsv", source="edgeR", contrast="B / A")
        r = e.resume(e.prepare(q.plan())["id"])
        assert r["state"] == "PARTIAL"
        ui = AppTest.from_file(str(Path("scripts/app.py").resolve()), default_timeout=70).run()
        ui.radio(key="pilot-page").set_value("История").run()
        assert not ui.exception and not ui.error
        assert any(title in h.value for h in ui.subheader)
        assert any("Функции не проверялись" in w.value for w in ui.warning)
        assert any("Тепловая карта и PCA недоступны" in w.value for w in ui.warning)
        assert db.get(r["id"])["version"] == r["version"]
    finally:
        db.db.close()
