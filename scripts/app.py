"""Local Streamlit client. Buttons submit immutable plans to the common engine."""

import json
import os
import re
import sqlite3
from pathlib import Path

import assistant_ui
import comparison_ui
import evidence
import panel
import readiness
import report_ui
import storage_ui
import streamlit as st
from exports import PACKS, build
from findings import Findings
from forms import inputs, stage_groups
from guide import ADVISORS, METHODS, PIPELINES, STATES, TASKS, Guide
from pydantic import ValidationError
from review import Changed, PanelStore, current, example_settings, guided

from rnaseq_assistant.doctor import project_quota
from rnaseq_assistant.engine import Engine, active_manifest
from rnaseq_assistant.policy import Data, Plan, clean, read_object, sha
from rnaseq_assistant.store import Store, identifier, space
from rnaseq_assistant.study import Request
from rnaseq_assistant.workflow import location

st.set_page_config(page_title="RNA-seq · Local", layout="wide")
st.markdown(
    """<style>
.study-plan{padding:0!important;list-style:none;margin:0 0 1.2rem}
.study-plan li{display:flex;align-items:center;gap:.8rem;padding:.65rem 0;
border-bottom:1px solid #79929b40;font-size:.96rem}
.study-plan b{display:grid;place-items:center;min-width:1.75rem;height:1.75rem;
background:#78929b25;border-radius:50%;font-size:.85rem}
.study-plan small{margin-left:auto;font-size:.82rem;text-align:right}
.study-plan .current b,.study-plan .done b{background:#00746b;color:white}
.study-plan .current{font-weight:650}
.study-plan .planned small:not(:empty){border-radius:8px;background:#daae3730;padding:.3rem .6rem}
@media(max-width:600px){.study-plan li{gap:.4rem;font-size:.9rem}}
</style>""",
    unsafe_allow_html=True,
)
with st.sidebar:
    panel.html(
        '<div class="brand">'
        + panel.icon("dna")
        + "<div>RNA-seq<small>ASSISTANT</small></div></div>"
    )
home = Path(os.environ.get("RNA_HOME", Path.home() / ".local/share/pet-test-m2"))
initial = "workspace" not in st.session_state
target = "pilot"
if initial and "project" in st.query_params:
    try:
        candidate = identifier(st.query_params["project"])
        if (home / "projects" / candidate / "state.sqlite").is_file():
            target = candidate
    except ValueError:
        pass


def switch_project() -> None:
    """Changing the name must not create an empty project on a typo."""
    name = st.session_state.workspace
    st.session_state.pop("requested-project", None)
    try:
        folder = home / "projects" / identifier(name)
        if not folder.is_symlink() and (folder / "state.sqlite").is_file():
            return
        st.session_state["requested-project"] = (
            name if not folder.exists() and not folder.is_symlink() else ""
        )
    except ValueError:
        st.session_state["requested-project"] = ""
    st.session_state.workspace = st.session_state["current-project"]


def resolve_project(create: bool) -> None:
    name = st.session_state.pop("requested-project")
    if create:
        st.session_state.workspace = name


project = st.sidebar.text_input(
    "Проект · Project", target, key="workspace", max_chars=63, on_change=switch_project
)
if project != st.session_state.get("current-project"):
    st.session_state.pop("requested-project", None)
st.session_state["current-project"] = project
try:
    store = PanelStore(home, project)
except (ValueError, OSError, sqlite3.Error):
    st.error("Проверьте имя проекта · Check project name")
    st.stop()
engine = Engine(store)
assistant_ui.session(project)
lang = st.sidebar.radio(
    "Язык · Language",
    ["ru", "en"],
    horizontal=True,
    index=int(store.preference("locale") == "en"),
    key="lang-" + project,
)


def t(ru: str, en: str) -> str:
    return ru if lang == "ru" else en


guide = Guide(str(lang))
if "requested-project" in st.session_state:
    requested = st.session_state["requested-project"]
    if requested:
        st.sidebar.write(
            t(
                f"Проект {requested} не найден. Создать пустой проект?",
                f"Project {requested} was not found. Create an empty project?",
            )
        )
        st.sidebar.button(
            t("Создать проект", "Create project"),
            key="create-project",
            on_click=resolve_project,
            args=(True,),
        )
    else:
        st.sidebar.warning(
            t(
                "Выберите доступное имя из 1–63 символов. Начните со строчной латинской буквы "
                "или цифры. Далее можно добавить дефис и подчёркивание.",
                "Choose an available name of 1–63 characters. Start with a lowercase Latin "
                "letter or digit. Hyphens and underscores are also allowed after it.",
            )
        )
    st.sidebar.button(
        t("Остаться в текущем проекте", "Stay in this project"),
        key="cancel-project",
        on_click=resolve_project,
        args=(False,),
    )
if os.environ.get("RNA_UI8_STAND") == "1":
    st.sidebar.caption(t("Стенд UI-8 · отдельная история", "UI-8 test · isolated history"))
dark = st.sidebar.toggle(
    t("Тёмная тема", "Dark theme"),
    key="theme-" + project,
    value=store.preference("theme") == "dark",
)
if dark != (store.preference("theme") == "dark"):
    store.remember("theme", "dark" if dark else "light")
if store.preference("locale", "ru") != lang:
    store.remember("locale", str(lang))
st.html("<style>" + panel.styles(dark) + "</style>")


