"""One session conversation. Chat cannot approve or advance the selected study."""

import re
from collections.abc import Callable
from uuid import uuid4

import evidence
import panel
import streamlit as st
from guide import STATES, TASKS, Guide

from rnaseq_assistant.engine import Engine
from rnaseq_assistant.policy import Data, Plan, clean
from rnaseq_assistant.qc_advice import role_query
from rnaseq_assistant.store import Store
from rnaseq_assistant.supervisor import route

TASK = {
    "adaptive_qc": "qc",
    "self_healing": "incident",
    "smart_launch": "search",
    "post_de": "post_de",
}
DECISION = re.compile(
    r"(?i)\b(да|нет|соглас\w*|подтверж\w*|подтвер\w*|разрешаю|одобря\w*|отклон\w*|"
    r"продолж\w*|утверж\w*|ок|yes|no|ok|approve\w*|reject\w*|confirm\w*|resume|continue)\b"
)


def session(project: str) -> Data:
    """Drop the conversation and draft reference at project boundaries."""
    key = "ui4-conversation"
    if st.session_state.get(key, {}).get("project") != project:
        for suffix in ("", "-draft"):
            st.session_state.pop(project + "-form-chat" + suffix, None)
        st.session_state[key] = {"project": project, "messages": [], "active": "", "drawer": ""}
    state: Data = st.session_state[key]
    return state


def observed(run: Data) -> dict[str, Data]:
    return {
        s["action"]: v
        for s, v in zip(run["plan"]["steps"], run["outputs"], strict=False)
        if not v.get("skipped")
    }


def step(g: Guide, r: Data) -> str:
    state = g.label(STATES, r["state"])
    if r.get("block") and r["state"] == "WAITING":
        return state + g.t(" · Состав образцов", " · Sample list")
    if r["state"] == "PREVIEWED" or r["cursor"] >= len(r["plan"]["steps"]):
        return state
    current = r["plan"]["steps"][r["cursor"]]["action"]
    return state + " · " + g.action(current, r["plan"].get("study") or {})


def next_step(g: Guide, r: Data) -> str:
    t = g.t
    if r["state"] == "WAITING" and r.get("block"):
        return t(
            "Список образцов изменился. Сверьте расхождения перед решением.",
            "Sample list changed. Check discrepancies before deciding.",
        )
    actions = {
        "PREVIEWED": t(
            "Это план. Ничего не выполнялось. Проверьте условия перед стартом.",
            "Preview only. Nothing ran. Check the settings before starting.",
        ),
        "WAITING": t(
            "Проверьте вопрос в обзоре. Можно подтвердить выбор, отложить или отклонить. "
            "После подтверждения выполнение ждёт отдельного нажатия «Продолжить».",
            "Review the question. Confirm, defer or reject. Resume is a separate action.",
        ),
        "READY": t(
            "Нажмите «Продолжить» в обзоре, когда будете готовы.",
            "Select Resume in Overview when ready.",
        ),
        "RUNNING": t(
            "Дождитесь результата. Не создавайте повторную попытку.",
            "Wait for the result. Avoid starting another attempt.",
        ),
        "RECONCILING": t(
            "Исход шага неизвестен. Сверьте журнал и файлы до повтора.",
            "The outcome is uncertain. Check logs and files before retrying.",
        ),
        "PAUSED": t(
            "Работа приостановлена. Для других условий подготовьте новый план.",
            "Paused. Prepare a new plan to change the settings.",
        ),
        "CANCELLED": t("Исследование остановлено.", "This study was stopped."),
        "FAILED": t(
            "Проверьте причину остановки в обзоре и журнале.",
            "Check Overview and Log for the cause.",
        ),
        "PARTIAL": t(
            "Откройте результаты и проверьте ограничения.",
            "Review the available results and limitations.",
        ),
        "SUCCEEDED": t(
            "Итоги доступны во вкладке «Результаты».", "Open Results to see the findings."
        ),
    }
    message = actions.get(r["state"], "")
    if r["reason"] == "approve":
        message = t("Выбор сохранён. ", "Choice saved. ") + message
    if r["reason"] == "reject":
        message = t("Отказ сохранён. ", "Rejection recorded. ") + message
    return step(g, r) + ". " + message


