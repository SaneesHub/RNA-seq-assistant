"""Translate recorded engine events into read-only, scoped explanations."""

from html import escape

import panel
import streamlit as st
from guide import FLAGS, STATES, Guide

from rnaseq_assistant.policy import Data, clean
from rnaseq_assistant.qc_advice import trusted
from rnaseq_assistant.store import Store

ORIGINS = {
    "rules": ("Правила", "Rules"),
    "data": ("Вычисления", "Calculations"),
    "model": ("Модель", "Model"),
    "rag": ("Модель с источниками", "Model with sources"),
    "rejected": ("Ответ отклонён", "Answer rejected"),
    "missing": ("Ответ недоступен", "Answer unavailable"),
    "user": ("Решение пользователя", "User decision"),
    "record": ("Данные запуска", "Run record"),
}
REASONS = {
    "unsupported_metric": (
        "Приоритет не подтверждён метриками отчёта.",
        "Report metrics do not support the priority.",
    ),
    "unsupported_citation": ("Источник не прошёл проверку.", "Source verification failed."),
    "unsupported_role": ("Модель неверно указала права агента.", "Incorrect agent permissions."),
    "abstained": ("Модель воздержалась от выбора.", "The model abstained."),
    "no_verified_qc_source": (
        "Нет проверенного источника о полномочиях QC.",
        "No verified source for QC permissions.",
    ),
}
AGENTS = {
    "catalog": "Smart Launch",
    "dataset": "Smart Launch",
    "inputs": "Smart Launch",
    "pipeline": "Smart Launch",
    "qc": "Adaptive QC",
    "de": "Post-DE Interpreter",
    "enrichment": "Post-DE Interpreter",
    "method": "Post-DE Interpreter",
    "report": "Post-DE Interpreter",
    "incident": "Self-Healing",
    "knowledge": "RAG",
    "storage": "Storage",
}


def tag(g: Guide, origin: str) -> None:
    tone = {
        "model": "ai",
        "rag": "ai",
        "rules": "good",
        "data": "blue",
        "rejected": "warm",
        "missing": "amber",
    }.get(origin, "grey")
    panel.html(
        f'<div class="card-head"><span class="tag {tone}">'
        + escape(g.label(ORIGINS, origin))
        + "</span></div>"
    )


def advice_info(result: Data) -> tuple[str, str, list[Data]]:
    """Only citations matching a retrieved document count as sources of an answer."""
    advice = result.get("advice", result)
    support = str(advice.get("support", result.get("advice_status", "")))
    reason = advice.get("rejection", "")
    cited = advice.get("sources", {})
    docs = [
        hit
        for hit in result.get("retrieval", {}).get("hits", [])
        if isinstance(cited, dict)
        and hit.get("source_id") in cited
        and hit.get("url")
        and cited[hit["source_id"]] == hit["url"]
        and ("priority_origin" not in advice or trusted(hit))
    ]
    if (
        support == "fallback"
        or reason
        or support == "unavailable"
        or support.startswith("Unavailable")
    ):
        return (
            "rejected" if result.get("model") else "missing",
            reason or ("abstained" if support == "unavailable" else support),
            [],
        )
    if "priority_origin" in advice and advice["priority_origin"] == "rules":
        return "rules", "", docs
    if result.get("model"):
        return ("rag" if docs else "model"), "", docs
    return "rules", "", docs


def explain_reason(g: Guide, reason: str) -> str:
    if reason in REASONS:
        return g.label(REASONS, reason)
    return g.t(
        "Нет проверенного ответа. Проверьте локальный сервер и индекс.",
        "No verified answer. Check the local server and index.",
    )


