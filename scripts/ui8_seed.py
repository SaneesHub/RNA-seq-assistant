"""Create offline UI acceptance examples in an isolated installation, once."""

import json
import os
import shutil
from pathlib import Path

from review import PanelStore

from rnaseq_assistant.engine import Engine
from rnaseq_assistant.enrichment import prepare_go
from rnaseq_assistant.study import Request
from rnaseq_assistant.workflow import upload


def seed(home: Path) -> None:
    """Leave pilot and demo4 empty for the independent user walkthrough."""
    if home.name not in ("ui8-stand", "ui8-check") or home.is_symlink():
        raise ValueError("Use a separate UI-8 home")
    try:
        prepare_go(home)
    except (ValueError, OSError):
        try:
            src = prepare_go(home.parent)
            dest = home / src.name
            if dest.is_symlink():
                raise ValueError("Unsafe cache")
            dest.mkdir(exist_ok=True)
            for key in json.loads(Path("locks/go.json").read_text())["sha256"]:
                name = Path(key).name
                if not (dest / name).exists():
                    with (src / name).open("rb") as source, (dest / name).open("xb") as target:
                        shutil.copyfileobj(source, target)
            prepare_go(home)
        except (ValueError, OSError):
            print("Справочник GO недоступен. Проверьте готовность до повтора опыта.")
    db = PanelStore(home, "audit")
    try:
        if db.history():
            return
        engine = Engine(db)

        def record(title: str, q: Request, expected: str) -> None:
            preview = db.get(db.preview(q))
            db.remember("title." + preview["id"], title)
            rid, created = db.start(preview)
            if not created or engine.resume(rid)["state"] != expected:
                raise RuntimeError(f"Check acceptance fixture {q.task}")

        for key, data in [
            ("partial.tsv", "gene_id\tlogFC\n001\t2\n"),
            ("empty.tsv", "gene_id\tlogFC\tFDR\n001\t2\t0.5\n"),
            ("invalid.tsv", "id\tother\nX\t2\n"),
        ]:
            upload(db, key, data.encode())
            title = {
                "partial.tsv": "Неполная таблица",
                "empty.tsv": "Нет прошедших отбор генов",
                "invalid.tsv": "Ошибка входного файла",
            }[key]
            record(
                title,
                Request(task="post_de", table=key, source="edgeR", contrast="B / A"),
                "FAILED" if key == "invalid.tsv" else "PARTIAL",
            )
        upload(db, "qc.tsv", b"Sample\tTotal Sequences\t%GC\tadapter_content\nS1\t1000\t44\twarn\n")
        record(
            "Замечание по качеству",
            Request(task="qc", question="Проверь качество", before=["qc.tsv"]),
            "SUCCEEDED",
        )
        for method in ("ORA", "GSEA"):
            record(
                "Арабидопсис · " + method,
                Request(
                    task="study", question="Arabidopsis thaliana ATHB1 GSE66666", method=method
                ),
                "WAITING",
            )
    finally:
        db.db.close()


if __name__ == "__main__":
    seed(Path(os.environ["RNA_HOME"]))