def report(f: Findings, key: str, run: Data | None = None) -> None:
    st.subheader(t("Скачать результаты", "Download results"))
    options = [
        t("Отчёт для чтения", "Reading report"),
        t("Данные для анализа", "Analysis data"),
        t("Иллюстрации", "Illustrations"),
        t("Архив воспроизводимости", "Reproducibility archive"),
    ]
    tips = [
        t(
            "PDF для печати и HTML для чтения без интернета. Внутри также Markdown и рисунки.",
            "Print the PDF or read HTML offline. Markdown and figures are included.",
        ),
        t(
            "Книга Excel с фильтрами и отдельные таблицы CSV и TSV.",
            "An Excel workbook with filters and separate CSV and TSV files.",
        ),
        t(
            "PNG для презентаций и SVG для увеличения без потери качества.",
            "PNG for presentations and scalable SVG for printing.",
        ),
        t(
            "Все три комплекта, инструкция, настройки, решения и источники. Исходные загрузки и "
            "модели понадобятся отдельно.",
            "All three sets plus instructions, settings, decisions and sources. Original inputs "
            "and models are separate.",
        ),
    ]
    prefix = f"export-{project}-{key}-{lang}"
    with st.container(border=True):
        label = st.selectbox(
            t("Что сохранить в ZIP?", "What should the ZIP contain?"), options, key=prefix
        )
        i = options.index(label)
        kind = PACKS[i]
        st.write(tips[i])
        st.caption(
            t(
                "Язык файлов · русский. Подготовка не запустит анализ повторно.",
                "File language · English. Preparation does not rerun the analysis.",
            )
        )
        if st.button(t("Подготовить комплект", "Prepare bundle"), key=prefix + "-prepare"):
            try:
                with st.spinner(
                    t("Собираем файлы и проверяем данные…", "Preparing files and checking data…")
                ):
                    bundle = build(f, guide, kind, store if run else None, run)
            except (OSError, ValueError, TypeError, KeyError, EOFError, sqlite3.Error):
                st.warning(
                    t(
                        "Не удалось проверить материалы. Откройте отчёт заново и проверьте файлы "
                        "запуска и журнал.",
                        "Could not verify the materials. Reopen this report and check the run "
                        "files and log.",
                    )
                )
            else:
                st.download_button(
                    t("Скачать ZIP", "Download ZIP") + f" · {len(bundle) / 1e6:.2f} MB",
                    bundle,
                    f"rnaseq-{key}-{kind}-{lang}.zip",
                    mime="application/zip",
                    key=prefix + "-" + kind,
                    on_click="ignore",
                    type="primary",
                )
                st.caption(
                    t(
                        "Распакуйте архив целиком и откройте README.ru.md.",
                        "Extract the full archive and open README.en.md.",
                    )
                )
    with st.expander(t("Прочитать текст отчёта", "Read the report text")):
        try:
            content = f.local(f"report.{lang}.md").read_text()
            for name in f.report["figures"]:
                if name not in ("heatmap", "volcano"):
                    continue
                if name == "heatmap":
                    st.subheader(t("Насколько похожи образцы?", "How similar are the samples?"))
                st.image(str(f.local(name + ".png")))
        except (ValueError, OSError):
            st.info(t("Часть исходных файлов недоступна.", "Some original files are unavailable."))
            return
        for part in content.split("\n\n"):
            if part.startswith("!["):
                continue
            if part.startswith("## "):
                st.markdown(part)
            else:
                st.text(part.replace("\\_", "_").replace("\\<", "<").lstrip("# "))


def results(r: Data) -> None:
    output = r["outputs"][-1]
    measured = {s["action"]: v for s, v in zip(r["plan"]["steps"], r["outputs"], strict=False)}
    cap = measured.get("de.compute") or measured.get("de.import")
    if output.get("reports") and cap:
        folder = location(store, r)
        findings = Findings.from_run(folder, r)
        report_ui.show(findings, guide, r["id"], dark)
        report(findings, r["id"], r)
        return
    if cap and "genes" in cap:
        cols = st.columns(3)
        for col, label, name in zip(
            cols,
            [
                t("Строк в таблице", "Rows in table"),
                t("Прошли отбор", "Selected genes"),
                t("В рейтинге", "Ranked genes"),
            ],
            ["genes", "selected", "ranked"],
            strict=True,
        ):
            col.metric(label, f"{cap[name]:,}".replace(",", " "))
    if "qc.review" in measured and "comparison" in measured["qc.review"] and cap:
        with st.expander(t("Качество образцов", "Sample quality")):
            guide.quality(measured["qc.review"])
    if "candidates" in output and not (r["state"] == "WAITING" and not output.get("live")):
        for row in output["candidates"]:
            with st.container(border=True):
                st.markdown(f"**{row['id']}** · {row['n']} " + t("образцов", "samples"))
                st.text(row["title"])
                st.caption(
                    t("Доступно для запуска", "Ready for analysis")
                    if row["supported"]
                    else t("Только для ознакомления", "For review only")
                )
                reasons = {
                    "focus match": ("Совпадает с запросом", "Matches the query"),
                    "broader seedling match": ("Более широкий поиск", "Broader match"),
                    "SRA linked": ("Есть исходные данные", "Raw data linked"),
                    "group labels available": ("Есть названия групп", "Group labels available"),
                }
                st.caption(
                    " · ".join(
                        t(*reasons[item]) if item in reasons else item for item in row["reasons"]
                    )
                )
                st.link_button(t("Открыть в GEO", "Open in GEO"), row["url"])
        if len(output["candidates"]) < 3:
            st.caption(
                t(
                    "В локальном примере доступна одна серия."
                    if not output["live"]
                    else "По этим условиям нашлось меньше трёх серий.",
                    "The offline example includes one study."
                    if not output["live"]
                    else "Fewer than three studies matched these filters.",
                )
            )
    if "samples" in output and "comparison" in output:
        if r["plan"].get("study"):
            report_ui.chart(Findings.from_run(location(store, r), r), guide, "qc", r["id"], dark)
        guide.quality(output)
    elif "answer" in output:
        evidence.explain_advice(guide, output)
    elif "category" in output:
        st.success(
            t("Разбор завершён. Перезапуска не было.", "Diagnosis complete. No restart occurred.")
        )
        guide.incident(output["category"])
    elif "observed" in output:
        st.text(
            t("Образцы в таблице · ", "Samples in the table · ") + ", ".join(output["observed"])
        )
    elif "removed" in output:
        st.success(t("Файл удалён.", "File deleted."))


def bookmark(rid: str = "") -> None:
    """A reload can only open a record. The URL never carries commands or form data."""
    params = {"project": project}
    if rid:
        params["run"] = rid
    if st.query_params.to_dict() != params:
        st.query_params.from_dict(params)


def record_numbers() -> dict[str, int]:
    """First events are append-only. A status update replaces the row in runs."""
    rows = store.db.execute("SELECT run FROM events WHERE seq=1 ORDER BY rowid")
    return {rid: i for i, (rid,) in enumerate(rows, 1)}


def number(rid: str) -> str:
    return f"№ {record_numbers()[rid]}"


