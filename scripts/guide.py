"""Display-only descriptions for the shared execution plan. No tool dispatch here."""

from dataclasses import dataclass
from html import escape

import streamlit as st

from rnaseq_assistant.doctor import project_quota
from rnaseq_assistant.policy import GRANT, Data

STATES = {
    "PREVIEWED": ("Предпросмотр", "Preview"),
    "WAITING": ("Нужно ваше решение", "Decision needed"),
    "READY": ("Можно продолжить", "Ready to continue"),
    "RUNNING": ("Выполняется", "In progress"),
    "PAUSED": ("Приостановлено", "Paused"),
    "FAILED": ("Не удалось завершить", "Could not complete"),
    "PARTIAL": ("Частичный результат", "Partial results"),
    "SUCCEEDED": ("Готово", "Complete"),
    "CANCELLED": ("Остановлено", "Stopped"),
    "RECONCILING": ("Нужна проверка", "Review needed"),
}
TASKS = {
    "study": ("От данных до отчёта", "From data to report"),
    "search": ("Найти исследования в GEO", "Find studies in GEO"),
    "launch": ("Подготовить данные GSE66666", "Prepare GSE66666 data"),
    "qc": ("Проверить качество образцов", "Review sample quality"),
    "post_de": ("Разобрать таблицу различий", "Interpret a results table"),
    "fit": ("Сравнить две группы", "Compare two groups"),
    "incident": ("Разобрать ошибку", "Diagnose an error"),
}
ACTIONS = {
    "catalog.search": ("Найти подходящие исследования", "Find matching studies"),
    "dataset.select": ("Выбрать данные для сравнения", "Choose the data to compare"),
    "inputs.acquire": (
        "Проверить файлы и подготовить список образцов",
        "Check files and list samples",
    ),
    "pipeline.run": ("Обработать данные и сверить образцы", "Process data and verify samples"),
    "qc.review": ("Проверить качество каждого образца", "Review each sample’s quality"),
    "de.compute": (
        "Сравнить активность генов в двух группах",
        "Compare gene activity across groups",
    ),
    "de.import": ("Проверить таблицу различий", "Check the results table"),
    "method.choose": ("Выбрать способ анализа функций", "Choose how to assess gene functions"),
    "enrichment.run": (
        "Найти общие функции изменившихся генов",
        "Find shared functions of affected genes",
    ),
    "report.render": ("Собрать отчёт и графики", "Prepare the report and charts"),
    "incident.diagnose": ("Определить причину ошибки", "Identify the cause of the error"),
    "knowledge.refresh": ("Обновить базу знаний", "Update the knowledge base"),
    "knowledge.lookup": ("Проверить источники и ответить", "Check sources and answer"),
    "storage.delete": ("Удалить выбранный файл", "Delete the selected file"),
}
PIPELINES = {
    "reuse": ("Использовать готовые данные Salmon", "Use existing Salmon data"),
    "nextflow": ("Обработать местные файлы заново", "Reprocess local files"),
    "acquire": ("Скачать и обработать данные заново", "Download and process data again"),
}
ADVISORS = {
    "baseline": ("По правилам, без модели", "Rules only, no model"),
    "llm": ("Локальная модель", "Local model"),
    "llm_rag": ("Локальная модель с поиском по документам", "Local model with document search"),
}
METHODS = {
    "GSEA": ("GSEA · проверить весь рейтинг генов", "GSEA · use the full gene ranking"),
    "ORA": ("ORA · проверить отобранные гены", "ORA · use the selected genes"),
}
FLAGS = {
    "per_base_sequence_content": ("Состав по позициям", "Base composition"),
    "sequence_length_distribution": ("Длина прочтений", "Read length"),
    "per_base_sequence_quality": ("Качество по позициям", "Base quality"),
    "sequence_duplication_levels": ("Повторяющиеся прочтения", "Repeated reads"),
    "adapter_content": ("Остатки адаптеров", "Adapter content"),
    "overrepresented_sequences": ("Частые последовательности", "Frequent sequences"),
    "per_sequence_gc_content": ("Состав GC", "GC content"),
}


