"""BioTech presentation, local diagnostics and read-only study catalogue."""

import http.client
import json
import os
from base64 import b64encode
from collections.abc import Callable
from datetime import datetime
from functools import cache
from html import escape
from pathlib import Path

import streamlit as st
from guide import STATES, Guide

from rnaseq_assistant.knowledge import local
from rnaseq_assistant.policy import Data
from rnaseq_assistant.store import Store
from rnaseq_assistant.study import PILOT

BASE = Path(__file__).parent
DARK = """
:root {--bg:#0e2029;--panel:#172f3a;--ink:#edf5f8;--sub:#b4cad4;--line:#35535f;
 --teal:#6be1c8;--tint:#14493f;--ai:#c7c4ff;--ai-bg:#35346a;
 --blue:#aad3ff;--blue-bg:#1e426e;--amber:#ffd285;--amber-bg:#553915;
 --danger:#ffb1b8;--red-bg:#60212b;--green:#97ecc2;--green-bg:#114834;
 --warm:#ffc7a6;--warm-bg:#62301b;--focus:#80bfff;
 --banner:linear-gradient(112deg,#123b3e,#17474a 58%,#175957)}
"""
NAV = [
    "plus",
    "house",
    "library",
    "list-checks",
    "messages-square",
    "workflow",
    "chart-no-axes-column",
    "history",
    "book-open",
    "hard-drive",
    "settings",
    "circle-help",
]
TEMPLATES = {
    "example": (
        "sprout",
        "Учебный опыт",
        "Guided study",
        "Готовый отчёт Arabidopsis или повтор на шести образцах GSE66666.",
        "Read the Arabidopsis report or repeat the study with six GSE66666 samples.",
    ),
    "study": (
        "dna",
        "Полное исследование RNA-seq",
        "Full RNA-seq study",
        "От гипотезы до отчёта. Вычисления поддерживаются для GSE66666.",
        "From a hypothesis to a report. Processing is available for GSE66666.",
    ),
    "search": (
        "search",
        "Поиск научных данных",
        "Find public data",
        "Введите тему и организм для поиска в GEO или в локальной карточке.",
        "Enter a topic and organism to search GEO or the local record.",
    ),
    "qc": (
        "scan-line",
        "Проверка качества",
        "Quality review",
        "Загрузите FastQC или MultiQC. Сопоставьте замечания до и после обработки.",
        "Upload FastQC or MultiQC reports to compare issues before and after processing.",
    ),
    "fit": (
        "git-compare-arrows",
        "Сравнение двух групп",
        "Compare two groups",
        "Укажите группы по столбцам таблицы отсчётов. Можно задать пары.",
        "Assign groups to count matrix columns. Paired designs are supported.",
    ),
    "post_de": (
        "chart-column-big",
        "Интерпретация результатов",
        "Interpret results",
        "Укажите таблицу DESeq2 или edgeR и направление сравнения для отчёта.",
        "Provide a DESeq2 or edgeR table and contrast direction to build a report.",
    ),
    "incident": (
        "file-search",
        "Диагностика ошибок",
        "Diagnose errors",
        "Разберите обезличенный журнал программы. Автоматического перезапуска нет.",
        "Explain a redacted tool log. No automatic restart.",
    ),
    "repeat": (
        "rotate-ccw",
        "Повтор исследования",
        "Repeat a study",
        "Выберите запись из этого проекта. Новая попытка требует собственных решений.",
        "Pick a study in this project. A new attempt requires its own approvals.",
    ),
}
TAGS = {
    "READY": ("play", ""),
    "RUNNING": ("activity", "blue"),
    "WAITING": ("clock-3", "amber"),
    "PREVIEWED": ("file-text", "grey"),
    "PAUSED": ("pause", "grey"),
    "CANCELLED": ("circle-x", "grey"),
    "SUCCEEDED": ("circle-check", "good"),
    "PARTIAL": ("circle-alert", "warm"),
    "RECONCILING": ("triangle-alert", "warm"),
    "FAILED": ("circle-x", "bad"),
}


