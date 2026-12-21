"""Four on-demand bundles from one study. No directory walks, prompts or raw logs."""

import json
import re
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from export_art import artworks
from export_data import data_files, literal, tables
from export_docs import Document, document, printable, web
from findings import Findings
from guide import Guide

from rnaseq_assistant.policy import Data
from rnaseq_assistant.store import Store
from rnaseq_assistant.workflow import location

PACKS = ("reading", "data", "figures", "reproduce")


def pick(obj: Data, fields: str) -> Data:
    return {k: obj[k] for k in fields.split() if k in obj}


def encode(obj: Any) -> bytes:
    raw = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
    return (literal(raw) + "\n").encode()


def trace(f: Findings, store: Store | None, r: Data | None) -> tuple[Data, list[Data], list[Data]]:
    if store is None or r is None:
        if store is not None or r is not None or f.folder != Path("M4-results/pilot"):
            raise ValueError("Missing run context")
        ui = json.loads(Path("M4-results/ui.json").read_text())
        lock = json.loads(f.local("run-lock.json").read_text())
        if (
            lock["run"] != ui["run"]
            or lock["scope"] != ui["scope"]
            or list(f.actions) != ui["actions"]
        ):
            raise ValueError("Wrong pilot")
        decisions = [
            {"step_id": step, "decision": "approve", "via": "streamlit"} for step in ui["approvals"]
        ]
        steps = [{"id": f"s{i}", "action": a, "completed": True} for i, a in enumerate(f.actions)]
        return pick(lock, "run scope revision policy files script go"), steps, decisions
    manifest = r["manifest"]
    study = manifest["study"]
    lock = {
        "run": r["id"],
        **pick(r, "scope revision"),
        **pick(manifest, "policy files"),
        **pick(study, "script go snapshot"),
    }
    uploads = study.get("uploads", {})
    lock["input_sha256"] = {
        role: uploads[name]
        for role, name in f.q.model_dump().items()
        if isinstance(name, str)
        and name in uploads
        and role in ("table", "matrix", "background", "reactome", "metadata", "design_file")
    }
    steps = [
        {"id": f"s{i}", "action": s["action"], "completed": s["action"] in f.actions}
        for i, s in enumerate(r["plan"]["steps"])
    ]
    decisions = []
    for event in store.replay(r["id"]):
        p = event["payload"]
        if event["event"]["type"] != "approval":
            continue
        if (
            p.get("scope_sha256") == r["scope"]
            and p.get("run_id") == r["id"]
            and p.get("revision") == r["revision"]
        ):
            decisions.append(pick(p, "step_id decision via decided_at"))
        elif p.get("scope") == r["scope"]:
            decisions.append(pick(p, "choice"))
    return lock, steps, decisions


def provenance(f: Findings, doc: Document, store: Store | None, r: Data | None) -> dict[str, bytes]:
    lock, steps, decisions = trace(f, store, r)
    versions: Data = {
        "export": {lib: version(lib) for lib in ("xlsxwriter", "matplotlib", "plotly")},
        "run": lock,
        "analysis": pick(f.cap, "image r_script"),
    }
    params = pick(
        f.q.model_dump(),
        "task source pipeline live contrast alpha effect method seed permutations advice complete",
    )
    params["observed"] = pick(
        f.cap, "design levels full rank_field ranked background genes selected"
    )
    params["enrichment"] = pick(f.enrichment, "method permutations seed reactome_requested")
    sources: Data = {"links": doc.links, "digests": pick(f.cap, "matrix_sha256 sha256"), "sets": []}
    for s in f.sources:
        sources["sets"].append(
            {
                **pick(s, "database implementation tested_sets significant"),
                "provenance": pick(
                    s.get("provenance", {}), "credit doi license namespace retrieved sha256 version"
                ),
            }
        )
    for name in ("locks/pilot.json", "M0-results/fastq.sha256"):
        path = Path(name)
        if path.is_symlink() or not path.is_file():
            continue
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != lock["files"].get(name):
            continue
        if name == "locks/pilot.json":
            profile = json.loads(raw)
            versions["pinned_profile"] = pick(profile, "versions models pipeline_commit")
            if f.q.task == "study":
                sources.update(pick(profile, "geo reference reference_sha256"))
        elif f.q.task == "study":
            sources["fastq_sha256"] = {
                run: digest
                for digest, run in re.findall(
                    r"^([0-9a-f]{64})  fastq/(SRR\d+)\.fastq\.gz$", raw.decode(), re.M
                )
            }
    return {
        key + ".json": encode(value)
        for key, value in {
            "parameters": params,
            "plan": steps,
            "decisions": decisions,
            "versions": versions,
            "sources": sources,
        }.items()
    }


