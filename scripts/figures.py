"""One source for thematic plots and the gallery. No chart changes a decision."""

from html import escape
from typing import Any

import numpy as np
import plotly.graph_objects as go
from findings import Findings
from guide import Guide

TEAL, ORANGE, GRAY, BLUE = "#008579", "#cb5629", "#8d9eb1", "#3676c4"

TITLES = {
    "counts": ("Отбор генов", "Gene selection"),
    "flow": ("Как проходило исследование", "Study progress"),
    "qc": ("Замечания по образцам", "QC flags by sample"),
    "pca": ("Сходство образцов · PCA", "Sample similarity · PCA"),
    "volcano": ("Различия между группами", "Differences between groups"),
    "heat": ("Насколько похожи образцы?", "How similar are the samples?"),
    "dot": ("Функции генов", "Gene sets"),
}


def counts(f: Findings, g: Guide) -> tuple[Any, str]:
    t = g.t
    if f.directions is None:
        return None, t(
            "Для направлений нужны проверенные эффекты и значимость.",
            "Verified effects and significance are required for direction.",
        )
    up, down = f.directions
    zero = len(f.chosen) - up - down
    labels = [
        t("Выше", "Higher"),
        t("Ниже", "Lower"),
        t("Вне отбора", "Outside selection"),
        t("Нет оценки", "Missing values"),
    ]
    values = [up, down, len(f.usable) - len(f.chosen), f.cap["genes"] - len(f.usable)]
    colors = [TEAL, ORANGE, BLUE, GRAY]
    if zero:
        labels.append(t("Без сдвига", "No change"))
        values.append(zero)
        colors.append(GRAY)
    fig = go.Figure(
        go.Bar(
            x=values,
            y=labels,
            orientation="h",
            marker_color=colors,
            text=values,
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{y} · %{x}<extra></extra>",
        )
    )
    fig.update_yaxes(autorange="reversed")
    fig.update_xaxes(title=t("Гены · шкала log(1 + n)", "Genes · log(1 + n) scale"))
    # Use log1p coordinates so measured zero remains visible alongside large categories.
    fig.data[0].x = np.log10(np.array(values) + 1).tolist()
    fig.data[0].hovertemplate = "%{y} · %{text}<extra></extra>"
    ticks = [0, 1, 10, 100, 1000, 10000, 100000, 1000000]
    ticks = [v for v in ticks if v <= max(values)]
    fig.update_xaxes(
        tickvals=np.log10(np.array(ticks) + 1).tolist(),
        ticktext=[str(v) for v in ticks],
        range=[0, max(1, np.log10(max(values) + 1) * 1.21)],
    )
    return fig, t(
        "Числа справа — количество генов. Шкала сжата, чтобы малые группы оставались видны. «Нет "
        "оценки» означает пропуск эффекта или значимости.",
        "Labels give actual counts on a compressed scale. Missing means effect or significance "
        "was absent.",
    )


