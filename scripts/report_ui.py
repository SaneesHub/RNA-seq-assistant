"""Read-only, bilingual result tabs. The gallery shares all chart builders."""

import re

import streamlit as st
from figures import PLOTS, TITLES
from findings import Findings
from guide import Guide

SECTIONS = [
    ("Сводка", "Summary"),
    ("Качество", "Quality"),
    ("Гены", "Genes"),
    ("Функции", "Functions"),
    ("Графики", "Charts"),
    ("Методика", "Methods"),
    ("Источники", "Sources"),
]


def num(value: int | None) -> str:
    return "—" if value is None else f"{value:,}".replace(",", " ")


def chart(f: Findings, g: Guide, name: str, slot: str, dark: bool) -> None:
    st.subheader(g.label(TITLES, name), anchor=False)
    fig, why = PLOTS[name](f, g)
    if fig is None:
        st.info(why)
        return
    st.caption(why)
    ink, bg, grid = ("#edf5f8", "#172f3a", "#345664") if dark else ("#172b35", "#ffffff", "#dde7ec")
    height = {"flow": 360, "counts": 300, "heat": 540, "dot": 460, "volcano": 480}.get(name, 390)
    fig.update_layout(
        template="plotly_dark" if dark else "plotly_white",
        paper_bgcolor=bg,
        plot_bgcolor=bg,
        font=dict(color=ink, size=13),
        height=height,
        margin=dict(l=12, r=22, t=40, b=12),
        legend=dict(orientation="h", yanchor="top", y=-0.25, x=0),
        hoverlabel=dict(bgcolor=bg, font_color=ink),
    )
    fig.update_xaxes(gridcolor=grid, automargin=True, zerolinecolor=grid)
    fig.update_yaxes(gridcolor=grid, automargin=True, zerolinecolor=grid)
    st.plotly_chart(
        fig,
        key=slot + "-" + name,
        theme=None,
        width="stretch",
        on_select="rerun" if name in ("volcano", "pca", "dot") else "ignore",
        config={
            "displaylogo": False,
            "displayModeBar": "hover",
            "scrollZoom": False,
            "toImageButtonOptions": {"format": "png", "filename": name, "scale": 2},
        },
    )


def limitations(f: Findings, g: Guide) -> list[str]:
    t = g.t
    points = []
    if not f.cap.get("full"):
        points.append(
            t(
                "Импорт неполный. Результат относится только к переданным строкам.",
                "Incomplete import. Findings cover only supplied rows.",
            )
        )
    if f.de is None:
        points.append(
            t(
                "Исходная таблица недоступна или изменилась. Показаны сохранённые итоги.",
                "Original table missing or changed. Showing recorded totals.",
            )
        )
    elif f.directions is None:
        points.append(
            t(
                "Недостаточно проверенных данных для вывода о направлении изменений.",
                "Insufficient verified data to establish directions.",
            )
        )
    if not f.qc.get("samples"):
        points.append(
            t("В этом запуске нет отчётов о качестве образцов.", "No QC reports for this run.")
        )
    elif not f.qc.get("comparison"):
        points.append(
            t("Нет сопоставимых отчётов до и после обработки.", "No matched before/after reports.")
        )
    if f.qc.get("unmatched"):
        points.append(
            t(
                "Часть образцов есть только на одном этапе QC.",
                "Some samples occur in only one QC stage.",
            )
        )
    if f.qc.get("samples"):
        issues = sum(bool(row.get("outstanding")) for row in f.qc["samples"])
        if issues:
            points.append(
                t(
                    f"Образцов с замечаниями · {issues}. Проверьте раздел «Качество».",
                    f"Samples with QC flags · {issues}. Review Quality.",
                )
            )
    if f.expression is None:
        points.append(
            t(
                "Нет подходящей матрицы по образцам. Тепловая карта и PCA недоступны.",
                "No matching sample matrix. Heatmap and PCA unavailable.",
            )
        )
    elif f.pca is None:
        points.append(
            t(
                "Для PCA не хватает данных или проверенных групп образцов.",
                "PCA requires more data or verified sample groups.",
            )
        )
    if f.expression is not None and f.heat is None:
        points.append(
            t(
                "Для тепловой карты нет общих строк с меняющимися значениями.",
                "No shared variable rows for a heatmap.",
            )
        )
    if not f.sources:
        points.append(
            t(
                "Функции не проверялись. Это не результат с нулём значимых наборов.",
                "Gene sets were not tested. No zero-hit result can be inferred.",
            )
        )
    elif not f.enrichment.get("reactome_requested"):
        points.append(t("Reactome не проверялся.", "Reactome was not evaluated."))
    for source in f.sources:
        if source.get("unavailable") or not source.get("tested_sets"):
            points.append(
                source["database"]
                + t(" · Нет наборов, пригодных для проверки.", " · No testable sets.")
            )
    if f.sensitivity:
        retained, total = f.sensitivity
        points.append(
            t(
                f"Если поменять порядок равных оценок, порог проходят {retained} из {total} "
                "исходных наборов GO.",
                f"Reversing tied ranks kept {retained} of {total} original GO hits "
                "below the threshold.",
            )
        )
    elif f.method == "GSEA" and any(s["database"] == "GO" for s in f.sources):
        points.append(
            t(
                "Для этого запуска нет отдельной проверки порядка равных оценок.",
                "No separate tied-rank check is available for this run.",
            )
        )
    return points


