"""Local input forms. The engine remains responsible for authorization and execution."""

import csv
import json
import math
import zipfile
from pathlib import Path

import streamlit as st
from guide import Guide
from panel import hint

from rnaseq_assistant.policy import Data, sha
from rnaseq_assistant.qc import read_qc
from rnaseq_assistant.statistics import design, header
from rnaseq_assistant.store import Store
from rnaseq_assistant.workflow import columns, inbox, upload


def check_table(path: Path, role: str) -> list[str]:
    """Validate a declared table against the local parser conventions."""
    names = header(path)
    if not names or names[0] != "gene_id" or len(set(names)) != len(names) or not all(names):
        raise ValueError
    needed = {
        "DESeq2": {"log2FoldChange", "padj", "pvalue", "stat"},
        "edgeR": {"logFC", "FDR", "PValue", "signed_stat"},
    }
    if role in needed:
        if not needed[role].intersection(names):
            raise ValueError
    elif len(columns(path)) < (4 if role == "fit" else 1):
        raise ValueError
    with path.open(encoding="utf-8-sig") as f:
        reader = csv.reader(f, delimiter="\t")
        next(reader)
        seen: set[str] = set()
        for row in reader:
            if len(row) != len(names) or not row[0].strip() or row[0] in seen:
                raise ValueError
            seen.add(row[0])
            if role in ("fit", "matrix"):
                for k, v in zip(names[1:], row[1:], strict=True):
                    if k != "gene_name" and (
                        not math.isfinite(float(v)) or (role == "fit" and float(v) < 0)
                    ):
                        raise ValueError
        if not seen:
            raise ValueError
    return names


def group_editor(g: Guide, db: Store, data: Data, key: str) -> Data | None:
    t = g.t
    ids = columns(inbox(db, data["table"]))
    st.subheader(t("Две группы", "Two groups"))
    st.caption(
        t(
            "Нужно минимум по два образца. Все столбцы должны войти в сравнение.",
            "Include every sample, at least two in each group.",
        )
    )
    a, b = st.columns(2)
    control = a.text_input(t("Контрольная группа", "Control group"), "A", key=key + "-a").strip()
    case = b.text_input(t("Исследуемая группа", "Study group"), "B", key=key + "-b").strip()
    if not control or not case or control == case or any(c in control + case for c in "/\t\n"):
        st.warning(
            t(
                "Укажите разные названия групп без знака /.",
                "Enter different group names without a slash.",
            )
        )
        return None
    data["contrast"] = f"{case} / {control}"
    group = st.multiselect(t("Образцы контроля", "Control samples"), ids, key=key + "-controls")
    others = [x for x in ids if x not in group]
    st.text(t("Остальные образцы · ", "Remaining samples · ") + case + " · " + ", ".join(others))
    paired = st.checkbox(t("Парное сравнение", "Paired comparison"), key=key + "-paired")
    hint(
        t("Когда нужны пары?", "When to pair samples?"),
        t(
            "У одного участника есть по одному измерению в каждой группе. Для обоих "
            "укажите одинаковый код пары.",
            "Each subject has one measurement per group. Enter the same pair ID for both samples.",
        ),
    )
    if min(len(group), len(others)) < 2:
        st.warning(
            t(
                "Распределите образцы между группами. В каждой нужно хотя бы два.",
                "Assign at least two samples per group.",
            )
        )
        return None
    samples = []
    for i, name in enumerate(ids):
        subject = name
        if paired:
            subject = st.text_input(
                t("Код пары", "Pair ID") + " · " + name, key=key + "-pair-" + str(i)
            ).strip()
        samples.append(
            dict(sample_id=name, group=control if name in group else case, subject_id=subject)
        )
    cohort = dict(
        sample_ids=ids, levels=[control, case], design="paired" if paired else "independent"
    )
    try:
        design(cohort, samples, ids)
    except ValueError:
        st.warning(
            t(
                "Неполная или повторная пара. Каждый код нужен ровно один раз в каждой группе.",
                "Incomplete or repeated pair. Use each ID once per group.",
            )
        )
        return None
    st.success(t("Сравнение", "Contrast") + " · " + data["contrast"])
    spec = {"samples": samples, "cohort": cohort}
    data["design_file"] = "groups-" + sha(spec)[:24] + ".json"
    return spec


def stage(db: Store, g: Guide, key: str) -> list[str]:
    t = g.t
    st.caption(
        t(
            "До 100 000 000 байт на файл. Имя до 63 знаков, латиница, цифры, точка, "
            "дефис или подчёркивание.",
            "Up to 100,000,000 bytes per file. Use up to 63 ASCII letters, numbers, "
            "dots, hyphens or underscores.",
        )
    )
    files = st.file_uploader(
        t("Входные файлы", "Input files"),
        accept_multiple_files=True,
        max_upload_size=100,
        key=key + "-uploads",
    )
    if files:
        if any(f.size > 100_000_000 or f.size == 0 for f in files):
            st.error(
                t(
                    "Проверьте размер каждого файла. Допустимо от 1 до 100 000 000 байт.",
                    "Each file must be between 1 and 100,000,000 bytes.",
                )
            )
            return []
        elif st.button(t("Сохранить в проект", "Stage in project"), key=key + "-stage"):
            saved = []
            for f in files:
                try:
                    upload(db, f.name, f.getvalue())
                    saved.append(f.name)
                except (OSError, ValueError):
                    st.error(
                        t(
                            "Проверьте имя файла. Для другого содержимого нужно новое имя.",
                            "Check the filename. Use a new name for different content.",
                        )
                        + " · "
                        + f.name
                    )
            st.session_state[key + "-saved"] = saved
        if saved_names := [
            n for n in st.session_state.get(key + "-saved", []) if n in {f.name for f in files}
        ]:
            st.success(
                t("Сохранены в проекте", "Saved in project") + " · " + ", ".join(saved_names)
            )
    folder = db.root / "inbox"
    if not folder.is_dir() or folder.is_symlink():
        return []
    return sorted(
        p.name
        for p in folder.iterdir()
        if not p.is_symlink() and p.is_file() and not p.name.endswith(".json")
    )