def preview_actions(r: Data, slot: str) -> None:
    rid = r["id"]
    existing = store.preference("started." + rid)
    if existing:
        st.info(
            t("У этого плана уже есть запуск", "This plan already has a run")
            + " · "
            + number(existing)
        )
        if st.button(t("Открыть запуск", "Open run"), key=rid + "-open"):
            st.session_state[slot] = existing
            st.rerun()
        return
    if not current(store, r):
        st.warning(
            t(
                "План устарел или входные файлы недоступны. Проверьте данные и заново "
                "посмотрите план в «Сценариях».",
                "The plan changed or files are unavailable. Check your inputs and "
                "preview again in Scenarios.",
            )
        )
        return
    st.caption(
        t(
            "План сохранён в «Истории». После старта программа выполнит доступные шаги "
            "и остановится там, где нужно ваше решение.",
            "Saved in History. Starting runs the available steps and pauses whenever a "
            "decision is required.",
        )
    )
    if st.button(t("Начать исследование", "Start study"), key=rid + "-start", type="primary"):
        try:
            run, created = store.start(r)
        except Changed:
            st.rerun()
        st.session_state[slot] = run
        bookmark(run)
        if created:
            with st.spinner(
                t("Проверяем условия и начинаем работу…", "Checking inputs and starting…")
            ):
                engine.resume(run)
        st.rerun()


def revision(r: Data, key: str) -> None:
    """Preview a changed cohort or processing path before handing it to Engine.resolve."""
    rid = r["id"]
    proposal = key + "-proposal"
    for col, choice, label in zip(
        st.columns(3),
        ["revise", "repeat", "stop"],
        [
            t("Пересмотреть состав", "Revise cohort"),
            t("Повторить", "Repeat"),
            t("Остановить", "Stop"),
        ],
        strict=True,
    ):
        if col.button(label, key=key + choice):
            if choice == "stop":
                engine.resolve(rid, choice, r["version"])
                st.rerun()
            st.session_state[proposal] = choice
    decision = st.session_state.get(proposal)
    if decision not in ("revise", "repeat"):
        return
    change = (
        {"approved_ids": r["block"]["observed"], "observed_sha": r["block"]["sha256"]}
        if decision == "revise"
        else {"pipeline": "nextflow", "approved_ids": [], "observed_sha": ""}
    )
    q = Request.model_validate(r["plan"]["study"] | change)
    st.subheader(t("Предпросмотр изменений", "Review changes"))
    guide.settings(q.model_dump())
    guide.forecast(q.model_dump())
    guide.steps(dict(plan=q.plan(True).model_dump(), state="PREVIEWED", cursor=0))
    st.info(
        t(
            "Начнётся новая версия плана. Выбор данных нужно подтвердить ещё раз.",
            "The revised plan will need a new dataset approval.",
        )
    )
    if active_manifest(store, r["plan"]) != r["manifest"]:
        st.warning(
            t("Входы изменились. Подготовьте новый план.", "Inputs changed. Create a new plan.")
        )
    elif st.button(
        t("Начать исследование", "Start study"), key=key + "-start-" + decision, type="primary"
    ):
        engine.resolve(rid, decision, r["version"])
        st.rerun()


def details(r: Data, slot: str = "") -> None:
    rid = r["id"]
    bookmark(rid)
    state = r["state"]
    q = r["plan"].get("study")
    st.subheader(panel.name_of(store, guide, r), anchor=False)
    panel.html('<div class="card-head">' + panel.badge(guide, state) + "</div>")
    st.caption(t("Проект", "Project") + f" · {project}   /   {number(rid)}")
    if not q:
        record_body(r, slot)
        evidence.journal(store, guide, r)
        return
    assistant_ui.drawer(store, guide, r, number(rid), go)
    overview, data, plan, execution, output, journal = st.tabs(
        [
            t("Обзор", "Overview"),
            t("Данные", "Data"),
            t("План", "Plan"),
            t("Выполнение", "Execution"),
            t("Результаты", "Results"),
            t("Журнал", "Log"),
        ],
        key="tabs-" + rid,
    )
    with overview:
        record_body(r, slot)
        if state in ("PARTIAL", "SUCCEEDED"):
            st.info(
                t(
                    "Откройте вкладку «Результаты», чтобы посмотреть итоги.",
                    "Open the Results tab to review the findings.",
                )
            )
    with data:
        guide.settings(q)
    with plan:
        guide.forecast(q)
        guide.steps(r)
    with execution:
        st.caption(guide.label(STATES, state))
        guide.steps(r)
    with output:
        if r["outputs"] and state in ("SUCCEEDED", "PARTIAL"):
            results(r)
        elif r["outputs"]:
            st.info(
                t("Промежуточные итоги доступны в обзоре.", "See Overview for interim results.")
            )
        else:
            st.info(t("Пока нет результатов.", "No results yet."))
    with journal:
        evidence.journal(store, guide, r)