def explain_advice(g: Guide, result: Data) -> None:
    t = g.t
    origin, reason, cited = advice_info(result)
    advice = result.get("advice", result)
    tag(g, origin)
    if reason:
        message = explain_reason(g, reason)
        if advice.get("priority_origin") == "rules":
            message += t(" Показаны правила QC.", " Showing QC rules.")
        st.warning(message)
    if not reason and "priority_origin" in advice:
        st.write(
            t("Приоритет определили правила.", "Rules set the priority.")
            if advice["priority_origin"] == "rules"
            else t("Выбор модели проверен по отчёту.", "Model choice checked against the report.")
        )
    elif origin in ("model", "rag"):
        st.caption(
            t(
                "Консультация требует проверки. Ссылки не гарантируют верность вывода.",
                "Review the suggestion. Citations do not establish that it is correct.",
            )
        )
    if advice.get("answer") and (not reason or "priority_origin" in advice):
        st.text(clean(advice["answer"]))
    if advice.get("citation_scope") and cited:
        st.caption(
            t(
                "ТЗ 0.2, раздел 4.2 подтверждает только полномочия агента QC.",
                "Requirements 0.2 section 4.2 covers QC permissions only.",
            )
        )
    hits = result.get("retrieval", {}).get("hits", [])
    for hit in hits:
        kind = (
            t("Указан в ответе", "Cited") if hit in cited else t("Найден при поиске", "Retrieved")
        )
        st.caption(kind)
        st.text(
            clean(
                " · ".join(str(hit[k]) for k in ("title", "version", "author", "url") if k in hit)
            )
        )
        if hit in cited and hit.get("excerpt"):
            st.text(clean(hit["excerpt"][:400]))
    if model := result.get("model"):
        st.caption(t("Модель", "Model") + " · " + str(model.get("request", {}).get("model", "—")))
        if model.get("duration_ns") is not None:
            st.caption(t("Время модели", "Model time") + f" · {model['duration_ns'] / 1e9:.2f} s")
    if filtered := result.get("retrieval", {}).get("filtered_count"):
        st.caption(t("Отсеяно документов", "Documents filtered") + f" · {filtered}")


def summary(g: Guide, action: str, out: Data) -> str:
    """Summarize available observations, keeping zero counts distinct from missing ones."""
    t = g.t
    if action == "catalog.search" and "candidates" in out:
        n = len(out["candidates"])
        return t(f"Найдено серий · {n}.", f"Studies found · {n}.")
    if action == "dataset.select" and "dataset" in out:
        return t("Выбраны данные", "Selected dataset") + " · " + str(out["dataset"])
    if action == "pipeline.run" and "observed" in out:
        n = len(out["observed"])
        return t(f"В таблице образцов · {n}.", f"Samples in the table · {n}.") + (
            t(" Состав изменился.", " Sample mismatch.") if out.get("blocked") else ""
        )
    if action == "qc.review" and "samples" in out:
        samples = out["samples"]
        n = len(samples)
        issues = sum(bool(s.get("outstanding")) for s in samples)
        text = t(
            f"Проверено образцов · {n}. С замечаниями · {issues}.",
            f"Samples reviewed · {n}. With issues · {issues}.",
        )
        if not out.get("comparison"):
            text += t(" Нет сопоставимых данных до и после.", " No comparable before/after data.")
        priority = out.get("advice", {}).get("priority")
        if priority and priority != "none":
            text += t(" В первую очередь · ", " Check first · ") + g.label(FLAGS, priority) + "."
        return text
    if action in ("de.compute", "de.import") and "genes" in out:
        fields = [
            (t("Строк", "Rows"), "genes"),
            (t("Прошли отбор", "Selected"), "selected"),
            (t("В рейтинге", "Ranked"), "ranked"),
        ]
        return " · ".join(
            f"{label} {out[key]}" for label, key in fields if out.get(key) is not None
        )
    if action == "method.choose" and out.get("method"):
        return t("Метод", "Method") + " · " + str(out["method"])
    if action == "enrichment.run":
        counts = [
            str(row.get("database", ""))
            + " · "
            + str(row["significant"])
            + " / "
            + str(row["tested_sets"])
            for row in out.get("sources", [])
            if "significant" in row and "tested_sets" in row
        ]
        if counts:
            return t(
                "Значимые наборы из проверенных · ", "Significant sets out of tested · "
            ) + ", ".join(counts)
    if action == "incident.diagnose" and "category" in out:
        return (
            t("Категория", "Category")
            + " · "
            + str(out["category"])
            + (
                t(". Перезапуска не было.", ". No restart occurred.")
                if out.get("diagnostic_only")
                else ""
            )
        )
    if action == "report.render" and out.get("reports"):
        return t("Отчёт собран.", "Report generated.")
    if action == "knowledge.refresh" and out.get("snapshot"):
        return t("Снимок обновлён.", "Snapshot updated.")
    if action == "storage.delete" and "removed" in out:
        return t("Объект удалён.", "Item removed.")
    if out.get("partial"):
        return t("Получена часть результатов.", "Partial results available.")
    return t("Шаг завершён.", "Step completed.")