def suggestions(g: Guide, r: Data | None) -> list[str]:
    t = g.t
    if not r:
        return [
            t("Найди исследования в GEO", "Find studies in GEO"),
            t("Проверить качество образцов", "Check read quality"),
            t("Разобрать таблицу DESeq2", "Interpret a DESeq2 table"),
            t("Разобрать ошибку программы", "Diagnose a tool error"),
        ]
    outputs = observed(r)
    items = [t("Что дальше?", "What comes next?"), t("Что уже выполнено?", "What ran so far?")]
    if "qc.review" in outputs:
        items.append(t("Что показала проверка качества?", "What did QC find?"))
        items.append(t("Менял ли агент QC файлы FASTQ?", "Did QC modify FASTQ files?"))
    if {"de.compute", "de.import"} & outputs.keys():
        items.append(t("Сколько генов прошло отбор?", "How many genes passed selection?"))
    if r["plan"]["study"]["task"] in ("fit", "post_de", "study"):
        items.append(t("Какой метод в плане?", "Which method is planned?"))
    if any("advice" in x or "advice_status" in x for x in outputs.values()):
        items.append(t("Кто дал рекомендацию?", "Who made the recommendation?"))
    return items


def reply(g: Guide, text: str, r: Data | None) -> Data:
    """Return a local answer or a draft route. Never interpret consent as an action."""
    t = g.t

    def answer(body: str, origin: str = "rules", **extra: object) -> Data:
        return dict(body=body, origin=origin, **extra)

    if DECISION.search(text):
        return answer(
            t(
                "Сообщение не меняет решение. Используйте кнопки в карточке исследования.",
                "Chat cannot change a decision. Use the buttons in the study record.",
            ),
            blocked=True,
        )
    if role_query(text):
        return answer(
            t(
                "Агент QC читает отчёты. Он не меняет FASTQ и не исключает образцы. "
                "Это ограничение описано в ТЗ 0.2, раздел 4.2.",
                "QC reads reports. It cannot change FASTQ or exclude samples. "
                "See requirements 0.2, section 4.2.",
            )
        )
    if not r and any(
        x in text.casefold()
        for x in ("m4ui", "повторить опыт", "учебный опыт", "repeat study", "guided study")
    ):
        return answer(
            t(
                "Откройте готовый отчёт для просмотра. Для повтора откройте план в demo4. Вы "
                "сами решите, начинать ли расчёт.",
                "Open the saved report to view it. To repeat the study, review the plan in "
                "demo4. You decide whether to start.",
            ),
            guide_example=True,
        )
    if not r:
        try:
            task = TASK[route(text, True).entry]
        except (ValueError, KeyError):
            return answer(
                t(
                    "Опишите одну задачу или выберите пример выше.",
                    "Describe one task or choose a suggestion above.",
                )
            )
        return answer(
            t("Предлагаю сценарий «", "Suggested task · ")
            + g.label(TASKS, task)
            + t(
                "». Проверьте поля и посмотрите план.", ". Review the fields and preview the plan."
            ),
            task=task,
        )
    outputs = observed(r)
    q = r["plan"]["study"]
    if re.search(
        r"дальше|этап|следующ|почему останов|статус|пауза|next|status|paused|current step",
        text,
        re.I,
    ):
        return answer(next_step(g, r), "record")
    if re.search(r"выполн|сделан|запускал|ran so far|completed|already run", text, re.I):
        if not outputs:
            return answer(t("Завершённых шагов пока нет.", "No completed steps yet."), "record")
        return answer(
            "\n".join(
                g.action(k, q) + " · " + evidence.summary(g, k, v) for k, v in outputs.items()
            ),
            "record",
        )
    if re.search(r"рекоменд|совет|источник|recommend|advice|sources?", text, re.I):
        notes = []
        for action, result in outputs.items():
            if "advice" in result or "advice_status" in result:
                origin, reason, _ = evidence.advice_info(result)
                note = g.action(action, q) + " · " + g.label(evidence.ORIGINS, origin)
                if reason:
                    note += ". " + evidence.explain_reason(g, reason)
                    if result.get("advice", {}).get("priority_origin") == "rules":
                        note += t(" Приоритет задали правила.", " Rules set the priority.")
                notes.append(note)
        return answer(
            "\n".join(notes) or t("Рекомендации ещё нет.", "No advice recorded."), "record"
        )
    if re.search(r"качеств|\bqc\b|fastqc|multiqc|quality", text, re.I):
        if "qc.review" in outputs:
            return answer(evidence.summary(g, "qc.review", outputs["qc.review"]), "data")
        return answer(
            t("В этом запуске ещё нет отчёта QC.", "No QC result for this run yet."), "record"
        )
    if re.search(r"метод|gsea|\bora\b|method", text, re.I) and q["task"] in (
        "study",
        "fit",
        "post_de",
    ):
        method = q["method"]
        desc = (
            t("Проверяется полный рейтинг генов.", "Uses the full gene ranking.")
            if method == "GSEA"
            else t(
                "Сопоставляются отобранные гены и фон.",
                "Compares selected genes with a background.",
            )
        )
        return answer(t("В плане · ", "Planned · ") + method + ". " + desc, "record")
    if re.search(r"ген|отбор|genes?|selection|ranked", text, re.I):
        for action in ("de.compute", "de.import"):
            if action in outputs:
                return answer(
                    q["contrast"] + " · " + evidence.summary(g, action, outputs[action]), "data"
                )
        return answer(
            t("Данных об отборе генов пока нет.", "Gene selection results are not available."),
            "record",
        )
    return answer(
        t(
            "В сохранённых данных нет точного ответа. Выберите вопрос по этому шагу.",
            "No exact answer in this record. Try a question about this step.",
        )
    )