def contrast(f: Findings, g: Guide) -> None:
    case, control = f.groups
    if case and control:
        st.text(
            g.t(
                f"Исследуемая группа · {case}    /    Контроль · {control}",
                f"Study group · {case}    /    Control · {control}",
            )
        )
    else:
        st.text(g.t("Заявленное сравнение · ", "Declared contrast · ") + f.q.contrast)


def counts(f: Findings, g: Guide) -> None:
    t = g.t
    n = f.selected_count
    if n is None:
        st.subheader(
            t("Число отобранных генов неизвестно", "Selection count unavailable"), anchor=False
        )
    elif n == 0:
        st.subheader(
            t("Ни один ген не прошёл заданные пороги", "No genes passed the cutoffs"), anchor=False
        )
        st.caption(
            t(
                "Это не доказывает отсутствие изменений.",
                "This does not establish that nothing changed.",
            )
        )
    else:
        suffix = (
            "генов"
            if 11 <= n % 100 <= 14
            else {1: "ген", 2: "гена", 3: "гена", 4: "гена"}.get(n % 10, "генов")
        )
        title = t(
            f"Результат отбора · {num(n)} {suffix}",
            f"{num(n)} genes selected" if n != 1 else "1 gene selected",
        )
        st.subheader(title, anchor=False)
    contrast(f, g)
    if f.directions is not None:
        up, down = f.directions
        st.write(
            t(
                "Активность генов в исследуемой группе относительно контроля\n\n"
                f"Выше · **{num(up)}**　 Ниже · **{num(down)}**",
                f"Higher in study group · **{num(up)}**　 Lower · **{num(down)}**",
            )
        )
    with st.container(horizontal=True):
        for label, value in [
            (t("Строк в таблице", "Rows in table"), f.cap.get("genes")),
            (t("Прошли отбор", "Selected genes"), n),
            (t("В рейтинге", "Ranked genes"), f.rank_count),
        ]:
            st.metric(label, num(value), border=True, width=185)
        if f.cap.get("rows"):
            st.metric(t("Образцы", "Samples"), len(f.cap["rows"]), border=True, width=185)
    if f.chosen is None:
        if n is not None:
            st.caption(
                t(
                    "Число взято из записи запуска. Повторить отбор по таблице нельзя.",
                    "Count from the run record. Selection cannot be verified from the table.",
                )
            )
        return
    st.caption(
        t("Для отбора по таблице нужны оба условия", "Table selection requires both criteria")
        + t(" · скорректированное p", " · adjusted p")
        + f" < {f.q.alpha:g} · |log₂FC| ≥ {f.q.effect:g}"
    )
    if f.q.effect == 1:
        st.caption(
            t(
                "Модуль log₂FC от 1 означает разницу минимум вдвое.",
                "Absolute log₂FC of at least 1 means a difference of at least twofold.",
            )
        )