def calls(events: list[Data]) -> list[Data]:
    """Pair starts with receipts within each plan revision, never infer work from the plan."""
    rows: list[Data] = []
    revision = 1
    study: Data = {}
    pending: dict[tuple[int, str], Data] = {}
    for event in events:
        h, p = event["event"], event["payload"]
        kind, status = h["type"], h["outcome"]
        if kind == "policy" and "arguments" in p:
            study = p["arguments"].get("study") or {}
        if kind == "state":
            revision = p.get("revision", revision)
        if kind != "tool":
            continue
        key = (revision, h["step_id"])
        if status == "start":
            row = dict(
                action=p["action"],
                at=h["at"],
                step=h["step_id"],
                study=study,
                revision=revision,
                outcome="start",
                payload={},
            )
            pending[key] = row
            rows.append(row)
        elif key in pending and pending[key]["action"] == p["action"]:
            pending.pop(key).update(outcome=status, payload=p)
    return rows


def journal(db: Store, g: Guide, r: Data) -> None:
    t = g.t
    st.subheader(t("Работа агентов", "Agent activity"), anchor=False)
    try:
        events = db.replay(r["id"])
    except (OSError, ValueError, KeyError):
        st.warning(
            t(
                "Журнал неполный или не прошёл сверку. Обновите запись после завершения шага.",
                "Log missing or inconsistent. Refresh after the step completes.",
            )
        )
        return
    rows = calls(events)
    if not rows:
        st.info(t("В журнале пока нет вызовов инструментов.", "No tool calls recorded yet."))
    else:
        st.caption(
            t(
                "Память — накопленный пик процесса Python, без Docker и сервера модели.",
                "Memory is the Python process peak so far, excluding Docker and the model server.",
            )
        )
    for row in reversed(rows):
        action = row["action"]
        payload = row["payload"]
        agent = AGENTS.get(action.split(".")[0], "Supervisor")
        if action == "knowledge.lookup" and not payload.get("result", {}).get("retrieval"):
            agent = t("Консультация", "Consultation")
        title = g.action(action, row["study"])
        with st.expander(f"{agent} · {title}"):
            st.text(f"{row['at'][:19]} UTC · {action} · {row['step']} · v{row['revision']}")
            if row["outcome"] == "start":
                st.info(
                    t(
                        "Вызов начат. Подтверждённого итога пока нет.",
                        "Call started. No confirmed outcome yet.",
                    )
                )
            elif row["outcome"] == "error":
                st.error(
                    t("Ошибка инструмента", "Tool error") + " · " + str(payload.get("error", "—"))
                )
                if r["state"] == "FAILED" and row["revision"] == r["revision"]:
                    st.text(clean(r["reason"]))
            else:
                result = payload["result"]
                if action != "knowledge.lookup":
                    tag(
                        g,
                        "data"
                        if action in ("de.compute", "de.import", "qc.review", "enrichment.run")
                        else "record",
                    )
                    st.text(summary(g, action, result))
                if any(
                    k in result for k in ("advice", "advice_status", "model", "retrieval", "answer")
                ):
                    explain_advice(g, result)
                if payload.get("elapsed_ms") is not None:
                    st.caption(t("Время шага", "Step time") + f" · {payload['elapsed_ms']} ms")
                if payload.get("peak_rss_kib") is not None:
                    st.caption(
                        t("Пик памяти", "Peak memory")
                        + f" · {payload['peak_rss_kib'] / 1024:.1f} MiB"
                    )
    with st.expander(t("Решения и события", "Decisions and events")):
        for event in reversed(events):
            h, p = event["event"], event["payload"]
            if h["type"] == "approval":
                tag(g, "user")
                choice = p.get("decision", p.get("choice", ""))
                note = {
                    "approve": t("Подтверждено", "Approved"),
                    "reject": t("Отклонено", "Rejected"),
                }.get(choice, choice)
                if p.get("via"):
                    note += " · " + p["via"]
            elif h["type"] == "state":
                note = g.label(STATES, p["after"])
                if p["after"] in ("FAILED", "PAUSED", "RECONCILING"):
                    reason = p.get("reason", "")
                    note += " · " + {
                        "reject": t("Вы отказались", "You declined"),
                        "scope changed": t("Изменились условия", "Conditions changed"),
                        "uncertain effect": t("Нет подтверждения результата", "Uncertain outcome"),
                    }.get(reason, reason)
            else:
                continue
            st.text(clean(f"{h['at'][:19]} UTC · {note}"))
