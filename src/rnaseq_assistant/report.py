"""Two local report formats with shared values and deterministic figures."""

import html
import re
from pathlib import Path
from typing import Any

from .policy import Data
from .statistics import load_table, selection
from .study import Request

INK = "#142f46"
TEAL = "#007e79"
ORANGE = "#bb4d26"


def plots(folder: Path, q: Request, df: Any) -> list[str]:
    """Plot all usable effects and the most variable transformed expression rows."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import pandas as pd

    plt.rcParams.update(
        {
            "font.size": 10,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.labelcolor": INK,
            "text.color": INK,
        }
    )
    figures = []
    if {"q", "lfc"} <= set(df.columns):
        usable = df.dropna(subset=["q", "lfc"])
        if not usable.empty:
            fig, ax = plt.subplots(figsize=(8, 5), layout="constrained")
            y = -np.log10(usable.q.clip(lower=1e-300))
            mask = (usable.q < q.alpha) & (usable.lfc.abs() >= q.effect)
            ax.scatter(usable.lfc[~mask], y[~mask], s=5, color="#9baebd", alpha=0.4, linewidths=0)
            for positive, color in [(True, TEAL), (False, ORANGE)]:
                keep = mask & ((usable.lfc > 0) == positive)
                ax.scatter(usable.lfc[keep], y[keep], s=24, c=color, linewidths=0)
            for x in (-q.effect, q.effect):
                ax.axvline(x, color=INK, lw=0.7, ls="--")
            ax.axhline(-np.log10(q.alpha), color=INK, lw=0.7, ls="--")
            for gene, row in usable[mask].nsmallest(3, "q").iterrows():
                ax.annotate(
                    str(gene)[:26],
                    (row.lfc, y[gene]),
                    xytext=(0, 7),
                    textcoords="offset points",
                    ha="center",
                    fontsize=8,
                )
            ceiling = float(y.max())
            if ceiling > 25:
                ax.set_yscale("symlog", linthresh=3)
                ax.set_yticks(
                    [v for v in [0, 1, 2, 3, 5, 10, 20, 50, 100, 200, 300] if v <= ceiling]
                )
                ax.yaxis.set_major_formatter("{x:g}")
                ax.set_ylim(-0.15, ceiling * 1.6)
            else:
                ax.set_ylim(-0.05, max(2, ceiling * 1.25, float(-np.log10(q.alpha)) * 1.15))
            ax.margins(x=0.13)
            ax.grid(axis="y", alpha=0.13)
            ax.set_axisbelow(True)
            ax.set(xlabel="log₂ fold change", ylabel="−log₁₀ adjusted p")
            fig.savefig(folder / "volcano.png", dpi=160)
            plt.close(fig)
            figures.append("volcano")
    if (folder / "expression.tsv").is_file():
        expr = pd.read_table(folder / "expression.tsv", index_col=0)
        if expr.index.is_unique and expr.shape[1] >= 2:
            expr = expr.reindex(df.index).apply(pd.to_numeric, errors="coerce").dropna()
            preference = expr.index.intersection(selection(df, q))
            if len(preference):
                expr = expr.loc[preference]
            sd = expr.std(axis=1)
            expr = expr.loc[sd[sd > 0].nlargest(20).index]
            if not expr.empty:
                z = expr.sub(expr.mean(axis=1), axis=0).div(expr.std(axis=1), axis=0)
                fig, ax = plt.subplots(
                    figsize=(7, max(4, len(z) * 0.29 + 1.6)), layout="constrained"
                )
                im = ax.imshow(z, aspect="auto", cmap="RdBu_r", vmin=-2, vmax=2)
                ax.set_xticks(range(len(z.columns)), z.columns, rotation=35, ha="right")
                ax.set_yticks(range(len(z)), z.index, fontsize=9)
                fig.colorbar(im, ax=ax, label="Row z-score", shrink=0.75)
                fig.savefig(folder / "heatmap.png", dpi=160)
                plt.close(fig)
                figures.append("heatmap")
    return figures


def safe(s: str) -> str:
    return re.sub(r"([\\\[\]<>*_\x60#])", r"\\\1", s.replace("\n", " "))


def render(folder: Path, q: Request, outputs: Data) -> Data:
    """Render a bilingual, offline-readable evidence summary even when a method is unavailable."""
    cap = outputs.get("de.compute") or outputs["de.import"]
    enrichment = outputs["enrichment.run"]
    df = load_table(folder / "de.tsv", q.source if q.task == "post_de" else "DESeq2")
    figures = plots(folder, q, df)
    partial = (
        len(figures) != 2
        or not cap["full"]
        or enrichment.get("skipped", False)
        or any("unavailable" in s for s in enrichment["sources"])
    )
    qc = outputs.get("qc.review", {}).get("samples", [])
    for locale in ("ru", "en"):

        def t(ru: str, en: str, locale: str = locale) -> str:
            return ru if locale == "ru" else en

        title = t("Экспрессия генов", "Gene expression")
        subject = "GSE66666" if q.task == "study" else "RNA-seq"
        md = [f"# {subject} · {title}"]
        body = [
            f"<header>{subject} &nbsp; / &nbsp; RNA-SEQ &nbsp; · &nbsp; {locale.upper()}</header>",
            f"<h1>{title}</h1>",
        ]

        def paragraph(
            text: str, heading: bool = False, md: list[str] = md, body: list[str] = body
        ) -> None:
            md.append(("## " if heading else "") + safe(text))
            tag = "h2" if heading else "p"
            body.append(f"<{tag}>{html.escape(text)}</{tag}>")

        paragraph(q.question)
        paragraph(t("Сравнение", "Contrast") + " • " + q.contrast)
        if partial:
            paragraph(
                t(
                    "Неполный отчёт. Ниже указаны ограничения.",
                    "Partial report. See limitations below.",
                )
            )
        labels = [
            (cap["genes"], t("строк DE", "DE rows")),
            (cap["selected"], t("отобрано", "selected")),
            (cap["ranked"], t("со статистикой", "ranked")),
        ]
        body.append(
            "<section>"
            + "".join(f"<div><b>{n:,}</b>{label}</div>" for n, label in labels)
            + "</section>"
        )
        md.append(" · ".join(f"{n} {label}" for n, label in labels))
        paragraph(
            t("Порог отбора", "Selection rule")
            + f" · adjusted p < {q.alpha} · |log₂FC| ≥ {q.effect:g}"
        )
        if q.task == "study":
            paragraph(
                t(
                    "Проверены шесть образцов пилота."
                    if not q.approved_ids
                    else "Состав изменён по решению пользователя.",
                    "Six pilot samples verified."
                    if not q.approved_ids
                    else "Cohort revised by the user.",
                )
            )
            paragraph("Salmon · DESeq2 · " + t("независимые группы", "independent groups"))
        if not cap["full"]:
            paragraph(
                t(
                    "Входная таблица уже отфильтрована. Выводы ограничены "
                    "представленными строками.",
                    "Input is prefiltered. Only supplied rows are described.",
                )
            )
        if not cap["selected"]:
            paragraph(
                t(
                    "Нет отобранных генов или недоступны поля отбора.",
                    "No selected genes or missing selection fields.",
                )
            )
        if qc:
            paragraph(t("Контроль качества", "Quality review"), True)
            for row in qc:
                badges = ", ".join(f"{k} ({v})" for k, v in row["outstanding"].items()) or "OK"
                paragraph(f"{row['sample']} · Δ {row['reads_delta']} · {badges}")
            paragraph(
                t(
                    "Δ показывает изменение числа прочтений. QC никого не исключал.",
                    "Δ shows read-count change. QC excluded no samples.",
                )
            )
            if all("per_base_sequence_content" in row["outstanding"] for row in qc):
                paragraph(
                    t(
                        "Смещение нуклеотидного состава сохраняется у всех образцов. "
                        "Проверьте протокол подготовки библиотек и "
                        "сходство профилей между группами.",
                        "All samples retain a base composition flag. "
                        "Check library preparation and compare profiles between groups.",
                    )
                )
        for key, caption in [
            ("volcano", t("Вулканический график", "Volcano plot")),
            ("heatmap", t("Экспрессия по образцам", "Expression by sample")),
        ]:
            paragraph(caption, True)
            if key in figures:
                body.append(f'<img src="{key}.png" alt="{caption}">')
                md.append(f"![{caption}]({key}.png)")
                if key == "volcano":
                    paragraph(
                        t(
                            "Зелёные точки показывают рост экспрессии, оранжевые — снижение. "
                            "При больших значениях шкала Y логарифмическая выше 3.",
                            "Teal marks increases and orange marks decreases. "
                            "For large values the Y axis is logarithmic above 3.",
                        )
                    )
                if key == "heatmap":
                    paragraph(
                        t(
                            "До 20 наиболее изменчивых отобранных генов. При пустом "
                            "отборе показаны наиболее изменчивые доступные гены. "
                            "Цвета нормированы по строкам.",
                            "Up to 20 variable selected genes, falling back to variable "
                            "genes when selection is empty. Colors are row-standardized.",
                        )
                    )
            else:
                paragraph(
                    t("Нет совместимых данных для графика.", "No compatible data for this figure.")
                )
        paragraph(t("Обогащение функций", "Functional enrichment"), True)
        if enrichment.get("skipped"):
            paragraph(
                t(
                    "Нет подходящего фона и отбора или полного рейтинга со знаком.",
                    "Missing selection with tested background or complete signed ranking.",
                )
            )
        for source in enrichment["sources"]:
            meta = source["provenance"]
            paragraph(
                f"{source['database']} · {q.method} · "
                + t("покрытие", "coverage")
                + f" {source['annotated']}/{source['genes']} · "
                + t("значимых наборов", "significant sets")
                + f" {source['significant']}/{source['tested_sets']} · FDR < {q.alpha}"
            )
            if "unavailable" in source:
                paragraph(
                    t(
                        "Нет подходящих наборов после сопоставления идентификаторов.",
                        "No eligible sets after ID mapping.",
                    )
                )
            elif not source["significant"]:
                paragraph(
                    t(
                        "Значимых функций не найдено. Ниже приведены лидеры рейтинга.",
                        "No significant terms. Top-ranked results follow.",
                    )
                )
            if q.method == "GSEA":
                ties = df["rank"].dropna().duplicated().mean() * 100
                paragraph(
                    t(
                        f"Перестановки {q.permutations}, зерно {q.seed}. Повторяющиеся "
                        f"ранги {ties:.2f}%. При равенстве использован порядок ID. "
                        "Пограничные результаты могут меняться.",
                        f"{q.permutations} permutations, seed {q.seed}. Tied ranks "
                        f"{ties:.2f}%. Ties ordered by ID. Borderline findings may vary.",
                    )
                )
            for check in source.get("sensitivity", []):
                paragraph(
                    t(
                        "При обратном порядке равных рангов порог пересекает ",
                        "Reversing the order of tied ranks changes significance for ",
                    )
                    + check["term"]
                    + f" · FDR {check['main']:.4g} → {check['reverse']:.4g}"
                )
            for item in source["top"]:
                paragraph(
                    item["term"]
                    + f" · FDR {item['q']:.4g}"
                    + (f" · NES {item['nes']:.3f}" if item["nes"] is not None else "")
                )
            if source["top"] and source["significant"]:
                lead = source["top"][0]
                direction = (
                    q.contrast.split(" / ")[0 if lead["nes"] > 0 else -1] if lead["nes"] else ""
                )
                paragraph(
                    t("Среди ведущих функций", "A leading term")
                    + " — "
                    + lead["term"]
                    + (
                        t(
                            ". Гены функции смещены к стороне ",
                            ". Its genes are concentrated toward ",
                        )
                        + direction
                        if direction
                        else ""
                    )
                    + t(
                        ". Ассоциация не доказывает причинную связь.",
                        ". Association does not establish causality.",
                    )
                )
            paragraph(
                f"{meta['credit']} · {meta['version']} · {meta['retrieved']} · "
                f"{meta['license']} · {meta['terms']}"
            )
            if source["database"] == "GO":
                paragraph(
                    t(
                        "Прямые аннотации биологических процессов GO, 15–500 генов.",
                        "Direct GO biological process annotations, 15–500 genes.",
                    )
                    + " DOI "
                    + meta["doi"]
                )
        if not q.reactome:
            paragraph(
                t(
                    "Reactome не оценивался. Совместимый набор аннотаций не предоставлен.",
                    "Reactome was not evaluated. No compatible annotations supplied.",
                )
            )
        paragraph(t("Источники и ограничения", "References and limitations"), True)
        refs = {"36866529": "Gene Ontology"}
        if q.task == "study":
            refs["25865500"] = t("AtHB1 и удлинение гипокотиля", "AtHB1 and hypocotyl elongation")
        if q.source == "DESeq2":
            refs["25516281"] = "DESeq2"
        if q.method == "GSEA" and enrichment["sources"]:
            refs["16199517"] = "GSEA"
        for pmid, label in refs.items():
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
            md.append(f"[{label} · PMID {pmid}]({url})")
            body.append(f'<a href="{url}">{label} · PMID {pmid}</a>')
        paragraph(
            t(
                "Публикации дают контекст исследования и методов. Для биологических "
                "выводов требуется экспертная проверка.",
                "References provide study and method context. Biological conclusions "
                "require expert review.",
            )
        )
        (folder / f"report.{locale}.md").write_text("\n\n".join(md) + "\n")
        (folder / f"report.{locale}.html").write_text(
            f'<!doctype html><html lang="{locale}"><meta charset="utf-8"><meta '
            f'name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>'
            + """<style>body{margin:0 auto;padding:5vw;max-width:860px;color:#142f46;
            font:16px/1.6 system-ui;background:#fcfcfa}header{color:#007e79;font-weight:700}
            h1{font-size:clamp(2rem,6vw,4rem);line-height:1.04;letter-spacing:-.04em}
            h2{margin-top:42px;border-top:1px solid #b1c8cc;padding-top:12px}
            section{display:flex;flex-wrap:wrap;gap:2rem;color:white;padding:2rem;background:#14384e}
            b{display:block;font-size:2rem}img{width:100%;height:auto}a{display:inline-block;
            margin-right:12px;color:#00716b}p{overflow-wrap:anywhere}</style><main>"""
            + "\n".join(body)
            + "</main></html>"
        )
    return {
        "partial": bool(partial),
        "figures": figures,
        "directory": str(folder),
        "reports": [f"report.{lang}.{ext}" for lang in ("ru", "en") for ext in ("html", "md")],
    }