def flow(f: Findings, g: Guide) -> tuple[Any, str]:
    t = g.t
    fig = go.Figure()

    def node(x: int, y: int, label: str, n: Any, color: str) -> None:
        fig.add_annotation(
            x=x,
            y=y,
            text=f"{label}<br><b>{n}</b>",
            showarrow=False,
            bgcolor=color,
            font=dict(size=13, color="white"),
            borderpad=8,
        )

    def line(x: int, y: int, end: int) -> None:
        fig.add_scatter(
            x=[x, end, end],
            y=[y, y, y - 1],
            mode="lines",
            line=dict(color=GRAY, width=2),
            hoverinfo="skip",
            showlegend=False,
        )

    if f.cap.get("rows"):
        line(1, 3, 1)
        node(1, 3, t("Образцы", "Samples"), len(f.cap["rows"]), "#36557c")
    line(1, 2, 0)
    line(1, 2, 2)
    node(1, 2, t("Строки DE", "DE rows"), f.cap["genes"], "#36557c")
    node(
        0,
        1,
        t("Отбор", "Selection"),
        f.selected_count if f.selected_count is not None else "—",
        "#00766d",
    )
    node(2, 1, t("Рейтинг", "Ranked"), f.rank_count if f.rank_count is not None else "—", "#4258a0")
    tested = sum(s["tested_sets"] for s in f.sources if not s.get("unavailable"))
    if tested:
        branch = 2 if f.method == "GSEA" else 0
        line(branch, 1, branch)
        node(
            branch,
            0,
            f.method,
            t("Наборы", "Sets") + " · " + str(tested),
            "#36557c",
        )
    fig.update_xaxes(range=[-1, 3], visible=False, fixedrange=True)
    fig.update_yaxes(
        range=[-0.55 if tested else 0.5, 3.55 if f.cap.get("rows") else 2.55],
        visible=False,
        fixedrange=True,
    )
    return fig, t(
        "Отбор по порогам и рейтинг строятся независимо из одной таблицы. Их размеры нельзя "
        "складывать. Прочерк означает отсутствие оценки.",
        "Selection and ranking use the same table independently. Do not add the counts. A dash "
        "means unavailable.",
    )


def qc(f: Findings, g: Guide) -> tuple[Any, str]:
    t = g.t
    fig = go.Figure()
    for stage, label, color in [
        ("before", t("До", "Before"), BLUE),
        ("after", t("После", "After"), TEAL),
    ]:
        rows = [s for s in f.qc.get("samples", []) if s.get(stage) and s[stage].get("flags")]
        if not rows:
            continue
        flags = [list(s[stage]["flags"].values()) for s in rows]
        numbers = [sum(v != "pass" for v in row) for row in flags]
        fig.add_bar(
            name=label,
            x=[escape(s["sample"]) for s in rows],
            y=numbers,
            marker_color=color,
            text=numbers,
            textposition="outside",
            cliponaxis=False,
            customdata=[[r.count("warn"), r.count("fail")] for r in flags],
            hovertemplate="%{x} · %{y}<br>WARN %{customdata[0]} · FAIL %{customdata[1]}"
            "<extra>%{fullData.name}</extra>",
        )
    if not fig.data:
        return None, t("Нет отчётов с оценками модулей QC.", "No module-level QC scores.")
    fig.update_yaxes(
        title=t("Модули с замечаниями", "Flagged modules"), rangemode="tozero", dtick=1
    )
    fig.update_xaxes(type="category")
    return fig, t(
        "Столбец объединяет предупреждения и ошибки модулей. Проверьте их причины до выводов о "
        "качестве образца.",
        "Each bar counts warnings and failures. Review the reasons before judging sample quality.",
    )


def pca(f: Findings, g: Guide) -> tuple[Any, str]:
    t = g.t
    if f.pca is None:
        return None, t(
            "Нужны матрица с сопоставленными группами, минимум три образца и две независимые оси "
            "разброса.",
            "Requires matched sample groups, at least three samples and two independent "
            "dimensions.",
        )
    points, percent = f.pca
    fig = go.Figure()
    positions = ["top center"] * len(points)
    for j in range(len(points)):
        dist = np.linalg.norm(points - points[j], axis=1)
        dist[j] = np.inf
        dx, dy = points[j] - points[dist.argmin()]
        positions[j] = ("top " if dy > 0 else "bottom ") + ("right" if dx > 0 else "left")
    for i, group in enumerate(dict.fromkeys(row[1] for row in f.cap["rows"])):
        ids = [j for j, row in enumerate(f.cap["rows"]) if row[1] == group]
        fig.add_scatter(
            x=points[ids, 0].tolist(),
            y=points[ids, 1].tolist(),
            mode="markers+text",
            text=[escape(f.cap["rows"][j][0]) for j in ids],
            textposition=[positions[j] for j in ids],
            name=escape(group),
            marker=dict(size=11, color=[TEAL, ORANGE][i % 2], symbol=["circle", "diamond"][i % 2]),
            hovertemplate="%{text}<br>PC1 %{x:.2f} · PC2 %{y:.2f}<extra>%{fullData.name}</extra>",
        )
    fig.update_xaxes(
        title=f"PC1 · {percent[0]:.1f}%",
        range=[points[:, 0].min() * 1.55, points[:, 0].max() * 1.55],
    )
    fig.update_yaxes(
        title=f"PC2 · {percent[1]:.1f}%",
        scaleanchor="x",
        scaleratio=1,
        range=[points[:, 1].min() * 1.5, points[:, 1].max() * 1.35],
    )
    return fig, t(
        "Точки рядом имеют похожие профили на этих двух осях. Проценты показывают долю разброса. "
        "Расстояние само по себе не доказывает различие групп.",
        "Nearby points have similar profiles on these two axes. Percentages show variance "
        "explained. Distance alone does not establish a group effect.",
    )