def record_body(r: Data, slot: str) -> None:
    rid = r["id"]
    key = f"{project}-{rid}-{r['version']}-{r['scope']}"
    state = r["state"]
    steps = r["plan"]["steps"]
    q = r["plan"].get("study")
    if state == "PREVIEWED":
        st.info(
            t(
                "Просмотр плана. Загрузки, обращения к модели и вычисления не запускались.",
                "Plan preview. No downloads, model calls or calculations have started.",
            )
        )
        if q:
            guide.settings(q)
            guide.forecast(q)
        guide.steps(r)
        if q and slot:
            preview_actions(r, slot)
    else:
        progress = f"{r['cursor']} / {len(steps)}"
        st.progress(
            r["cursor"] / len(steps), text=t("Пройдено шагов", "Steps completed") + " · " + progress
        )
        if source := store.preference("preview." + rid):
            st.caption(t("По плану", "From preview") + " · " + number(source))
        if state == "FAILED":
            st.error(
                t(
                    "Выполнение остановлено. Проверьте файлы и доступность нужных программ.",
                    "Run stopped. Check input files and required software.",
                )
            )
            reasons = {
                "Pilot input unavailable": t(
                    "Не найдены файлы пилота M0. Откройте готовый отчёт "
                    "на странице «Главная» или восстановите исходные файлы.",
                    "M0 files are missing. View the saved report or restore the original files.",
                ),
                "Insufficient headroom for this plan": t(
                    "Недостаточно места. Проверьте раздел «Хранилище» и оставшуюся квоту проекта.",
                    "Check free space and the project quota under Storage.",
                ),
                "Missing or altered GO cache. Check locks/go.json": t(
                    "Проверьте справочник GO по инструкции «Если что-то пошло иначе» в практикуме.",
                    "Verify GO files with the troubleshooting guide.",
                ),
            }
            if r["reason"] in reasons:
                st.write(reasons[r["reason"]])
            else:
                with st.expander(t("Причина остановки", "Reason for stopping")):
                    st.text(r["reason"])
        if state == "PAUSED":
            if r["reason"] == "reject":
                st.info(
                    t(
                        "Отказ сохранён. Запуск приостановлен. Для другой попытки "
                        "создайте новый план. Эта запись останется в «Истории».",
                        "Rejection saved. This run is paused in History. Create a new "
                        "plan for another attempt.",
                    )
                )
            else:
                st.info(
                    t(
                        "Запуск на паузе. Проверьте условия и создайте новый план в «Сценариях».",
                        "Paused. Check your inputs and create a new plan in Scenarios.",
                    )
                )
        if state == "CANCELLED":
            st.info(
                t(
                    "Остановка сохранена. Запись доступна в «Истории».",
                    "Stopped. This record remains in History.",
                )
            )
        if state == "PARTIAL":
            st.info(
                t(
                    "Доступна только часть результатов. Ограничения указаны в отчёте.",
                    "Some results are unavailable. See the report for limitations.",
                )
            )
        if state == "WAITING" and r.get("block"):
            st.warning(
                t(
                    "Состав изменился. До вашего решения сравнение групп остановлено.",
                    "The sample list changed. Analysis is on hold pending your decision.",
                )
            )
            for k, ru, en in [
                ("missing", "Не хватает", "Missing"),
                ("unexpected", "Лишние", "Unexpected"),
                ("duplicated", "Повторяются", "Duplicates"),
            ]:
                if r["block"]["differences"][k]:
                    st.text(t(ru, en) + " · " + ", ".join(r["block"]["differences"][k]))
            st.caption(
                t(
                    "Пересмотр и повтор потребуют нового подтверждения. Повтор заново "
                    "запустит Nextflow после вашего согласия.",
                    "Revision and repeat need fresh approval. Repeating will run Nextflow.",
                )
            )
            revision(r, key)
        if r["outputs"]:
            if not q or state not in ("SUCCEEDED", "PARTIAL"):
                results(r)
            if r["plan"].get("study", {}) and r["plan"]["study"].get("task") == "qc":
                st.info(
                    t(
                        "QC только читает отчёты. Советы модели могут содержать ошибки.",
                        "QC only reads reports. Model recommendations may contain errors.",
                    )
                )
            output = r["outputs"][-1]
            if "advice_status" in output or "advice" in output:
                evidence.explain_advice(guide, output)

        if state == "WAITING" and not r.get("block"):
            with st.container(border=True):
                st.caption(
                    f"{project} · {number(rid)} · "
                    + t("Шаг", "Step")
                    + f" {r['cursor'] + 1} / {len(steps)}"
                )
                if st.session_state.get(key + "-later"):
                    st.info(
                        t(
                            "Вопрос отложен. Он останется в «Подтверждениях».",
                            "Deferred. The question stays in Decisions.",
                        )
                    )
                    if st.button(t("Вернуться к вопросу", "Review decision"), key=key + "-return"):
                        del st.session_state[key + "-later"]
                        st.rerun()
                else:
                    guide.decision(r)
                    st.caption(
                        f"{project} · {number(rid)} · "
                        + guide.action(steps[r["cursor"]]["action"], r["plan"].get("study") or {})
                    )
                    st.caption(
                        t(
                            "Подтверждение сохранит выбор. Для выполнения нажмите «Продолжить». "
                            "При отказе запуск остановится, журнал и уже полученные "
                            "результаты сохранятся.",
                            "Approval saves the choice. Select Resume to act on it. "
                            "Rejecting pauses this run and keeps the history and existing results.",
                        )
                    )
                    for col, choice, label in zip(
                        st.columns(3),
                        ["approve", "defer", "reject"],
                        [
                            t("Подтвердить выбор", "Confirm choice"),
                            t("Отложить", "Decide later"),
                            t("Отклонить", "Reject"),
                        ],
                        strict=True,
                    ):
                        if col.button(
                            label,
                            key=key + choice,
                            type="primary" if choice == "approve" else "secondary",
                        ):
                            if choice == "defer":
                                st.session_state[key + "-later"] = True
                            else:
                                try:
                                    engine.decide(
                                        rid,
                                        "approve" if choice == "approve" else "reject",
                                        r["scope"],
                                        r["step"],
                                        r["version"],
                                        "streamlit",
                                    )
                                except ValueError:
                                    if engine.status(rid)["version"] == r["version"]:
                                        st.warning(
                                            t(
                                                "Условия изменились. Проверьте файлы и "
                                                "подготовьте новый план.",
                                                "Inputs changed. Check your files and "
                                                "prepare a new plan.",
                                            )
                                        )
                                        return
                            st.rerun()
        if state in ("READY", "RECONCILING", "RUNNING"):
            receipt = store.db.execute(
                "SELECT receipt FROM claims WHERE scope=? AND step=?", (r["scope"], r["step"])
            ).fetchone()
            can_resume = state == "READY" or bool(receipt and receipt[0])
            if state == "READY":
                if r["reason"] == "approve":
                    st.success(
                        t(
                            "Выбор сохранён. Действие ещё не выполнено.",
                            "Choice saved. The action has not started yet.",
                        )
                    )
                st.success(
                    t("Можно продолжить. Следующий шаг", "Ready to resume. Next step")
                    + " · "
                    + guide.action(steps[r["cursor"]]["action"], q or {})
                )
            elif can_resume:
                st.info(
                    t(
                        "Результат шага сохранён. При продолжении программа сверит его "
                        "и перейдёт дальше.",
                        "The step result was saved. Resume to verify it and proceed.",
                    )
                )
            elif state == "RECONCILING":
                st.warning(
                    t(
                        "Исход шага пока неизвестен. Сверьте журнал и выходные файлы. "
                        "Проверка состояния не повторит этот шаг.",
                        "Outcome unknown. Inspect the log and output files. Checking "
                        "status will not repeat this step.",
                    )
                )
            else:
                st.info(
                    t(
                        "Шаг выполняется. Дождитесь результата и обновите страницу.",
                        "Step in progress. Wait for the result and refresh.",
                    )
                )
            label = (
                t("Продолжить", "Resume")
                if can_resume
                else t("Проверить состояние", "Check status")
            )
            if st.button(label, key=key + ("resume" if can_resume else "check"), type="primary"):
                if not can_resume and state == "RECONCILING":
                    st.rerun()
                with st.spinner(
                    t(
                        "Проверяем данные и выполняем согласованные шаги…",
                        "Checking data and running approved steps…",
                    )
                ):
                    engine.resume(rid)
                st.rerun()
        with st.expander(t("Все шаги и параметры", "All steps and settings")):
            guide.steps(r)
            if q:
                guide.settings(q)
    with st.expander(t("Для специалистов · журнал и файлы", "Advanced · history and files")):
        st.text(rid)
        st.download_button(
            t("Скачать данные запуска", "Download run details"),
            json.dumps(r, ensure_ascii=False, indent=2),
            "plan.json",
            key=key + "plan",
        )
        if st.button(
            t("Проверить журнал без вычислений", "Verify history without running"),
            key=key + "replay",
        ):
            events = store.replay(rid)
            st.success(
                t("Журнал проверен. Событий", "History verified. Events") + f" · {len(events)}"
            )
            st.download_button(
                t("Скачать журнал", "Download event log"),
                json.dumps(events, ensure_ascii=False, indent=2),
                "events.json",
                key=key + "events",
            )


