"""One immutable QC trial at a time, with localized labels and raw metric exports."""

import re
from html import escape
from pathlib import Path

import panel
import streamlit as st
from evidence import REASONS
from guide import FLAGS, STATES, Guide

from rnaseq_assistant.experiments import VARIANTS, compare, directory, metrics_csv
from rnaseq_assistant.policy import Data, encode, read_object
from rnaseq_assistant.store import Store

EXAMPLE = Path("M4-results/qc-review/metrics.json")
MODES = {
    "baseline": ("Правила", "Rules"),
    "llm": ("Модель", "Model"),
    "llm_rag": ("Модель с поиском", "Model with search"),
}


def load_trial(db: Store, path: Path) -> Data:
    """Bind the selected folder and every available run to the current project."""
    if path != EXAMPLE and (
        path.parent.parent != directory(db)
        or path.name != "metrics.json"
        or not re.fullmatch("[0-9a-f]{32}", path.parent.name)
    ):
        raise ValueError("Invalid trial path")
    if (
        path.parent.parent.is_symlink()
        or path.parent.is_symlink()
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_nlink != 1
    ):
        raise ValueError("Linked trial")
    trial = read_object(path.read_text())
    rows = trial["rows"]
    if (
        not isinstance(rows, list)
        or len(rows) != 3
        or not all(isinstance(r, dict) for r in rows)
        or {r["variant"] for r in rows} != set(VARIANTS)
    ):
        raise ValueError("Incomplete trial")
    if path != EXAMPLE:
        if trial["id"] != path.parent.name:
            raise ValueError("Wrong trial")
        for r in rows:
            if "run" in r or r["state"] != "FAILED":
                study = db.get(r["run"])["plan"]["study"]
                if study["task"] != "qc" or study["advice"] != r["variant"]:
                    raise ValueError("Wrong trial run")
    for key in ("task", "input_sha256", "question", "version", "seed"):
        if len({r[key] for r in rows if key in r}) > 1:
            raise ValueError("Inconsistent trial")
    for r in rows:
        if not isinstance(r.get("state"), str):
            raise ValueError("Invalid trial status")
        for key in ("time_ms", "python_rss_kib"):
            if key in r and (type(r[key]) is not int or r[key] < 0):
                raise ValueError("Invalid measurement")
        for key in ("sources", "retrieved"):
            if key in r and (
                not isinstance(r[key], list) or not all(isinstance(v, str) for v in r[key])
            ):
                raise ValueError("Invalid sources")
    encode(trial)
    return trial


def cell_values(g: Guide, r: Data) -> list[str]:
    t = g.t
    missing = t("Нет данных", "Unknown")
    origin = {
        "rules": t("Правила", "Rules"),
        "model_verified": t("Проверенный выбор модели", "Verified model choice"),
    }
    state = r.get("state", "")
    status = (
        t("Ответ по правилам", "Rules fallback") if state == "FALLBACK" else g.label(STATES, state)
    )
    called = missing
    if isinstance(r.get("model_called"), bool):
        called = t("Да", "Yes") if r["model_called"] else t("Нет", "No")
    reason = r.get("rejection")
    if reason:
        why = (
            g.label(REASONS, reason)
            if reason in REASONS
            else t("Ошибка ответа модели", "Model response error")
        )
    elif state == "FAILED":
        why = t("Сбой запуска", "Run failed")
    elif r.get("support") == "rules":
        why = t("Модель не нужна", "No model needed")
    elif r.get("support") == "validated_vote":
        why = t("Ответ принят", "Response accepted")
    else:
        why = missing

    def measure(name: str, unit: str, digits: int, scale: int) -> str:
        if name not in r:
            return missing
        value = f"{r[name] / scale:.{digits}f}"
        return (value.replace(".", ",") if g.lang == "ru" else value) + " " + unit

    def sources(key: str) -> str:
        if key not in r:
            return missing
        docs = [t("Права агента QC", "QC permissions") if x == "qc" else x for x in r[key]]
        return ", ".join(docs) or t("Нет", "None")

    priority = r.get("priority")
    return [
        status or missing,
        measure("time_ms", t("с", "s"), 3, 1000),
        called,
        origin.get(r.get("priority_origin", ""), missing),
        g.label(FLAGS, priority) if priority else missing,
        why,
        sources("retrieved"),
        sources("sources"),
        measure("python_rss_kib", t("МиБ", "MiB"), 2, 1024),
    ]