def volcano(f: Findings, g: Guide) -> tuple[Any, str]:
    t = g.t
    if f.chosen is None:
        return None, t(
            "Нужны пары log₂FC и скорректированного p. Проверьте таблицу и её целостность.",
            "Requires matched log₂FC and adjusted p values. Check the table and its integrity.",
        )
    fig = go.Figure()
    df = f.usable
    chosen = df.index.isin(f.chosen.index)
    for mask, label, color, shape in [
        (~chosen, t("Вне отбора", "Outside selection"), GRAY, "circle"),
        (chosen & (df.lfc < 0), t("Ниже", "Lower"), ORANGE, "triangle-down"),
        (chosen & (df.lfc > 0), t("Выше", "Higher"), TEAL, "triangle-up"),
        (chosen & (df.lfc == 0), t("Без сдвига", "No change"), BLUE, "diamond"),
    ]:
        rows = df[mask]
        if rows.empty:
            continue
        fig.add_trace(
            go.Scattergl(
                x=rows.lfc.tolist(),
                y=(-np.log10(rows.q.clip(lower=1e-300))).tolist(),
                mode="markers",
                name=label,
                text=[escape(k) for k in rows.index],
                customdata=rows.q.tolist(),
                marker=dict(
                    color=color,
                    size=4 if color == GRAY else 10,
                    opacity=0.45 if color == GRAY else 1,
                    symbol=shape,
                ),
                hovertemplate="%{text}<br>log₂FC %{x:.3f}<br>adj. p %{customdata:.3g}"
                "<extra>%{fullData.name}</extra>",
            )
        )
    for v in (-f.q.effect, f.q.effect):
        fig.add_vline(x=v, line_dash="dot", line_color=GRAY)
    fig.add_hline(y=-np.log10(f.q.alpha), line_dash="dot", line_color=GRAY)
    fig.update_xaxes(title=t("Ниже ← log₂FC → Выше", "Lower ← log₂FC → Higher"))
    fig.update_yaxes(title="−log₁₀ (adj. p)")
    case, control = f.groups
    direction = (
        t(
            f"Справа активность выше у {case}, слева — у {control}. ",
            f"Activity is higher in {case} on the right and in {control} on the left. ",
        )
        if case and control
        else t(
            "Группы не указаны. Знак показывает направление в исходной таблице. ",
            "Group names are missing. Direction follows the source table. ",
        )
    )
    return fig, direction + t(
        "Чем выше точка, тем меньше "
        "скорректированное p. Для отображения p ниже 10⁻³⁰⁰ ограничено снизу. Пунктир отмечает "
        "пороги.",
        "Higher points have "
        "smaller adjusted p. Values below 10⁻³⁰⁰ are clipped for display. Dotted lines show "
        "cutoffs.",
    )