def submit(plan: Plan) -> None:
    r = engine.prepare(plan)
    st.session_state["latest-" + project] = r["id"]
    engine.resume(r["id"])
    st.rerun()


def study(mode: str, query: str, origin: str = "agents") -> None:
    slot = project + "-form-" + origin
    task = mode
    if not origin.startswith("template-"):
        tasks = ["search", "launch", "study", "qc", "post_de", "fit", "incident"]
        task = (
            st.selectbox(
                t("Сценарий", "Task"),
                tasks,
                format_func=lambda x: guide.label(TASKS, x),
                index=tasks.index(mode),
                key=project + mode if origin == "agents" else slot + mode,
            )
            or mode
        )
    spec = None
    data: Data = {"task": task}
    if task in ("search", "launch", "study"):
        st.caption(
            t(
                "Пилот Arabidopsis · для запуска доступен GSE66666.",
                "Arabidopsis pilot · execution supports GSE66666.",
            )
        )
        data["live"] = st.checkbox(t("Искать в NCBI", "Query NCBI"), key=slot + "-live")
        panel.hint(
            t("Что такое GEO?", "What is GEO?"),
            t(
                "Архив открытых исследований. Для поиска в NCBI после запуска понадобится сеть.",
                "A public study archive. NCBI search requires network access after start.",
            ),
        )
        if task == "search" and not data["live"]:
            st.caption(
                t(
                    "Будет открыта одна локальная карточка GSE66666.",
                    "Only the local record for GSE66666 will be opened.",
                )
            )
        if task != "search":
            data["pipeline"] = st.selectbox(
                t("Вычисления", "Processing"),
                ["reuse", "nextflow", "acquire"],
                format_func=lambda x: guide.label(PIPELINES, x),
            )
    else:
        valid, spec = inputs(store, guide, data, slot)
        if not valid:
            st.button(t("Посмотреть план", "Preview plan"), key=slot + "-preview", disabled=True)
            st.session_state.pop(slot, None)
            bookmark()
            return
    if task in ("study", "fit", "post_de"):
        panel.hint(
            t("Как выбрать метод?", "How do I choose?"),
            t(
                "GSEA проверяет полный рейтинг. Для ORA нужны отобранные гены и фон.",
                "GSEA uses a full ranking. ORA requires a selected list and background.",
            ),
        )
        data["method"] = st.radio(
            t("Метод", "Method"),
            ["GSEA", "ORA"],
            format_func=lambda x: guide.label(METHODS, x),
            horizontal=True,
        )
        st.caption(
            t(
                "GSEA учитывает и слабые согласованные изменения. ORA требует списка "
                "отобранных генов и списка всех проверенных генов.",
                "GSEA can capture small coordinated changes. ORA needs both a selection "
                "and a background of tested genes.",
            )
        )
    if task not in ("search", "launch"):
        data["advice"] = st.selectbox(
            t("Консультант", "Advisor"),
            ["baseline", "llm", "llm_rag"],
            format_func=lambda x: guide.label(ADVISORS, x),
        )
    if task not in ("search", "launch", "study") and origin != "chat":
        query = guide.label(TASKS, task)
    data["question"] = st.text_input(
        t("Запрос", "Question"), query, key=slot + sha(query)[:12] + task
    ).strip()
    if not data["question"]:
        st.warning(t("Введите запрос для исследования.", "Enter your study question."))
        st.session_state.pop(slot, None)
        bookmark()
        return
    plan_form(data, slot, spec)


def plan_form(data: Data, slot: str, spec: Data | None) -> None:
    title = st.text_input(
        t("Название исследования · необязательно", "Study name · optional"),
        max_chars=90,
        key=slot + "-title",
    ).strip()
    signature = sha([data, title])
    if st.session_state.get(slot + "-draft") != signature:
        if st.session_state.pop(slot, None):
            st.info(
                t(
                    "Параметры изменились. Посмотрите обновлённый план. Прежняя запись "
                    "осталась в «Истории».",
                    "Settings changed. Preview the updated plan. Your previous record "
                    "is in History.",
                )
            )
        st.session_state[slot + "-draft"] = signature
    st.caption(
        t(
            "Сначала проверьте шаги. Для просмотра не нужны сеть и модель.",
            "Review the steps first. Preview works offline without a model.",
        )
    )
    if st.button(
        t("Посмотреть план", "Preview plan"),
        key=slot + "-preview",
        type="secondary" if slot in st.session_state else "primary",
    ):
        request = Request.model_validate(data)
        if spec is not None:
            stage_groups(store, data, spec)
        rid = store.preview(request)
        if title:
            store.remember("title." + rid, title)
        st.session_state[slot] = rid
    if slot in st.session_state:
        st.divider()
        details(engine.status(st.session_state[slot]), slot)
    else:
        bookmark()


def open_example(mode: str, rid: str = "") -> None:
    """Open an existing record or the draft. No tool dispatch on navigation."""
    target = "demo4" if mode == "repeat" else project
    if target != project:
        st.session_state["workspace"] = target
        st.session_state["lang-" + target] = lang
    st.session_state[target + "-page"] = t("Обзор", "Overview")
    st.session_state["example-" + target] = mode
    st.session_state["guided-run-" + target] = rid