def consult(db: Store, g: Guide, query: str, r: Data | None) -> Data:
    """Log an explicit, independent local knowledge request through the shared engine."""
    if r:
        if (
            r["project"] != db.project
            or r["state"] == "PREVIEWED"
            or db.get(r["id"])["version"] != r["version"]
        ):
            raise ValueError("Stale study")
        # No sample labels, file paths, study title or prior conversation enter the prompt.
        query = query + "\n" + model_context(r)
    args = dict(
        query=query, locale=g.lang, variant="llm_rag" if db.preference("snapshot") else "llm"
    )
    plan = Plan.model_validate({"steps": [{"action": "knowledge.lookup", "args": args}]})
    engine = Engine(db)
    return engine.resume(engine.prepare(plan)["id"])


def model_context(r: Data) -> str:
    q = r["plan"]["study"]
    fields = [q["task"], r["state"], f"{r['cursor']}/{len(r['plan']['steps'])}"]
    for action, out in observed(r).items():
        if action in ("de.compute", "de.import"):
            fields.extend(
                f"{k}={out[k]}"
                for k in ("genes", "selected", "ranked")
                if isinstance(out.get(k), int)
            )
    return " · ".join(fields)


def interact(db: Store, g: Guide, r: Data | None, location: str) -> Data | None:
    t = g.t
    state = session(db.project)
    scope = r["scope"] if r else "general"
    version = r["version"] if r else 0
    key = f"{db.project}-{location}-{scope}-{version}"
    if r:
        st.text(panel.name_of(db, g, r))
        st.caption(step(g, r))
    st.caption(
        t(
            "Ответы по умолчанию локальные. Чат не подтверждает и не запускает исследование.",
            "Local answers by default. Chat cannot approve or start a study.",
        )
    )
    selected = None
    with st.container(horizontal=True):
        for i, suggestion in enumerate(suggestions(g, r)):
            if st.button(suggestion, key=key + f"-ask-{i}"):
                selected = suggestion
    history = state["messages"]
    visible = [m for m in history if m["scope"] == scope]
    with st.container(height=320 if len(visible) > 1 else "content", border=False):
        for msg in visible:
            with st.chat_message("user"):
                st.text(msg["question"])
            with st.chat_message("assistant"):
                if msg["version"] != version:
                    st.caption(t("Ответ на предыдущем этапе", "Answer from an earlier step"))
                evidence.tag(g, msg["origin"])
                st.text(msg["body"])
                if "consultation" in msg:
                    show_consultation(db, g, msg["consultation"])
    typed = st.chat_input(
        t("Задайте вопрос", "Ask a question")
        if r
        else t("Опишите одну задачу", "Describe a single task"),
        key=key + "-input",
        max_chars=1500,
    )
    if selected or typed:
        query = str(clean(selected or typed)).strip()
        if query:
            response = reply(g, query, r)
            if not r:
                st.session_state.pop(db.project + "-form-chat", None)
            history.append(
                dict(id=uuid4().hex, scope=scope, version=version, question=query, **response)
            )
            state["messages"] = history[-16:]
            st.rerun()
    if not visible:
        return None
    last: Data = visible[-1]
    if last["version"] != version:
        return None
    if (
        not last.get("blocked")
        and not last.get("task")
        and "consultation" not in last
        and (not r or r["state"] != "PREVIEWED")
    ):
        with st.expander(t("Дополнительно · локальная модель", "Optional · local model")):
            st.caption(
                t(
                    "В журнале появится отдельная консультация. Модель получит последний вопрос.",
                    "Logs a separate consultation. The model receives your latest question.",
                )
            )
            if r:
                st.caption(t("Дополнительные данные", "Also included") + " · " + model_context(r))
            st.caption(
                t("Поиск по снимку проекта", "Uses project snapshot")
                if db.preference("snapshot")
                else t("Без поиска документов", "Without document retrieval")
            )
            if st.button(t("Спросить Ollama", "Ask Ollama"), key=key + "-llm-" + last["id"]):
                try:
                    result = consult(db, g, last["question"], r)
                except (ValueError, OSError):
                    st.warning(
                        t(
                            "Обновите запись и проверьте доступность модели.",
                            "Refresh the record and check model availability.",
                        )
                    )
                else:
                    last["consultation"] = result["id"]
                    st.rerun()
    return last