@cache
def icon(name: str) -> str:
    return (BASE / "lucide" / (name + ".svg")).read_text().split("-->")[-1].strip()


def url(svg: str) -> str:
    return "url(data:image/svg+xml;base64," + b64encode(svg.encode()).decode() + ")"


def styles(dark: bool) -> str:
    css = (BASE / "biotech.css").read_text().replace("DARK_RULE", DARK if dark else "")
    css = css.replace("BOTANY_ART", url((BASE / "arabidopsis.svg").read_text()))
    for i, name in enumerate(NAV):
        css += '\n[data-testid=stSidebar] [class*="-page"] '
        css += f'[data-testid=stRadioOption]:has(input[value="{i}"])::before'
        css += '{content:""; mask-image:' + url(icon(name)) + "}"
    for key, name in {
        "new-study": "plus",
        "open-report": "file-text",
        "repeat-study": "rotate-ccw",
        "-preview": "scan-line",
        "-start": "play",
        "-go": "arrow-right",
        "approve": "circle-check",
        "resume": "play",
        "reject": "circle-x",
    }.items():
        css += f'\n.stApp div[class*="st-key-"][class*="{key}"] button[kind]::before'
        css += '{content:"";mask-image:' + url(icon(name)) + "}"
    return css


def html(code: str) -> None:
    st.markdown(code, unsafe_allow_html=True)


def hint(label: str, body: str) -> None:
    html(
        f'<details class="hint"><summary>{icon("circle-help")}{escape(label)}</summary>'
        f"<div>{escape(body)}</div></details>"
    )


def badge(g: Guide, state: str) -> str:
    name, tone = TAGS.get(state, ("circle-help", "grey"))
    return (
        f'<span class="tag {tone or "bio-icon-ready"}">{icon(name)}'
        + escape(g.label(STATES, state))
        + "</span>"
    )


def name_of(db: Store, g: Guide, r: Data) -> str:
    return db.preference("title." + r["id"]) or g.title(r)


def catalogue(db: Store, g: Guide, history: list[Data], numbers: dict[str, int]) -> list[Data]:
    dates = {
        rid: json.loads(header)["at"]
        for rid, header in db.db.execute(
            "SELECT run,header FROM events JOIN runs ON runs.id=events.run "
            "WHERE events.seq=json_extract(runs.body,'$.seq')"
        )
    }
    rows = []
    for row in history:
        rid = row["id"]
        run = db.get(rid)
        q = run["plan"].get("study")
        if not q:
            continue
        task = q["task"]
        source = q.get("table") or q.get("log") or ", ".join(q["before"])
        size = None
        if task in ("study", "launch"):
            source = "GSE66666"
            size = len(q["approved_ids"]) or 6
        elif task == "search":
            source = "NCBI GEO" if q["live"] else "GSE66666"
        elif task == "fit":
            from rnaseq_assistant.workflow import inbox

            try:
                meta = json.loads(inbox(db, q["design_file"]).read_text())
                size = len(meta["samples"])
            except (OSError, ValueError, TypeError, KeyError):
                pass
        elif task == "qc" and run["outputs"]:
            size = len(run["outputs"][0].get("samples", [])) or None
        if size:
            source += g.t(f" · образцов {size}", f" · {size} samples")
        rows.append(
            row
            | dict(
                title=name_of(db, g, run),
                num=numbers[rid],
                date=dates.get(rid, ""),
                description=q["question"],
                source=source,
                task=task,
                total=len(run["plan"]["steps"]),
            )
        )
    return sorted(rows, key=lambda a: a["date"], reverse=True)