def heat(f: Findings, g: Guide) -> tuple[Any, str]:
    t = g.t
    if f.heat is None:
        return None, t(
            "Нет сопоставимой матрицы с меняющимися значениями по образцам.",
            "No matching matrix with variation across samples.",
        )
    z = f.heat
    fig = go.Figure(
        go.Heatmap(
            z=z.values.tolist(),
            x=[escape(x) for x in z.columns],
            y=[escape(x) for x in z.index],
            colorscale="RdBu_r",
            zmin=-2,
            zmax=2,
            colorbar=dict(title="z", thickness=12),
            hovertemplate="%{y} · %{x}<br>z %{z:.2f}<extra></extra>",
        )
    )
    fig.update_yaxes(autorange="reversed", type="category")
    fig.update_xaxes(type="category", tickangle=-30)
    return fig, t(
        "Сравнивайте цвета внутри одной строки. Красный выше среднего по гену, синий ниже. "
        "Показано до 20 наиболее изменчивых строк, с приоритетом отобранных генов.",
        "Compare colors within each row. Red is above the gene mean, blue below. Up to 20 most "
        "variable rows, prioritizing selected genes.",
    )


def dot(f: Findings, g: Guide) -> tuple[Any, str]:
    t = g.t
    rows = [
        (s["database"], r)
        for s in f.sources
        if not s.get("unavailable")
        for r in s.get("top", [])
        if r.get("q") is not None and (f.method == "ORA" or r.get("nes") is not None)
    ]
    rows = sorted(rows, key=lambda pair: pair[1]["q"])[:12]
    if not rows:
        return None, t(
            "Нет наборов с оценками для точечного графика.", "No gene sets with scores to plot."
        )
    fig = go.Figure()
    for passed in (True, False):
        subset = [(i, db, r) for i, (db, r) in enumerate(rows) if (r["q"] < f.q.alpha) == passed]
        if not subset:
            continue
        fig.add_scatter(
            x=[r["nes"] if f.method == "GSEA" else r["q"] for _, _, r in subset],
            y=[i for i, _, _ in subset],
            text=[escape(db + " · " + r["term"]) for _, db, r in subset],
            customdata=[r["q"] for _, _, r in subset],
            mode="markers",
            marker=dict(
                size=13,
                color=TEAL if passed else GRAY,
                symbol="diamond" if passed else "circle-open",
            ),
            name=t("Прошли порог", "Passed") if passed else t("Вне порога", "Outside cutoff"),
            hovertemplate="%{text}<br>"
            + ("NES %{x:.2f}<br>FDR" if f.method == "GSEA" else "adj. p")
            + " %{customdata:.3g}<extra></extra>",
        )
    fig.update_yaxes(
        tickvals=list(range(len(rows))),
        ticktext=[escape(r["term"].split()[0][:16]) for _, r in rows],
        autorange="reversed",
    )
    fig.update_xaxes(title="NES" if f.method == "GSEA" else t("Скорректированное p", "Adjusted p"))
    if f.method == "GSEA":
        fig.add_vline(x=0, line_color=GRAY, line_dash="dot")
        return fig, t(
            "До 12 наборов с наименьшим FDR. Положительный NES указывает на верх рейтинга, "
            "отрицательный — на низ. Наведите на точку для названия.",
            "Up to 12 lowest FDR sets. Positive NES points to the top of the ranking, negative "
            "to the bottom. Hover for names.",
        )
    fig.add_vline(x=f.q.alpha, line_color=GRAY, line_dash="dot")
    return fig, t(
        "До 12 наборов ORA. Левее пунктира скорректированное p ниже порога. Ось не показывает "
        "направление активности.",
        "Up to 12 ORA sets. Left of the line, adjusted p is below the cutoff. The axis does not "
        "show direction.",
    )


PLOTS = {
    "counts": counts,
    "flow": flow,
    "qc": qc,
    "pca": pca,
    "volcano": volcano,
    "heat": heat,
    "dot": dot,
}