def example_link(key: str) -> None:
    previous = None
    if project in ("pilot", "demo4") and (home / "projects" / "demo4" / "state.sqlite").is_file():
        demo = Store(home, "demo4", readonly=True)
        try:
            previous = guided(demo)
        finally:
            demo.db.close()
    if previous:
        state = previous["state"]
        if state in ("SUCCEEDED", "PARTIAL"):
            label = t("Открыть мой отчёт", "Open my report")
        elif state in ("PAUSED", "CANCELLED", "FAILED"):
            label = t("Открыть последнюю попытку", "Open last attempt")
        else:
            label = t("Продолжить учебный опыт", "Continue guided study")
        st.button(
            label,
            key=key + "-" + previous["id"],
            on_click=open_example,
            args=("repeat", previous["id"]),
            width="content",
        )
        st.caption(
            "demo4 · "
            + guide.label(STATES, state)
            + " · "
            + t("Открытие без вычислений", "Opens without running")
        )
    else:
        st.button(
            t("Повторить опыт", "Repeat the study"),
            key=key,
            on_click=open_example,
            args=("repeat",),
            width="content",
        )


def example() -> bool:
    view = st.session_state.get("example-" + project)
    st.button(
        t("← К обзору", "← Back to overview"),
        key="overview-back",
        on_click=open_example,
        args=("",),
    )
    if view == "report":
        st.caption(t("Сохранённая копия · m4ui · GSE66666", "Saved copy · m4ui · GSE66666"))
        findings = Findings.example()
        report_ui.show(findings, guide, "example", dark)
        if findings.report.get("reports"):
            report(findings, "example")
        example_link("repeat-report")
        return True
    st.caption(t("Результат сохранится в проекте demo4", "Results will be saved in demo4"))
    key = "guided-run-" + project
    cfg = example_settings()
    if st.session_state.get(key):
        r = engine.status(st.session_state[key])
        details(r, key)
        if r["state"] in ("SUCCEEDED", "PARTIAL", "CANCELLED", "FAILED", "PAUSED") or (
            r["state"] == "PREVIEWED" and not current(store, r)
        ):
            if st.button(t("Подготовить ещё один план", "Prepare another plan")):
                del st.session_state[key]
                st.rerun()
        return True
    bookmark()
    request = Request(task="study", question="Arabidopsis thaliana ATHB1 GSE66666")
    if request.model_dump() != cfg:
        raise ValueError(
            t(
                "Параметры примера изменились. Проверьте версию проекта.",
                "The example settings have changed. Check the project version.",
            )
        )
    st.subheader(t("План повторного опыта", "Repeat study plan"))
    st.write(
        t(
            "Возьмём готовую таблицу из первого исследования и заново сравним "
            "две группы. Исходный отчёт m4ui сохранится.",
            "Reuse the original table to compare both groups again. "
            "The original m4ui report stays intact.",
        )
    )
    with st.container(border=True):
        st.markdown(t("**Два решения за вами**", "**Two decisions for you**"))
        st.write(
            t(
                "1. Подтвердите шесть образцов. После продолжения увидите число "
                "генов, прошедших отбор.\n2. Подтвердите анализ групп генов (GSEA). "
                "После продолжения получите графики и отчёт.",
                "1. Confirm the six samples. Resume to see how many genes passed selection."
                "\n2. Confirm gene set analysis (GSEA). Resume to get charts and a report.",
            )
        )
        st.caption(
            t(
                "Нужны файлы пилота M0, работающий Docker, справочник GO и 1 ГБ "
                "свободного места. Модель и повторная загрузка данных не нужны.",
                "Requires M0 files, running Docker, the GO cache and 1 GB of free space. "
                "No model or new download is needed.",
            )
        )
        if st.button(t("Проверить готовность", "Check readiness"), key="check-ready"):
            results = readiness.checks(store)
            hints = {
                "M0": t(
                    "Проверьте таблицу и шесть файлов пилота.",
                    "Check the table and six pilot files.",
                ),
                "Docker": t(
                    "Проверьте службу Docker и локальный образ R.",
                    "Check Docker and the local R image.",
                ),
                "GO": t(
                    "Проверьте файлы справочника по инструкции в README.",
                    "Check the GO files using the README.",
                ),
                "disk": t(
                    "Откройте хранилище и проверьте резерв в 1 ГБ.",
                    "Open Storage and check the 1 GB reserve.",
                ),
            }
            for item, ok in results.items():
                label = t("Место на диске", "Disk space") if item == "disk" else item
                if ok:
                    st.success(label + t(" · готово", " · ready"))
                else:
                    st.warning(label + " · " + hints[item])
            if not all(results.values()):
                st.button(
                    t("Открыть готовый отчёт", "Open saved report"),
                    key="fallback-report",
                    on_click=open_example,
                    args=("report",),
                )
        if st.button(t("Посмотреть план", "Preview plan"), key="review-samples", type="primary"):
            st.session_state[key] = store.preview(request, exercise=True)
            st.rerun()
    return True


PAGES = [
    ("Обзор", "Overview"),
    ("Диалог", "Chat"),
    ("Агенты", "Agents"),
    ("Подтверждения", "Decisions"),
    ("История", "History"),
    ("База знаний", "Knowledge"),
    ("Хранилище", "Storage"),
    ("Эксперименты", "Experiments"),
    ("Настройки", "Settings"),
    ("Библиотека", "Library"),
    ("Справка", "Help"),
    ("Создать исследование", "New study"),
]
pages = [t(*row) for row in PAGES]
page_key = project + "-page"
template_key = project + "-template"


def go(n: int, rid: str = "", task: str = "") -> None:
    if n == 12:
        st.session_state[template_key] = (task or "repeat", rid)
        n = 11
    elif n == 11:
        st.session_state.pop(template_key, None)
    if n == 4 and rid:
        st.session_state[project + "-focus-4"] = rid
    if n == 0:
        st.session_state["example-" + project] = ""
    st.session_state[page_key] = pages[n]


def launch_form(rows: list[Data]) -> None:
    chosen = st.session_state.get(template_key)
    if not chosen:
        panel.templates(guide, go)
        return
    task, source = chosen
    st.button(t("← Все шаблоны", "← All templates"), on_click=go, args=(11,))
    if task == "example":
        example_card()
        return
    _, ru, en, desc, desc_en = panel.TEMPLATES[task]
    st.subheader(t(ru, en))
    st.caption(t(desc, desc_en))
    if task == "repeat":
        if not rows:
            st.info(
                t(
                    "Пока нет сохранённых исследований. Начните с учебного опыта.",
                    "No saved studies yet. Try the guided study first.",
                )
            )
            return
        labels = {r["id"]: f"№ {r['num']} · {r['title']}" for r in rows}
        ids = list(labels)
        rid = st.selectbox(
            t("Исходная запись", "Original record"),
            ids,
            format_func=lambda x: labels[x],
            index=ids.index(source) if source in ids else 0,
            key=project + "-source-" + source,
        )
        if rid:
            original = store.get(rid)
            q = original["plan"]["study"]
            guide.settings(q)
            if q.get("approved_ids"):
                st.warning(
                    t(
                        "Для изменённого состава нужен новый план с проверкой образцов.",
                        "A revised cohort needs a new sample review.",
                    )
                )
                return
            st.info(
                t(
                    "Будут использованы эти параметры и текущие файлы. Согласия не переносятся.",
                    "Uses these settings and current files. No approvals are copied.",
                )
            )
            plan_form(q, project + "-copy-" + rid, None)
        return
    question = "Arabidopsis thaliana ATHB1 GSE66666" if task == "study" else ""
    study(task, question, "template-" + task)