@dataclass(frozen=True)
class Guide:
    lang: str

    def t(self, ru: str, en: str) -> str:
        return ru if self.lang == "ru" else en

    def label(self, table: dict[str, tuple[str, str]], key: str) -> str:
        return self.t(*table.get(key, (key, key)))

    def title(self, r: Data) -> str:
        q = r["plan"].get("study")
        if q:
            title = self.label(TASKS, q["task"])
            if q["task"] in ("launch", "study"):
                title += " · GSE66666" if q["task"] == "study" else ""
            elif q["task"] in ("post_de", "fit"):
                title += " · " + q["contrast"]
            return title
        return self.label(ACTIONS, r["plan"]["steps"][0]["action"])

    def action(self, action: str, q: Data) -> str:
        if action == "catalog.search" and q and not q.get("live"):
            return self.t(
                "Открыть сохранённую карточку исследования", "Read the saved study record"
            )
        if action == "pipeline.run" and q.get("pipeline") == "reuse":
            return self.t(
                "Сверить образцы в готовой таблице", "Verify samples in the existing table"
            )
        if action == "inputs.acquire" and q.get("pipeline") == "acquire":
            return self.t("Скачать и проверить файлы", "Download and verify the files")
        return self.label(ACTIONS, action)

    def steps(self, r: Data) -> None:
        t = self.t
        steps = r["plan"]["steps"]
        q = r["plan"].get("study") or {}
        lines = []
        for i, s in enumerate(steps):
            action = s["action"]
            tag = ""
            color = "planned"
            number = str(i + 1)
            if i < r["cursor"]:
                skipped = r["outputs"][i].get("skipped")
                tag = t("Пропущено", "Skipped") if skipped else t("Готово", "Done")
                number = "–" if skipped else "✓"
                color = "done"
            elif i == r["cursor"] and r["state"] != "PREVIEWED":
                tag = self.label(STATES, r["state"])
                color = "current"
            elif action in GRANT:
                tag = t("Ваше решение", "Your decision")
            label = escape(self.action(action, q))
            lines.append(
                f'<li class="{color}"><b>{number}</b><span>{label}</span>'
                f"<small>{escape(tag)}</small></li>"
            )
        st.markdown('<ol class="study-plan">' + "".join(lines) + "</ol>", unsafe_allow_html=True)

    def settings(self, q: Data) -> None:
        t = self.t
        task = q["task"]
        if q.get("question"):
            st.text(t("Запрос · ", "Question · ") + q["question"])
        if task in ("study", "launch", "search"):
            st.write(
                t("Поиск по открытым данным NCBI", "Search public NCBI records")
                if q["live"]
                else t("Сохранённая серия GSE66666", "Saved study GSE66666")
            )
        if task in ("study", "launch"):
            st.write(self.label(PIPELINES, q["pipeline"]))
            if q["approved_ids"]:
                st.text(
                    t("Пересмотренный состав · ", "Revised samples · ")
                    + ", ".join(q["approved_ids"])
                )
            else:
                st.write(
                    t(
                        "6 образцов растения Arabidopsis · 3 изменённых и 3 контрольных",
                        "6 Arabidopsis plant samples · 3 mutant and 3 control",
                    )
                )
        if task in ("study", "fit", "post_de"):
            st.text(t("Сравнение · ", "Comparison · ") + q["contrast"])
            st.write(self.label(METHODS, q["method"]))
            if q["effect"] == 1 and q["alpha"] == 0.05:
                st.caption(
                    t(
                        "В список попадут гены с различием минимум вдвое и "
                        "со скорректированным p меньше 0,05.",
                        "The gene list requires at least a twofold change and "
                        "adjusted p below 0.05.",
                    )
                )
            else:
                st.caption(f"adjusted p < {q['alpha']} · |log₂FC| ≥ {q['effect']}")
            if q["method"] == "GSEA":
                st.caption(
                    t("Перестановки", "Permutations")
                    + f" · {q['permutations']}  /  "
                    + t("Зерно", "Seed")
                    + f" · {q['seed']}"
                )
        if task == "post_de":
            st.text(
                q["source"]
                + " · "
                + (
                    t("полная таблица", "full table")
                    if q["complete"]
                    else t("частичная таблица", "partial table")
                )
            )
        if task == "incident":
            st.text(t("Инструмент · ", "Tool · ") + q["tool"])
        if task not in ("search", "launch"):
            st.write(self.label(ADVISORS, q["advice"]))
        for name, ru, en in [
            ("before", "До обработки", "Before processing"),
            ("after", "После обработки", "After processing"),
            ("table", "Таблица", "Table"),
            ("matrix", "Экспрессия", "Expression"),
            ("background", "Фон", "Background"),
            ("design_file", "Группы", "Groups"),
            ("reactome", "Аннотации", "Annotations"),
            ("metadata", "Описание", "Metadata"),
            ("log", "Журнал", "Log"),
        ]:
            value = q.get(name)
            if value:
                st.text(
                    t(ru, en) + " · " + (", ".join(value) if isinstance(value, list) else value)
                )

    def forecast(self, q: Data) -> None:
        quota = project_quota() / 1e9
        t = self.t
        task = q["task"]
        if task in ("study", "launch"):
            gb = {"reuse": 1, "nextflow": 8, "acquire": 18}[q["pipeline"]]
            st.write(
                t(
                    f"Резерв на диске · {gb} ГБ из квоты {quota:g} ГБ. При старте проверим "
                    "место и входные файлы. Поддерживается только GSE66666.",
                    f"Disk reserve · {gb} GB of {quota:g} GB. Space and inputs will be "
                    "checked on start. Only GSE66666 is supported.",
                )
            )
        else:
            st.caption(
                t(
                    f"Квота проекта {quota:g} ГБ. Точный объём и время пока неизвестны.",
                    f"Project quota {quota:g} GB. Size and duration are unknown.",
                )
            )
        if q["live"] or q["pipeline"] == "acquire":
            st.caption(t("При выполнении потребуется сеть.", "Execution will need network access."))
        if task in ("study", "post_de", "fit"):
            st.write(
                t(
                    "Ожидается отчёт о различиях между группами. Доступность анализа "
                    "функций и графиков зависит от данных.",
                    "Expect a comparison report. Functional analysis and plots depend "
                    "on available data.",
                )
            )
        elif task == "qc":
            st.write(
                t(
                    "Получите оценку качества. Исходные файлы останутся без изменений.",
                    "Expect a quality assessment. Source files stay unchanged.",
                )
            )
        elif task == "incident":
            st.write(
                t(
                    "Получите разбор ошибки. Автоматического перезапуска нет.",
                    "Expect a diagnosis without an automatic restart.",
                )
            )
        elif task == "search":
            st.write(
                t(
                    "Получите список подходящих серий, если они найдутся.",
                    "Expect a list of matching studies, if available.",
                )
            )
        else:
            st.write(
                t("Получите результат сверки образцов.", "Expect a sample verification result.")
            )

    def decision(self, r: Data) -> None:
        t = self.t
        step = r["plan"]["steps"][r["cursor"]]
        action = step["action"]
        args = step["args"]
        q = r["plan"].get("study") or {}
        st.subheader(self.action(action, q))
        if action == "dataset.select":
            st.caption(
                t(
                    "Источник выбора · параметры плана. Для других данных подготовьте новый план.",
                    "Source · study settings. Prepare a new plan to use different data.",
                )
            )
        if action == "dataset.select" and q.get("task") in ("study", "launch"):
            st.write(
                t(
                    "Взять серию GSE66666? Проверим состав образцов и качество входных файлов.",
                    "Use study GSE66666? We will verify the samples and input files.",
                )
            )
            if q["approved_ids"]:
                st.text(
                    t("Согласуйте изменённый состав · ", "Review revised samples · ")
                    + ", ".join(q["approved_ids"])
                )
            else:
                st.write(
                    t(
                        "**athb1-1** · 3 образца с изменённым геном  "
                        "\n**WT** · 3 контрольных образца",
                        "**athb1-1** · 3 mutant samples  \n**WT** · 3 control samples",
                    )
                )
            st.write(self.label(PIPELINES, q["pipeline"]))
            if q["task"] == "study":
                st.caption(self.label(ADVISORS, q["advice"]))
            with st.expander(t("Проверить все параметры", "Review all settings")):
                self.settings(q)
            if q["pipeline"] == "acquire":
                st.warning(
                    t(
                        "Будут скачаны данные и запущен Nextflow. Резерв 18 ГБ.",
                        "Downloads and Nextflow will start. Allow 18 GB.",
                    )
                )
            elif q["pipeline"] == "nextflow":
                st.warning(
                    t("Будет запущен Nextflow. Резерв 8 ГБ.", "Nextflow will run. Allow 8 GB.")
                )
            else:
                st.caption(
                    t(
                        "Повторного скачивания и запуска Nextflow нет. Резерв 1 ГБ.",
                        "No new download or Nextflow run. Allow 1 GB.",
                    )
                )
            if q["task"] == "study":
                st.write(
                    t(
                        "После продолжения программа сравнит группы и остановится перед "
                        "анализом функций генов.",
                        "After you resume, the app will compare groups and pause before "
                        "assessing gene functions.",
                    )
                )
        elif action == "dataset.select" and q:
            self.settings(q)
            st.write(
                t(
                    "Разрешить расчёт по этой таблице и описанию групп?",
                    "Run the analysis on this table and group design?",
                )
            )
        elif action == "dataset.select":
            st.write(
                t(
                    "Сохранить выбор GSE66666? Загрузка и вычисления не начнутся.",
                    "Save the GSE66666 selection? No downloads or analysis will run.",
                )
            )
        elif action == "method.choose" and q:
            cap = r["outputs"][-1]
            st.write(t("Подтвердить метод из плана?", "Confirm the planned method?"))
            st.caption(
                t(
                    "Доступность методов проверена по таблице различий. Для смены "
                    "метода нужен новый план.",
                    "Eligibility uses the results table. Switching methods requires a new plan.",
                )
            )
            st.write(self.label(METHODS, q["method"]))
            if q["method"] == "GSEA":
                st.write(
                    t(
                        f"Проверим {cap['ranked']} генов с оценкой направления изменений. "
                        "Так можно заметить согласованные слабые изменения.",
                        f"We will use {cap['ranked']} genes with directional scores. "
                        "This can reveal small changes shared by many genes.",
                    )
                )
            else:
                st.write(
                    t(
                        f"Сравним функции {cap['selected']} отобранных генов с фоном "
                        f"из {cap['background']} генов.",
                        f"Compare functions of {cap['selected']} selected genes against "
                        f"{cap['background']} background genes.",
                    )
                )
            if cap.get("recommendation") and cap["recommendation"] != q["method"]:
                st.warning(
                    t("Правила рекомендуют другой метод", "Rules recommend another method")
                    + " · "
                    + cap["recommendation"]
                )
            st.caption(
                t("Доступные методы", "Eligible methods") + " · " + ", ".join(cap["eligible"])
            )
            st.write(
                t(
                    "После продолжения будет подготовлен отчёт на русском и английском.",
                    "Resuming will produce a report in Russian and English.",
                )
            )
            with st.expander(t("Проверить все параметры", "Review all settings")):
                self.settings(q)
        elif action == "knowledge.refresh":
            st.write(
                t(
                    "Проверьте документы для локального индекса.",
                    "Review these documents for the local index.",
                )
            )
            for doc in args["documents"]:
                with st.expander(doc["title"]):
                    st.text(doc["text"])
                    st.text(f"{doc['url']} · {doc['version']} · {doc['license']}")
        elif action == "storage.delete":
            st.warning(
                t(
                    "Удалится только этот файл. Журнал и решения останутся в Replay. Для "
                    "восстановления "
                    "файла потребуется повторный расчёт.",
                    "Only this copy will be deleted. Replay retains history and decisions. "
                    "Regeneration "
                    "will require a new run.",
                )
            )
            st.text(f"{args['artifact']} · {args['size'] / 1e6:.6f} " + t("МБ", "MB"))
        else:
            for k, v in args.items():
                st.text(f"{k} · {v}")

    def incident(self, category: str) -> None:
        """Only describe the incident. A diagnosis cannot change settings."""
        actions = {
            "memory": (
                "Не хватило памяти. Согласуйте уменьшение числа одновременных задач.",
                "Out of memory. Review a lower number of concurrent jobs.",
            ),
            "file": (
                "Проблема с файлом. Сверьте путь, права доступа и контрольную сумму. "
                "Восстанавливайте только идентичную копию.",
                "File issue. Check the path, permissions and checksum. Only restore an identical "
                "copy.",
            ),
            "parameter": (
                "Не принят параметр. Сверьте настройки с утверждённым планом. Для изменений "
                "нужен новый план.",
                "Invalid parameter. Check approved settings. Changes require a new plan.",
            ),
            "version": (
                "Версии не совпадают. Сверьте идентификатор образа и согласуйте смену версии.",
                "Version mismatch. Check the image digest and review any version changes.",
            ),
        }
        st.info(
            self.t(
                *actions.get(
                    category,
                    (
                        "Причина не определена. Проверьте журнал перед продолжением.",
                        "Unknown cause. Inspect the log before continuing.",
                    ),
                )
            )
        )

    def quality(self, output: Data) -> None:
        t = self.t
        if not output["comparison"]:
            st.caption(t("Сопоставимого второго отчёта нет.", "No comparable second report."))
        if output.get("unmatched"):
            st.text(t("Нет пары · ", "Unmatched · ") + ", ".join(output["unmatched"]))
        rows = []
        for row in output["samples"]:
            issues = [
                self.label(FLAGS, k)
                + " · "
                + t("ошибка" if v == "fail" else "внимание", "failed" if v == "fail" else "warning")
                for k, v in row["outstanding"].items()
            ]
            rows.append(
                {
                    t("Образец", "Sample"): row["sample"],
                    t("Изменение числа прочтений", "Read count change"): str(row["reads_delta"])
                    if row["reads_delta"] is not None
                    else t("Нет пары", "No pair"),
                    t("Исправлено", "Resolved"): ", ".join(
                        self.label(FLAGS, k) for k in row["resolved"]
                    )
                    or "—",
                    t("Проверить", "Review"): " • ".join(issues) or "—",
                }
            )
        st.dataframe(rows, hide_index=True)