def render(g: Guide, trial: Data) -> None:
    t = g.t
    rows = trial["rows"]
    by_mode = {r["variant"]: r for r in rows}
    labels = [
        t("Итог", "Outcome"),
        t("Время", "Elapsed time"),
        t("Вызов модели", "Model called"),
        t("Кто выбрал приоритет", "Priority set by"),
        t("Что проверить", "What to check"),
        t("Решение по ответу", "Response review"),
        t("Найдено поиском", "Retrieved"),
        t("Использовано в ответе", "Cited in answer"),
        t("Пик памяти Python", "Python peak memory"),
    ]
    if all(r.get("priority_origin") == "rules" for r in rows):
        msg = t(
            "Во всех трёх режимах приоритет выбрали правила.",
            "Rules set the priority in all three modes.",
        )
        if sum(r.get("rejection") == "abstained" for r in rows) == 2:
            msg += t(
                " В двух режимах модель воздержалась от выбора.",
                " The model abstained in two modes.",
            )
        st.info(msg)
    elif any(r["state"] == "FAILED" for r in rows):
        st.warning(
            t(
                "Часть запусков завершилась с ошибкой. Пропуски не означают нулевые значения.",
                "Some runs failed. Missing measurements do not indicate zero.",
            )
        )
    elif not all(r.get("priority_origin") for r in rows):
        st.caption(
            t(
                "В этой записи не указан источник каждого решения.",
                "This record lacks some decision sources.",
            )
        )
    columns = [cell_values(g, by_mode[k]) for k in VARIANTS]
    head = "".join(f'<th scope="col">{escape(g.label(MODES, k))}</th>' for k in VARIANTS)
    body = ""
    for label, *cells in zip(labels, *columns, strict=True):
        body += (
            f'<tr><th scope="row">{escape(label)}</th>'
            + "".join(f"<td>{escape(c)}</td>" for c in cells)
            + "</tr>"
        )
    panel.html(
        '<small class="trial-hint">'
        + t(
            "Прокрутите таблицу вправо, чтобы увидеть все режимы.",
            "Scroll the table sideways to see every mode.",
        )
        + "</small>"
    )
    title = t("Сравнение режимов", "Mode comparison")
    panel.html(
        f'<div class="trial-table" role="region" aria-label="{title}" tabindex="0">'
        f'<table aria-label="{title}"><thead><tr><th scope="col">'
        + t("Показатель", "Measure")
        + "</th>"
        + head
        + "</tr></thead><tbody>"
        + body
        + "</tbody></table></div>"
    )
    st.caption(
        t(
            "Время измерено от начала выполнения шага до результата. Память относится к "
            "отдельному процессу Python каждого режима. Сервер модели и остальная система в "
            "замер не входят.",
            "Time covers step execution. Peak memory is measured in each separate Python "
            "process. The model server and the rest of the system are excluded.",
        )
    )
    if any(r.get("citation_scope") == "QC permissions only" for r in rows):
        st.caption(
            t(
                "Источник QC подтверждает только права агента. Он не подтверждает научный вывод.",
                "The QC source covers agent permissions only. It does not validate scientific "
                "claims.",
            )
        )
    if all(r.get("answer") and r["answer"] == rows[0].get("answer") for r in rows):
        st.write(
            t(
                "Итоговый совет совпал во всех трёх режимах.",
                "All three modes returned the same advice.",
            )
        )
        st.text(rows[0]["answer"])
    st.caption(
        t(
            "Это один контрольный пример. По нему нельзя выбрать лучший режим.",
            "A single control cannot establish which mode is best.",
        )
    )
    with st.expander(t("Версии и технические данные", "Versions and technical details")):
        st.text(f"{trial['at']} · {trial['id']}")
        st.caption(
            t(
                "Исходные значения времени в миллисекундах, памяти в КиБ. Тексты сохранены на "
                "языке опыта.",
                "Raw time is in milliseconds and memory in KiB. Recorded text retains the "
                "original language.",
            )
        )
        for k in VARIANTS:
            st.write(g.label(MODES, k))
            for field, value in sorted(by_mode[k].items()):
                st.text(f"{field} · {value}")
    st.caption(
        t(
            "В выгрузке каждому режиму соответствует строка. Значения взяты из выбранного опыта.",
            "Exports contain one row per mode with the recorded values from this trial.",
        )
    )
    a, b = st.columns(2)
    a.download_button(
        t("Скачать CSV", "Download CSV"),
        metrics_csv(rows),
        "metrics.csv",
        "text/csv",
        on_click="ignore",
    )
    b.download_button(
        t("Скачать JSON", "Download JSON"),
        encode(trial).encode(),
        "metrics.json",
        "application/json",
        on_click="ignore",
    )