def home_page(rows: list[Data], pending: int) -> None:
    stats = space(store)
    panel.dashboard(guide, rows, pending, stats)
    example_card()
    with st.container(key="split-home"):
        a, b = st.columns([1.8, 1], gap="medium")
    with a:
        st.subheader(t("Последние исследования", "Recent studies"))
        panel.library(store, guide, rows, go, recent=True)
        if rows:
            st.button(t("Вся библиотека", "All studies"), on_click=go, args=(9,), key="all-go")
    with b, st.container(key="sheet-system"):
        panel.system_panel(guide, stats)


def example_card() -> None:
    with st.container(key="botany"):
        panel.html(
            '<div class="tagline">' + t("Учебный опыт", "Guided study") + " · GSE66666</div>"
        )
        st.subheader(
            t("Как различаются две группы растений?", "How do two groups of plants differ?")
        )
        panel.html(
            '<div class="intro">'
            + t(
                "Сравните активность генов у шести растений <i>Arabidopsis thaliana</i>. "
                "Готовый отчёт можно изучить без вычислений.",
                "Compare gene activity in six <i>Arabidopsis thaliana</i> plants. "
                "Explore the saved report without running an analysis.",
            )
            + "</div>"
        )
        with st.container(horizontal=True):
            st.button(
                t("Открыть готовый отчёт", "View saved report"),
                key="open-report",
                type="primary",
                on_click=open_example,
                args=("report",),
            )
            example_link("repeat-study")


def help_page() -> None:
    st.subheader(t("С чего начать", "Getting started"))
    st.write(
        t(
            "1. Откройте готовый отчёт на главной или выберите шаблон.\n"
            "2. Посмотрите план и проверьте данные.\n"
            "3. Нажмите «Начать исследование». Когда появится вопрос, подтвердите "
            "выбор и нажмите «Продолжить».",
            "1. Open a saved report on the home page or choose a template.\n"
            "2. Preview the plan and check the inputs.\n"
            "3. Start the study. At a decision, confirm your choice and select Resume.",
        )
    )
    panel.hint(
        t("Что такое RNA-seq?", "What is RNA-seq?"),
        t(
            "Метод позволяет оценить активность генов по молекулам РНК в образце.",
            "A method for estimating gene activity from RNA in a sample.",
        ),
    )
    with st.expander(t("Практикум M4 · на русском", "M4 walkthrough · Russian")):
        manual = Path("docs/learning/m4.ru.md").read_text()
        st.markdown(re.sub(r"\[([^\]]+)\]\((?!https?://)[^)]+\)", r"\1", manual))
    st.caption(
        t(
            "Документация MkDocs на этом компьютере · site/index.html",
            "Local MkDocs documentation · site/index.html",
        )
    )


def navigate() -> None:
    if st.session_state[page_key] == pages[0]:
        st.session_state["example-" + project] = ""
    elif st.session_state[page_key] == pages[11]:
        st.session_state.pop(template_key, None)