def instructions(g: Guide, kind: str, doc: Document) -> bytes:
    t = g.t
    lines = [
        t("# Результаты RNA-seq", "# RNA-seq results"),
        doc.subtitle,
        t(
            "Распакуйте ZIP целиком. В его папке в WSL выполните `sha256sum -c SHA256SUMS`. Все "
            "строки должны получить OK.",
            "Extract the full ZIP. In that folder run `sha256sum -c SHA256SUMS` in WSL. Expect "
            "OK for every file.",
        ),
    ]
    if kind in ("reading", "reproduce"):
        lines.append(
            t(
                "Откройте report.ru.html без сети или распечатайте PDF. Для Markdown сохраните "
                "папку figures. Внешние ссылки требуют сети.",
                "Open report.en.html offline or print the PDF. Keep figures alongside Markdown. "
                "External references require network access.",
            )
        )
    if kind in ("data", "reproduce"):
        lines.append(
            t(
                "В tables откройте results.xlsx. Для точных значений импортируйте CSV (запятая) "
                "или TSV (табуляция) в UTF-8. Укажите текстовый тип для идентификаторов. В "
                "начале потенциально опасного текста добавлен один апостроф. Для восстановления "
                "удалите только первый апостроф после импорта как текст.",
                "Open tables/results.xlsx. Import UTF-8 CSV (comma) or TSV (tab) for precision. "
                "Read identifiers as text. Potential formula text and initial apostrophes have "
                "one extra leading apostrophe. Remove only the first after importing as text.",
            )
        )
        lines.append(
            t(
                "log₂FC — изменение в логарифмической шкале. Положительное значение означает "
                "рост в первой группе. padj и FDR — скорректированные вероятности от 0 до 1. NES "
                "— нормированная оценка обогащения. Пусто или NA — нет оценки. Суффикс _top "
                "означает, что доступны только первые строки.",
                "Positive log₂FC indicates higher expression in the first group. padj and FDR "
                "are adjusted values from 0 to 1. NES is a normalized enrichment score. Blank or "
                "NA means unavailable. The _top suffix marks a shortlist only.",
            )
        )
    if kind in ("figures", "reproduce"):
        lines.append(
            t(
                "PNG подходит для слайдов, SVG для масштабирования. Пояснения и причины "
                "пропусков приведены в figures/index.json.",
                "Use PNG on slides and SVG for scaling. See figures/index.json for captions and "
                "missing plots.",
            )
        )
    if kind == "reproduce":
        lines.extend(
            [
                t("## Как повторить", "## How to repeat"),
                t(
                    "1. Установите проект по README. Сверьте версии запуска и хеши файлов с "
                    "versions.json. Профиль показывает закреплённые версии. Версии экспорта "
                    "относятся только к созданию этого архива.",
                    "1. Install the project using its README. Match run versions and file hashes "
                    "in versions.json. The profile lists pinned versions. Export versions only "
                    "describe this bundle.",
                ),
                t(
                    "2. Найдите исходные данные и аннотации по sources.json и хешам входов. "
                    "Архив не содержит исходных загрузок, моделей, кешей, контейнеров и среды. "
                    "Для пилота нужны локальные результаты M0, Docker и данные GO. Недостающие "
                    "материалы получите отдельно.",
                    "2. Locate inputs and annotations using sources.json and input hashes. "
                    "Original uploads, models, caches, containers and runtime are excluded. The "
                    "pilot needs local M0 results, Docker and GO data. Obtain missing "
                    "dependencies separately.",
                ),
                t(
                    "3. Перенесите настройки из parameters.json в новый план. Сверьте порядок с "
                    "plan.json. decisions.json содержит историю текущей версии. Подтверждения "
                    "выдайте заново. Сравните результаты с summary.json и таблицами.",
                    "3. Apply parameters.json in a new plan. Check step order against plan.json. "
                    "decisions.json describes the current revision. Grant approvals again. "
                    "Compare results with summary.json and tables.",
                ),
            ]
        )
    lines.extend(doc.notes)
    return "\n\n".join(lines).encode()


def build(
    f: Findings, g: Guide, kind: str, store: Store | None = None, r: Data | None = None
) -> bytes:
    if kind not in PACKS or g.lang not in ("ru", "en") or f.folder.is_symlink():
        raise ValueError("Unsupported export")
    if store is not None or r is not None:
        if (
            store is None
            or r is None
            or r["project"] != store.project
            or store.get(r["id"]) != {k: v for k, v in r.items() if k != "contract"}
            or r["state"] not in ("SUCCEEDED", "PARTIAL")
            or location(store, r) != f.folder
        ):
            raise ValueError("Stale run")
        f = Findings.from_run(f.folder, r)
    elif f.folder == Path("M4-results/pilot"):
        f = Findings.example()
    else:
        raise ValueError("Missing project")
    for row in f.cap.get("rows", []):
        for label in row:
            literal(label)
    for sample in f.qc.get("samples", []):
        literal(sample["sample"])
    if f.expression is not None:
        for label in f.expression.columns:
            literal(label)
    if f.heat is not None:
        for label in f.heat.index:
            literal(label)
    doc = document(f, g)
    full = kind == "reproduce"
    files = provenance(f, doc, store, r) if full else {}
    files[f"README.{g.lang}.md"] = instructions(g, kind, doc)
    files["summary.json"] = encode(
        {"contrast": doc.subtitle, "metrics": doc.metrics, "limitations": doc.notes}
    )
    if full or kind == "data":
        files.update(data_files(tables(f, g, doc.metrics)))
    if kind != "data":
        art = artworks(f, g, kind != "reading")
        files["figures/index.json"] = encode(
            {
                k: {"title": a.title, "caption": a.caption, "available": bool(a.png)}
                for k, a in art.items()
            }
        )
        for name, a in art.items():
            if a.png:
                files[f"figures/{name}.png"] = a.png
            if a.svg:
                files[f"figures/{name}.svg"] = a.svg
        if full or kind == "reading":
            base = "report." + g.lang
            files[base + ".html"], files[base + ".md"] = web(doc, g, art)
            files[base + ".pdf"] = printable(doc, g, art)
    files["SHA256SUMS"] = "".join(
        f"{sha256(b).hexdigest()}  {k}\n" for k, b in sorted(files.items())
    ).encode()
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED, compresslevel=3) as archive:
        for k, b in sorted(files.items()):
            archive.writestr(k, b)
    return stream.getvalue()