def show(db: Store, g: Guide) -> None:
    t = g.t
    st.write(
        t(
            "Как три режима отвечают на одно предупреждение об адаптерах в отчёте FastQC?",
            "How do three modes handle the same adapter warning in a FastQC report?",
        )
    )
    folder = directory(db)
    paths = sorted(
        (
            p / "metrics.json"
            for p in folder.iterdir()
            if not p.is_symlink()
            and re.fullmatch("[0-9a-f]{32}", p.name)
            and (p / "metrics.json").is_file()
            and not (p / "metrics.json").is_symlink()
        ),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    memory = "trial-" + db.project
    key = memory + "-" + g.lang
    options = {p.parent.name: p for p in paths}
    if EXAMPLE.is_file():
        options["qc-review"] = EXAMPLE
    new_trial = st.session_state.pop(memory + "-created", None)
    if new_trial in options:
        st.session_state[key] = new_trial
    elif key not in st.session_state and st.session_state.get(memory) in options:
        st.session_state[key] = st.session_state[memory]
    if options:

        def label(value: str) -> str:
            if value == "qc-review":
                return t("Учебный пример M4 · qc-review", "M4 example · qc-review")
            return f"{db.project} · № {len(paths) - paths.index(options[value])} · {value[:8]}"

        selected = st.selectbox(t("Опыт", "Trial"), list(options), format_func=label, key=key)
        st.session_state[memory] = selected
        try:
            trial = load_trial(db, options[selected])
        except (KeyError, ValueError, OSError, TypeError):
            st.warning(
                t(
                    "Не удалось проверить опыт. Выберите другую запись или проведите новый "
                    "контроль.",
                    "Trial verification failed. Choose another record or run a new control.",
                )
            )
        else:
            render(g, trial)
    else:
        st.info(t("Сохранённых сравнений пока нет.", "No comparisons saved yet."))
    with st.container(border=True):
        st.subheader(t("Новый контроль", "New control"))
        st.write(
            t(
                "Три запуска с одним тестовым отчётом в текущем проекте. Два режима используют "
                "локальную модель. Результаты сохранятся отдельно.",
                "Three runs with one test report in this project. Two modes use the local model. "
                "Results are saved separately.",
            )
        )
        ready = bool(db.preference("snapshot"))
        if not ready:
            st.caption(
                t(
                    "Для запуска откройте «База знаний», предложите документы M3, проверьте "
                    "список, подтвердите его и нажмите «Продолжить».",
                    "To run, open Knowledge, propose M3 sources, review the list, confirm and "
                    "select Resume.",
                )
            )
        if st.button(
            t("Сравнить три режима", "Compare three variants"),
            key=db.project + "-compare",
            disabled=not ready,
        ):
            try:
                with st.spinner(t("Проверяем три режима…", "Running three modes…")):
                    result = compare(db)
            except (OSError, ValueError, KeyError):
                st.warning(
                    t(
                        "Проверьте доступ к проекту и утверждённые документы M3.",
                        "Check project access and the approved M3 documents.",
                    )
                )
            else:
                st.session_state[memory + "-created"] = result["id"]
                st.rerun()