def inputs(db: Store, g: Guide, data: Data, slot: str) -> tuple[bool, Data | None]:
    task = data["task"]
    key = slot + "-" + task
    t = g.t
    expected = {
        "incident": t(
            "Текстовый журнал без паролей и личных данных. Будет выполнен только разбор.",
            "Redacted text log without secrets or personal data. Diagnosis only.",
        ),
        "qc": t(
            "Нужен отчёт FastQC (ZIP или TXT) или таблица FastQC из MultiQC. FASTQ не изменяются.",
            "Supply FastQC ZIP or text, or a MultiQC FastQC table. FASTQ stays unchanged.",
        ),
        "fit": t(
            "Таблица TSV с gene_id и минимум четырьмя образцами. Нужны отсчёты lengthScaledTPM.",
            "TSV with gene_id and at least four samples. Supply lengthScaledTPM counts.",
        ),
        "post_de": t(
            "Таблица TSV с gene_id и полями DESeq2 или edgeR. Для обогащения "
            "поддерживаются гены Arabidopsis.",
            "TSV with gene_id and DESeq2 or edgeR fields. Enrichment supports Arabidopsis genes.",
        ),
    }
    st.info(expected[task])
    names = stage(db, g, key)
    if not names:
        st.warning(t("Добавьте файл и сохраните его в проекте.", "Upload and save an input file."))
        return False, None
    try:
        if task == "qc":
            data["before"] = st.multiselect(
                t("До обработки", "Before processing"), names, key=key + "-before"
            )
            data["after"] = st.multiselect(
                t("После обработки · необязательно", "After processing · optional"),
                names,
                key=key + "-after",
            )
            if not data["before"] or set(data["before"]) & set(data["after"]):
                st.warning(
                    t(
                        "Выберите исходные отчёты. Для сравнения нужны разные файлы.",
                        "Select original reports. Use distinct files for comparison.",
                    )
                )
                return False, None
            for files in (data["before"], data["after"]):
                ids = [r["sample"] for name in files for r in read_qc(inbox(db, name))]
                if len(set(ids)) != len(ids):
                    raise ValueError
        elif task == "incident":
            data["log"] = st.selectbox(t("Журнал", "Log"), names, key=key + "-log")
            data["tool"] = st.selectbox(
                t("Инструмент", "Tool"), ["Salmon", "STAR", "featureCounts"], key=key + "-tool"
            )
            with inbox(db, data["log"]).open("rb") as f:
                raw = f.read(8192).decode("utf-8", errors="replace")
            if (
                not raw.strip()
                or "\x00" in raw
                or raw.startswith(("gene_id\t", "Sample\t", ">>Basic", "##FastQC", "PK"))
            ):
                raise ValueError
        else:
            data["table"] = st.selectbox(t("Таблица TSV", "TSV table"), names, key=key + "-table")
            if task == "post_de":
                data["source"] = st.selectbox(
                    t("Источник", "Source"), ["DESeq2", "edgeR"], key=key + "-source"
                )
            check_table(inbox(db, data["table"]), data.get("source", "fit"))
            if task == "fit":
                spec = group_editor(g, db, data, key + sha(data["table"])[:12])
                return spec is not None, spec
            data["contrast"] = st.text_input(
                t("Сравнение", "Contrast"), placeholder="B / A", key=key + "-contrast"
            ).strip()
            levels = [x.strip() for x in data["contrast"].split("/")]
            if len(levels) != 2 or not all(levels) or levels[0] == levels[1]:
                st.warning(
                    t(
                        "Укажите две группы в порядке «исследуемая / контрольная».",
                        "Enter study group / control group.",
                    )
                )
                return False, None
            data["complete"] = st.checkbox(
                t("Полная таблица до отбора", "Full unfiltered table"), key=key + "-complete"
            )
            optional = [None, *[n for n in names if n != data["table"]]]
            data["matrix"] = st.selectbox(
                t("Экспрессия · необязательно", "Expression · optional"),
                optional,
                key=key + "-matrix",
            )
            if data["matrix"]:
                check_table(inbox(db, data["matrix"]), "matrix")
            data["background"] = st.selectbox(
                t("Фон · необязательно", "Background · optional"), optional, key=key + "-background"
            )
            if data["background"]:
                lines = inbox(db, data["background"]).read_text().splitlines()
                if not lines or any(len(line.split()) != 1 for line in lines):
                    st.warning(
                        t(
                            "Фон должен содержать один ген в строке.",
                            "Use one gene per background line.",
                        )
                    )
                    return False, None
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        StopIteration,
        OverflowError,
        csv.Error,
        zipfile.BadZipFile,
    ):
        st.error(
            t(
                "Файл не подходит. Проверьте формат, заголовки и отсутствие повторов.",
                "File mismatch. Check format, headers and duplicate identifiers.",
            )
        )
        return False, None
    return True, None


def stage_groups(db: Store, data: Data, spec: Data) -> None:
    upload(db, data["design_file"], json.dumps(spec, ensure_ascii=False, sort_keys=True).encode())