def sets(f: Findings, g: Guide) -> None:
    t = g.t
    for s in f.sources:
        name = s["database"]
        if s.get("unavailable") or not s.get("tested_sets"):
            st.info(name + t(" · Нет пригодных наборов.", " · No usable gene sets."))
            continue
        label = "FDR" if f.method == "GSEA" else t("скорректированное p", "adjusted p")
        st.write(
            f"**{name} · {f.method}**　"
            + t("Наборы генов, прошедшие порог", "Gene sets passing the cutoff")
            + f" · **{num(s['significant'])} / {num(s['tested_sets'])}**　 {label} < {f.q.alpha:g}"
        )
        if not s["significant"]:
            st.caption(
                t(
                    "Проверка выполнена. Ни один набор не прошёл порог.",
                    "Testing completed. No sets passed the threshold.",
                )
            )


def methodology(f: Findings, g: Guide) -> None:
    t = g.t
    contrast(f, g)
    st.write(t("Исходные данные", "Input") + " · " + f.q.source)
    if f.cap.get("design"):
        designs = {
            "paired": t("Парные группы", "Paired groups"),
            "independent": t("Независимые группы", "Independent groups"),
        }
        st.text(t("Дизайн", "Design") + " · " + designs.get(f.cap["design"], str(f.cap["design"])))
    if f.cap.get("rows"):
        st.table(
            [
                dict(
                    zip(
                        [t("Образец", "Sample"), t("Группа", "Group"), t("Участник", "Subject")],
                        row,
                        strict=True,
                    )
                )
                for row in f.cap["rows"]
            ]
        )
    if f.method == "GSEA":
        st.write(
            t(
                "GSEA проверяет, смещены ли гены набора к одному краю рейтинга. Порог отбора "
                "отдельных генов этот рейтинг не ограничивает.",
                "GSEA tests whether a set clusters near one end of the ranking, independently of "
                "individual gene selection.",
            )
        )
        st.text(
            t("Перестановки", "Permutations")
            + f" · {f.enrichment.get('permutations', '—')}    "
            + t("Зерно", "Seed")
            + f" · {f.enrichment.get('seed', '—')}"
        )
    elif f.method == "ORA":
        st.write(
            t(
                "ORA сопоставляет частоту функций среди отобранных генов и в проверенном фоне.",
                "ORA compares gene set representation in the selected list and tested background.",
            )
        )
        st.text(t("Генов в фоне", "Background genes") + " · " + num(f.cap.get("background")))
    else:
        st.info(
            t(
                "Анализ функций пропущен. Для GSEA нужен полный рейтинг, для ORA — отбор и "
                "подходящий фон.",
                "Gene set testing skipped. GSEA requires a full ranking, ORA a selection and a "
                "matching background.",
            )
        )
    if f.actions:
        with st.expander(t("Выполненные шаги", "Completed steps")):
            for index, action in enumerate(f.actions, 1):
                st.text(f"{index}. " + g.action(action, f.q.model_dump()))
    if f.pca is not None:
        st.write(
            t(
                "PCA использует преобразованную матрицу экспрессии до отбора. Для каждого гена "
                "вычтено среднее по образцам, масштаб не изменён. Использованы строки без "
                "пропусков.",
                "PCA uses transformed expression before selection, centering each complete gene "
                "row without scaling.",
            )
        )
    st.caption(
        t(
            "Выделение точек и изменение масштаба не меняют параметры или результаты.",
            "Selecting points and zooming do not change settings or results.",
        )
    )


