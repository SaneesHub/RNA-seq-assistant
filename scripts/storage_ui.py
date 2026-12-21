"""Display quota, available filesystems and verified cleanup candidates."""

from html import escape

import panel
import streamlit as st
from guide import PIPELINES, Guide

from rnaseq_assistant.policy import Data
from rnaseq_assistant.store import Store, space
from rnaseq_assistant.workflow import RESERVES, limits

DISKS = {
    "quota": ("Общая квота", "Shared quota"),
    "linux": ("Диск WSL", "WSL disk"),
    "windows": ("Windows · C:", "Windows · C:"),
    "checkout": ("Диск с кодом проекта", "Checkout disk"),
}
SHARED = {
    "images": ("Образы Docker", "Docker images"),
    "pilot": ("Данные и расчёты пилота M0", "M0 pilot files"),
    "workspace": ("Среда, кеш и все проекты", "Environment, cache and all projects"),
    "models": ("Локальные модели", "Local models"),
    "runtime": ("Временные файлы проекта", "Project runtime files"),
    "m0": ("Материалы M0", "M0 records"),
    "m4": ("Материалы M4", "M4 records"),
    "evidence": ("Протоколы приёмки", "Acceptance evidence"),
    "site": ("Локальная документация", "Local documentation"),
}
LOCAL = {
    "studies": ("Файлы исследований", "Study files"),
    "inbox": ("Загрузки", "Uploads"),
    "artifacts": ("Копии результатов", "Derived copies"),
    "experiments": ("Сравнения", "Comparisons"),
    "events": ("Журналы", "Logs"),
    "indexes": ("База знаний", "Knowledge base"),
    "database": ("Состояние и решения", "State and decisions"),
    "other": ("Другие файлы", "Other files"),
}


def size(g: Guide, value: int | None) -> str:
    if value is None:
        return g.t("Нет данных", "Unknown")
    for scale, ru, en in [(10**9, "ГБ", "GB"), (10**6, "МБ", "MB"), (1000, "КБ", "KB")]:
        if abs(value) >= scale:
            number = f"{value / scale:,.2f}".replace(",", " ")
            return (number.replace(".", ",") if g.lang == "ru" else number) + " " + g.t(ru, en)
    return str(value) + " " + g.t("байт", "bytes")


def bars(g: Guide, values: Data, labels: dict[str, tuple[str, str]]) -> None:
    maximum = max(1, max(values.values()))
    lines = []
    for key, n in sorted(values.items(), key=lambda row: -row[1]):
        width = 100 * n / maximum
        lines.append(
            f"<div><span>{escape(g.label(labels, key))}</span>"
            f'<i aria-hidden="true"><b style="width:{width:.6f}%"></b></i>'
            f"<strong>{size(g, n)}</strong></div>"
        )
    panel.html('<div class="usage-bars">' + "".join(lines) + "</div>")


def capacity(g: Guide, stats: Data) -> None:
    t = g.t
    left = stats["remaining_estimate"]
    disks = stats["disks"]
    windows = disks.get("windows")
    with st.container(border=True):
        a, b, c = st.columns(3)
        quota = stats["quota_bytes"]
        a.metric(t("Остаток квоты", "Quota left"), size(g, None if left is None else max(left, 0)))
        a.caption(t("Общий лимит", "Shared limit") + " · " + size(g, quota))
        b.metric(t("Свободно в Windows", "Windows free"), size(g, windows))
        b.caption(t("Физический диск C:", "Host drive C:"))
        c.metric(t("Свободно в WSL", "WSL free"), size(g, disks["linux"]))
        c.caption(t("Файловая система Linux", "Linux filesystem"))
        if left is not None:
            st.progress(
                min(1.0, max(0.0, 1 - left / quota)),
                text=t("Занято по оценке", "Estimated usage") + " · " + size(g, quota - left),
            )
            if left < 0:
                st.error(t("Квота превышена на ", "Quota exceeded by ") + size(g, -left))
        st.caption(
            t(
                "Эти числа нельзя складывать. WSL использует место на диске Windows. Свободно на "
                "диске с кодом проекта",
                "Do not add these numbers. WSL uses space on the Windows host. Free on the "
                "checkout disk",
            )
            + " · "
            + size(g, disks["checkout"])
        )
        mode = st.selectbox(
            t("Для какой задачи проверить место?", "Check space for"),
            list(RESERVES),
            format_func=lambda k: g.label(PIPELINES, k),
            key="reserve-mode-" + g.lang,
        )
        reserve = size(g, RESERVES[mode])
        failed = limits(stats, mode)
        if failed:
            for name in failed:
                value = left if name == "quota" else disks[name]
                issue = (
                    t("Не удалось измерить", "Could not measure")
                    if value is None
                    else t("Недостаточно места", "Insufficient space")
                )
                st.warning(
                    issue
                    + " · "
                    + g.label(DISKS, name)
                    + " · "
                    + t("нужно ", "required ")
                    + reserve
                )
        else:
            st.success(
                t(
                    "По оценке места хватит. Для этой задачи нужно ",
                    "Estimated space is sufficient. This task needs ",
                )
                + reserve
            )
        st.caption(
            t(
                "Это проверка без запуска. Место не резервируется. Перед получением данных "
                "система проверит его снова.",
                "This check starts no analysis and reserves no space. The system checks again "
                "before acquiring data.",
            )
        )