def library(
    db: Store, g: Guide, rows: list[Data], go: Callable[..., None], recent: bool = False
) -> None:
    t = g.t
    if not rows:
        with st.container(key="sheet-empty"):
            html(
                '<div class="bio"><span class="card-icon">'
                + icon("folder-open")
                + "</span>"
                + '<span class="card-title">'
                + t("Пока нет исследований", "No studies yet")
                + "</span></div>"
            )
            st.write(
                t(
                    "Выберите шаблон или начните учебный опыт. Здесь появятся сохранённые "
                    "планы и результаты.",
                    "Choose a template or start the guided study. Your saved plans and "
                    "results will appear here.",
                )
            )
            st.button(
                t("Выбрать шаблон", "Choose a template"), key="empty-go", on_click=go, args=(11,)
            )
        return
    if not recent:
        a, b, c = st.columns([1.2, 1.3, 1.5])
        term = (
            a.text_input(
                t("Поиск", "Search"),
                placeholder=t("Название, запрос или файл", "Name, question or file"),
                key=db.project + "-filter",
            )
            .strip()
            .casefold()
        )
        state = b.selectbox(
            t("Состояние", "Status"),
            ["", *STATES],
            format_func=lambda x: g.label(STATES, x) if x else t("Все", "All"),
        )
        order = c.selectbox(
            t("Сортировка", "Sort"),
            [
                t("Сначала новые", "Newest first"),
                t("Сначала старые", "Oldest first"),
                t("По названию", "By name"),
            ],
        )
        rows = [
            r
            for r in rows
            if (not state or state == r["state"])
            and term
            in " ".join(str(r[k]) for k in ("title", "description", "source", "num")).casefold()
        ]
        if order == t("Сначала старые", "Oldest first"):
            rows.reverse()
        elif order == t("По названию", "By name"):
            rows.sort(key=lambda r: r["title"].casefold())
        if not rows:
            st.info(
                t("Совпадений нет. Измените поиск или фильтр.", "No matches. Change your filters.")
            )
    for item in rows[:3] if recent else rows:
        rid = item["id"]
        with st.container(key="sheet-" + rid):
            html(
                f'<div class="card-head"><div class="card-title">№ {item["num"]} · '
                + escape(item["title"])
                + "</div>"
                + badge(g, item["state"])
                + "</div>"
                + '<div class="card-desc">'
                + escape(item["description"][:170])
                + "</div>"
            )
            date = (
                datetime.fromisoformat(item["date"]).strftime("%d.%m.%Y %H:%M UTC")
                if item["date"]
                else t("Нет даты", "No date")
            )
            st.caption(item["source"] + "  ·  " + date)
            total = item["total"]
            st.progress(
                item["cursor"] / total,
                text=t("Пройдено шагов", "Steps done") + f" · {item['cursor']} / {total}",
            )
            actions = {
                "WAITING": t("К вопросу", "Review decision"),
                "PREVIEWED": t("К плану", "View plan"),
                "SUCCEEDED": t("К результатам", "View results"),
                "READY": t("К выполнению", "Review next step"),
            }
            a, b = st.columns([3, 2])
            a.button(
                actions.get(item["state"], t("Открыть", "Open")),
                key=rid + "-go",
                on_click=go,
                args=(4, rid),
                width="stretch",
            )
            with b.popover(t("Ещё", "More"), width="stretch"):
                st.button(
                    t("Повторить исследование", "Repeat study"),
                    key=rid + "-copy",
                    on_click=go,
                    args=(12, rid),
                )
                title = st.text_input(
                    t("Название", "Name"), value=item["title"], max_chars=90, key=rid + "-name"
                )
                if st.button(
                    t("Сохранить", "Save"), key=rid + "-rename", disabled=not title.strip()
                ):
                    db.remember("title." + rid, title.strip())
                    st.rerun()


def dashboard(g: Guide, rows: list[Data], pending: int, stats: Data) -> None:
    t = g.t
    quota = stats["remaining_estimate"]
    with st.container(key="summary"):
        cards = []
        for label, value, name, tone in [
            (
                t("Исследования", "Studies"),
                str(sum(r["state"] != "PREVIEWED" for r in rows)),
                "layers",
                "",
            ),
            (
                t("Завершено", "Completed"),
                str(sum(r["state"] == "SUCCEEDED" for r in rows)),
                "circle-check",
                "good",
            ),
            (t("Ждут ответа", "Pending"), str(pending), "clock-3", "amber"),
            (
                t("Остаток квоты", "Quota left"),
                t("Нет данных", "Unknown")
                if quota is None
                else f"{max(0, quota) / 1e9:.1f} " + t("ГБ", "GB"),
                "hard-drive",
                "blue",
            ),
        ]:
            cards.append(
                f'<div class="stat"><div class="stat-icon {tone}">{icon(name)}</div>'
                + f"<div><span>{label}</span><strong>{value}</strong></div></div>"
            )
        html('<div class="stats-grid">' + "".join(cards) + "</div>")