def show_consultation(db: Store, g: Guide, rid: str) -> None:
    t = g.t
    lookup = db.get(rid)
    st.caption(t("Отдельная консультация", "Separate consultation"))
    if lookup["state"] != "SUCCEEDED" or not lookup["outputs"]:
        evidence.tag(g, "missing")
        st.info(
            t(
                "Получить проверенный ответ не удалось. Локальные пояснения доступны.",
                "No verified model answer. Local guidance remains available.",
            )
        )
        return
    evidence.explain_advice(g, lookup["outputs"][0])


def drawer(db: Store, g: Guide, r: Data, number: str, open_chat: Callable[..., None]) -> None:
    t = g.t
    state = session(db.project)
    rid = r["id"]
    if st.button(t("Спросить об исследовании", "Ask about this study"), key="ui4-open-" + rid):
        state["drawer"] = rid
        state["active"] = rid
    if state["drawer"] != rid:
        state["drawer"] = ""
        return
    with st.container(key="ui4-drawer"):
        if st.button(t("Закрыть панель", "Close panel"), key="ui4-close-" + rid):
            state["drawer"] = ""
            st.rerun()
        st.subheader(t("Ассистент", "Assistant") + " · " + number, anchor=False)
        interact(db, g, r, "drawer")
        st.button(
            t("Открыть в ассистенте", "Open in Assistant"),
            on_click=open_chat,
            args=(1,),
            key="ui4-full-" + rid,
        )