def cleanup(db: Store, g: Guide, stats: Data, numbers: dict[str, int]) -> Data | None:
    t = g.t
    st.subheader(t("Что можно удалить", "Eligible for removal"))
    st.caption(
        t(
            "Только зарегистрированные копии результатов завершённых запусков. Исходные данные, "
            "модели, кеш и журналы защищены.",
            "Only tracked copies from finished runs are eligible. Inputs, models, cache and logs "
            "stay protected.",
        )
    )
    if stats["protected_files"]:
        st.warning(
            t("Пропущены активные или непроверенные файлы", "Active or unverified files skipped")
            + " · "
            + str(stats["protected_files"])
        )
    if not stats["files"]:
        st.info(
            t(
                "В этом проекте сейчас нет доступных для удаления копий.",
                "This project has no eligible copies right now.",
            )
        )
        return None
    by_id: dict[str, Data] = {x["artifact"]: x for x in stats["files"]}

    def label(key: str) -> str:
        owner = stats["owners"][key]
        title = (
            t("Ответ базы знаний", "Knowledge answer")
            if owner["action"] == "knowledge.lookup"
            else t("Выбор набора данных", "Dataset choice")
        )
        return f"№ {numbers[owner['run']]} · {title} · {size(g, by_id[key]['size'])} · {key[:8]}"

    with st.container(border=True):
        name = st.selectbox(
            t("Копия результата", "Result copy"),
            list(by_id),
            format_func=label,
            key="copy-" + db.project + "-" + g.lang,
        )
        if not name:
            return None
        item = by_id[name]
        st.session_state["selected-file-" + db.project] = item
        st.text(t("Файл", "File") + " · " + name)
        st.write(
            t("Ожидаемый объём освобождения", "Estimated reclaimable size")
            + f" · {item['size'] / 1e6:.6f} "
            + t("МБ", "MB")
        )
        st.caption(
            t(
                "Размер указан по содержимому. Фактическое изменение свободного места может "
                "отличаться.",
                "This is the logical file size. Free disk space may change by a different amount.",
            )
        )
        st.write(
            t(
                "Журнал и решения останутся доступны для Replay. Чтобы снова получить копию, "
                "потребуется повторить шаг.",
                "History and decisions remain available for Replay. Repeat the step to "
                "regenerate the copy.",
            )
        )
        if st.button(
            t("Предпросмотр удаления", "Review deletion"),
            key="delete-preview-" + item["fingerprint"],
        ):
            return item
    return None


def show(db: Store, g: Guide, numbers: dict[str, int]) -> Data | None:
    t = g.t
    st.session_state.pop("selected-file-" + db.project, None)
    st.button(t("Обновить данные о диске", "Refresh disk usage"), key="refresh-space")
    stats = space(db)
    capacity(g, stats)
    st.subheader(t("На что уходит общая квота", "Shared quota breakdown"))
    if stats["quota_categories"] is not None:
        bars(g, stats["quota_categories"], SHARED)
        st.caption(
            t(
                "Размеры образов и моделей взяты из закреплённой конфигурации. Остальные "
                "категории измерены при открытии страницы.",
                "Image and model sizes come from the pinned configuration. Other categories are "
                "measured on page load.",
            )
        )
    else:
        st.warning(
            t(
                "Общий объём неизвестен. Проверьте доступ к каталогам и обновите данные.",
                "Usage is unknown. Check folder access and refresh.",
            )
        )
    with st.expander(
        t("Текущий проект", "Current project")
        + f" · {db.project} · "
        + size(g, stats["project_bytes"])
    ):
        st.caption(
            t(
                "Входит в строку «Среда, кеш и все проекты». Ниже указаны размеры содержимого "
                "файлов.",
                "Included in Environment, cache and all projects. The sizes below refer to file "
                "contents.",
            )
        )
        bars(g, stats["categories"], LOCAL)
        studies = stats["study_bytes"]
        records = []
        for row in db.history():
            if row["scope"] not in studies:
                continue
            rid = row["id"]
            run = db.get(rid)
            records.append(
                {
                    t("Запуск", "Run"): f"№ {numbers[rid]}",
                    t("Исследование", "Study"): panel.name_of(db, g, run),
                    t("Папка результатов", "Result folder"): size(g, studies[row["scope"]]),
                }
            )
        if records:
            st.caption(
                t(
                    "Эти папки уже учтены в файлах исследований. Общие данные и кеш не "
                    "распределяются между запусками.",
                    "These folders are included in study files. Shared data and cache are not "
                    "charged to individual runs.",
                )
            )
            st.dataframe(records, hide_index=True)
    return cleanup(db, g, stats, numbers)