def sources(f: Findings, g: Guide) -> None:
    t = g.t
    if f.q.task == "study":
        st.link_button(
            "GSE66666 · GEO", "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE66666"
        )
    for s in f.sources:
        meta = s.get("provenance", {})
        st.subheader(s["database"], anchor=False)
        if "annotated" in s:
            st.text(
                t("С аннотациями", "Annotated") + f" · {s['annotated']} / {s.get('genes', '—')}"
            )
        for key, label in [
            ("credit", t("Автор", "Credit")),
            ("version", t("Версия", "Version")),
            ("retrieved", t("Получено", "Retrieved")),
            ("license", t("Лицензия", "License")),
            ("terms", t("Условия", "Terms")),
            ("doi", "DOI"),
        ]:
            if meta.get(key):
                st.text(label + " · " + str(meta[key]))
    st.subheader("PubMed", anchor=False)
    st.caption(
        t(
            "Статьи описывают методы и контекст опыта. Они не подтверждают выводы именно этого "
            "запуска. Биологическая интерпретация требует экспертной проверки.",
            "Articles describe methods and study context. They do not validate this run. "
            "Biological interpretation requires expert review.",
        )
    )
    try:
        text = f.local(f"report.{g.lang}.md").read_text()
    except (OSError, ValueError):
        text = ""
    refs = re.findall(
        r"\[([^\]\n]+) · PMID (\d+)\]\(https://pubmed\.ncbi\.nlm\.nih\.gov/\2/\)", text
    )
    for title, pmid in dict.fromkeys(refs):
        st.link_button(f"{title} · PMID {pmid}", f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/")
    if not refs:
        st.info(
            t(
                "В этом отчёте нет проверяемых ссылок PubMed.",
                "No verifiable PubMed links in this report.",
            )
        )


def show(f: Findings, g: Guide, key: str, dark: bool) -> None:
    t = g.t
    labels = [t(*pair) for pair in SECTIONS]
    tabs = st.tabs(labels, key=key + "-results-" + g.lang, on_change="rerun")
    active = next((i for i, tab in enumerate(tabs) if tab.open), 0)

    def plot(name: str) -> None:
        chart(f, g, name, key + str(active), dark)

    with tabs[active]:
        if active == 0:
            counts(f, g)
            sets(f, g)
            points = limitations(f, g)
            if points:
                st.warning(
                    "**"
                    + t("Что важно учесть", "Limitations")
                    + "**\n\n"
                    + "\n\n".join("• " + p for p in points)
                )
            if f.heat is not None:
                st.subheader(
                    t("Насколько похожи образцы?", "How similar are the samples?"), anchor=False
                )
                st.caption(
                    t(
                        "Во вкладке «Качество» проверьте общую картину, в «Генах» сравните "
                        "отдельные строки тепловой карты.",
                        "Review overall patterns under Quality and individual heatmap rows under "
                        "Genes.",
                    )
                )
            plot("counts")
            plot("flow")
        elif active == 1:
            if f.qc.get("samples"):
                if not f.qc.get("comparison"):
                    st.info(
                        t(
                            "Нет сопоставимого второго комплекта отчётов.",
                            "No matching second report collection.",
                        )
                    )
                plot("qc")
                with st.expander(t("Показатели по образцам", "Per-sample metrics")):
                    g.quality(f.qc)
            else:
                st.info(t("В этом запуске нет отчётов QC.", "No QC reports for this run."))
            plot("pca")
        elif active == 2:
            contrast(f, g)
            plot("volcano")
            plot("heat")
            if f.chosen is not None and not f.chosen.empty:
                st.subheader(t("Отобранные гены", "Selected genes"), anchor=False)
                st.dataframe(f.chosen.rename(columns={"lfc": "log₂FC", "q": "adj. p"}))
        elif active == 3:
            sets(f, g)
            plot("dot")
            for s in f.sources:
                if s.get("top"):
                    st.text(s["database"] + " · " + t("Первые наборы", "Leading sets"))
                    st.dataframe(
                        [
                            {
                                t("Название", "Name"): r["term"],
                                "FDR" if f.method == "GSEA" else "adj. p": r["q"],
                                **({"NES": r["nes"]} if f.method == "GSEA" else {}),
                            }
                            for r in s["top"]
                        ],
                        hide_index=True,
                    )
        elif active == 4:
            name = st.selectbox(
                t("Выберите рисунок", "Choose a chart"),
                list(PLOTS),
                format_func=lambda k: g.label(TITLES, k),
                key=key + "-gallery",
            )
            st.caption(
                t(
                    "Наведите на рисунок, чтобы увеличить его, сбросить масштаб или сохранить "
                    "PNG. Выделение временное.",
                    "Hover over the chart to enlarge it, reset the view or save a PNG. Selection "
                    "is temporary.",
                )
            )
            if name in ("counts", "volcano", "heat", "dot"):
                contrast(f, g)
            plot(name)
        elif active == 5:
            methodology(f, g)
        else:
            sources(f, g)