def system_panel(g: Guide, stats: Data) -> None:
    t = g.t
    st.subheader(t("Состояние системы", "System status"))
    unknown = t("Не проверено", "Not checked")
    try:
        mem = {
            k: int(v.split()[0])
            for k, v in (
                line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines()
            )
        }
        total, free = mem["MemTotal"], mem["MemAvailable"]
        st.caption(t("Память WSL · занято", "WSL memory · used"))
        st.progress(
            1 - free / total,
            text=f"{(total - free) / 2**20:.1f} / {total / 2**20:.1f} " + t("ГиБ", "GiB"),
        )
    except (OSError, ValueError, KeyError, ZeroDivisionError):
        st.caption(t("Память WSL", "WSL memory") + " · " + unknown)
    used = stats["retained_estimate"]
    st.caption(t("Диск · общая квота", "Storage · shared quota"))
    if used is not None:
        st.progress(
            min(1.0, used / stats["quota_bytes"]),
            text=f"{used / 1e9:.1f} / {stats['quota_bytes'] / 1e9:g} " + t("ГБ", "GB"),
        )
    else:
        st.write(t("Нет данных", "No data"))
    docker = Path("/var/run/docker.sock")
    ollama = st.session_state.get("ollama-checked")
    checks = [
        (
            "Docker",
            t("Сокет доступен", "Socket available")
            if docker.is_socket() and os.access(docker, os.W_OK)
            else unknown,
        ),
        (
            "Nextflow",
            t("Установлен", "Installed") if os.access(PILOT / "bin/nextflow", os.X_OK) else unknown,
        ),
        (
            "Ollama",
            unknown
            if ollama is None
            else t("Доступна", "Available")
            if ollama
            else t("Нет ответа", "No response"),
        ),
    ]
    for name, value in checks:
        html(f'<div class="sysrow">{name}<span>{value}</span></div>')
    if st.button(t("Проверить Ollama", "Check Ollama"), key="ollama-check"):
        try:
            st.session_state["ollama-checked"] = bool(local("version").get("version"))
        except (OSError, ValueError, http.client.HTTPException):
            st.session_state["ollama-checked"] = False
        st.rerun()
    hint(
        t("Как проверяется доступность", "How availability is checked"),
        t(
            "Проверены сокет Docker и файл Nextflow. Кнопка запрашивает версию "
            "локального сервера Ollama без вызова модели.",
            "Checks the Docker socket and Nextflow file. The button requests the "
            "local Ollama version without running a model.",
        ),
    )


def templates(g: Guide, go: Callable[..., None]) -> None:
    t = g.t
    st.caption(
        t(
            "Выберите задачу. Перед запуском вы сможете проверить и изменить параметры.",
            "Choose a task. Review the settings before you start.",
        )
    )
    items = list(TEMPLATES.items())
    for i in range(0, len(items), 2):
        for col, (task, (name, ru, en, desc, desc_en)) in zip(
            st.columns(2), items[i : i + 2], strict=True
        ):
            with col, st.container(key="sheet-" + task):
                html(
                    '<div class="template"><div class="bio">'
                    f'<span class="card-icon">{icon(name)}</span>'
                    + f'<div class="card-title">{t(ru, en)}</div></div>'
                    + f'<div class="card-desc">{t(desc, desc_en)}</div></div>'
                )
                st.button(
                    t("Выбрать", "Choose"),
                    key="template-" + task + "-go",
                    on_click=go,
                    args=(12, "", task),
                )