def main() -> None:
    history = store.history()
    numbers = record_numbers()
    if initial:
        rid = st.query_params.get("run", "")
        if (
            rid
            and st.query_params.get("project") == project
            and any(item["id"] == rid for item in history)
        ):
            st.session_state[project + "-page"] = pages[4]
            st.session_state[project + "-focus-4"] = rid
    order = [11, 0, 9, 3, 1, 2, 7, 4, 5, 6, 8, 10]
    labels = [
        t("Главная", "Home"),
        t("Ассистент", "Assistant"),
        t("Сценарии", "Scenarios"),
        pages[3],
        pages[4],
        pages[5],
        pages[6],
        t("Сравнение моделей", "Model comparison"),
        pages[8],
        pages[9],
        pages[10],
        pages[11],
    ]
    if page_key in st.session_state and st.session_state[page_key] not in pages:
        old = [row[1 if lang == "ru" else 0] for row in PAGES]
        if st.session_state[page_key] in old:
            st.session_state[page_key] = pages[old.index(st.session_state[page_key])]
    st.session_state.setdefault(page_key, pages[0])
    page = st.sidebar.radio(
        t("Раздел", "Workspace"),
        [pages[i] for i in order],
        index=None,
        format_func=lambda x: labels[pages.index(x)],
        key=page_key,
        on_change=navigate,
        label_visibility="collapsed",
    )
    n = pages.index(page or pages[0])
    pending = [r for r in history if r["state"] in ("WAITING", "READY", "RECONCILING")]
    st.sidebar.caption(f"{len(pending)} · " + t("ждут решения или продолжения", "pending"))
    recents = [r for r in history if store.get(r["id"])["plan"].get("study")][:3]
    if recents:
        st.sidebar.caption(t("НЕДАВНИЕ", "RECENT"))
        for row in recents:
            rid = row["id"]
            st.sidebar.button(
                f"№ {numbers[rid]}  " + panel.name_of(store, guide, store.get(rid))[:25],
                key=rid + "-recent",
                on_click=go,
                args=(4, rid),
                width="stretch",
            )
    view = st.session_state.get("example-" + project) if n == 0 else None
    if n == 0 and not view:
        left, right = st.columns([1.3, 1], vertical_alignment="center")
        left.title(t("Обзор проекта", "Project overview"))
        right.button(
            pages[11], key="new-study", type="primary", on_click=go, args=(11,), width="stretch"
        )
    else:
        st.title(
            t("Отчёт m4ui", "m4ui report")
            if view == "report"
            else t("Повтор опыта m4ui", "Repeat m4ui")
            if view == "repeat"
            else labels[n]
        )
    if n not in (1, 2, 3, 4, 11) and not (
        view == "repeat" and st.session_state.get("guided-run-" + project)
    ):
        bookmark()
    if n == 0 and view:
        example()
        return
    if n in (0, 9, 11):
        rows = panel.catalogue(store, guide, history, numbers)
        if n == 0:
            home_page(rows, sum(r["state"] == "WAITING" for r in pending))
        elif n == 9:
            panel.library(store, guide, rows, go)
        else:
            bookmark()
            launch_form(rows)
        return
    if n == 10:
        help_page()
    if n == 6:
        if item := storage_ui.show(store, guide, numbers):
            step = {"action": "storage.delete", "args": item}
            for row in history:
                if row["state"] not in ("WAITING", "READY", "RUNNING", "RECONCILING"):
                    continue
                prior = store.get(row["id"])
                if prior["plan"]["steps"] == [step] and prior["manifest"] == active_manifest(
                    store, prior["plan"]
                ):
                    st.session_state["latest-" + project] = row["id"]
                    break
            else:
                submit(Plan.model_validate({"steps": [step]}))
    if n == 1:
        conversation = assistant_ui.session(project)
        chat_labels = {"": t("Общий диалог", "General chat")}
        for row in history:
            record = store.get(row["id"])
            if record["plan"].get("study"):
                rid = row["id"]
                chat_labels[rid] = f"№ {numbers[rid]} · " + panel.name_of(store, guide, record)
        active = conversation["active"]
        if active not in chat_labels:
            active = ""
        contexts = list(chat_labels)
        chosen = (
            st.selectbox(
                t("О чём говорим", "Conversation context"),
                contexts,
                format_func=chat_labels.__getitem__,
                index=contexts.index(active),
                key=project + "-conversation-" + active,
            )
            or ""
        )
        if chosen != active:
            conversation["active"] = chosen
            conversation["drawer"] = ""
            st.rerun()
        selected_run = engine.status(chosen) if chosen else None
        bookmark()
        with st.container(key="sheet-conversation"):
            last = assistant_ui.interact(store, guide, selected_run, "full")
        if chosen:
            st.button(
                t("Открыть исследование", "Open study"),
                on_click=go,
                args=(4, chosen),
                key="ui4-open-record",
            )
        elif last and last.get("guide_example"):
            st.button(
                t("Открыть готовый отчёт", "Open saved report"),
                key="chat-report",
                on_click=open_example,
                args=("report",),
            )
            example_link("chat-repeat")
        elif last and last.get("task"):
            study(last["task"], last["question"], "chat")
    if n == 2:
        study("study", "Arabidopsis thaliana ATHB1 GSE66666")
    if n in (3, 4):
        slot = f"{project}-focus-{n}"
        pinned = str(st.session_state.get(slot, ""))
        runs = [r for r in history if n == 4 or r in pending or r["id"] == pinned]
        if runs:
            record_labels = {
                item["id"]: f"№ {numbers[item['id']]} · "
                + panel.name_of(store, guide, store.get(item["id"]))
                + " · "
                + guide.label(STATES, item["state"])
                for item in history
            }
            options = [r["id"] for r in runs]
            if pinned not in options:
                pinned = options[0]
                st.session_state[slot] = pinned
            selected = st.selectbox(
                t("Запуск", "Run"),
                options,
                index=options.index(pinned),
                format_func=lambda value: record_labels[value],
                key=f"{slot}-{pinned}",
            )
            if selected and selected != pinned:
                st.session_state[slot] = selected
                st.rerun()
            details(engine.status(pinned), slot)
        else:
            st.info(t("Нет записей", "No entries"))
    if n == 5:
        st.write(
            t(
                "Сначала предложите документы и подтвердите их добавление. Затем задайте вопрос. "
                "Сверяйте ответ с найденными фрагментами. Если подтверждения нет, ответ нельзя "
                "считать установленным фактом.",
                "Propose documents and confirm adding them. Then ask a question. Check the "
                "answer against the retrieved passages. Treat unsupported claims as unverified.",
            )
        )
        st.caption(store.preference("snapshot") or t("Нет снимка", "No snapshot"))
        if st.button(t("Предложить документы M3", "Propose M3 sources"), key=project + "index"):
            submit(
                Plan.model_validate(
                    {
                        "steps": [
                            {
                                "action": "knowledge.refresh",
                                "args": read_object(Path("examples/m3-sources.json").read_text()),
                            }
                        ]
                    }
                )
            )
        question = st.text_input(t("Вопрос по базе", "Knowledge query"))
        if st.button(t("Спросить", "Ask"), key=project + "ask"):
            submit(
                Plan.model_validate(
                    {
                        "steps": [
                            {
                                "action": "knowledge.lookup",
                                "args": {"query": question, "locale": lang},
                            }
                        ]
                    }
                )
            )
    if n == 7:
        comparison_ui.show(store, guide)
    if n == 8:
        quota = project_quota() / 1e9
        st.write(
            t(
                f"Вычисления на этом компьютере · процессор · общий лимит {quota:g} ГБ. "
                "Для ответов "
                "модели нужна локальная служба Ollama.",
                f"Local CPU · shared storage limit of {quota:g} GB. "
                "Model answers require a local Ollama "
                "service.",
            )
        )
        st.info(
            t(
                "Язык и тема сохраняются при переключении в боковом меню.",
                "Language and theme are saved when changed in the sidebar.",
            )
        )
        projects = home / "projects"
        names = sorted(
            p.name
            for p in projects.iterdir()
            if not p.is_symlink() and (p / "state.sqlite").is_file()
        )
        selected_project = st.selectbox(
            t("Существующие проекты", "Existing projects"), names, index=names.index(project)
        )
        if selected_project:
            st.button(
                t("Открыть проект", "Open project"),
                on_click=st.session_state.update,
                args=({"workspace": selected_project},),
            )
        if st.button(t("Сохранить язык проекта", "Save project language"), key=project + "locale"):
            store.remember("locale", str(lang))
            st.success(t("Сохранено", "Saved"))
    latest = st.session_state.get("latest-" + project)
    if latest and n in (5, 6):
        result = engine.status(latest)
        action = result["plan"]["steps"][0]["action"]
        if (n == 5 and action.startswith("knowledge.")) or (
            n == 6
            and action == "storage.delete"
            and (
                result["state"] in ("SUCCEEDED", "FAILED")
                or result["plan"]["steps"][0]["args"]
                == st.session_state.get("selected-file-" + project)
            )
        ):
            st.divider()
            details(result)


try:
    main()
except ValidationError:
    st.error(
        t(
            "Проверьте обязательные поля и выберите загруженные файлы для этого сценария.",
            "Check required fields and select uploaded files for this task.",
        )
    )
except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
    st.error(str(clean(str(exc)))[:400])
finally:
    store.db.close()
