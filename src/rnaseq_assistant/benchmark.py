"""Read one sealed trial input or verify a method-only index. No scoring key access."""

import hashlib
import re
from pathlib import Path

from .experiments import VARIANTS
from .knowledge import EMBED, Knowledge
from .policy import Data, Refresh, read_object, sha

ROOT = Path("benchmark/v1")
RELEASE = "e94779ce9a6262739b6a4efb741fe44ce7bded323f52d77d4cddf307452c128f"
CORPUS = "knowledge_base/sources.json"


def checked(root: Path, name: str, expected: str) -> Data:
    path = root / name
    if root.is_symlink() or path.parent.is_symlink() or path.is_symlink():
        raise ValueError("Linked benchmark file")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Benchmark drift in {name}")
    return read_object(raw.decode("utf-8"))


def manifest(root: Path = ROOT) -> Data:
    return checked(root, "manifest.json", RELEASE)


def packet(task: str, root: Path = ROOT) -> Data:
    """Load exactly one prompt and frozen input, independently of the trial variant."""
    if not re.fullmatch("[DE][0-9]{2}", task):
        raise ValueError("Invalid benchmark ID")
    split = "development" if task.startswith("D") else "evaluation"
    name = f"{split}/{task}.json"
    files = manifest(root)["files"]
    expected = files.get(name)
    if not expected:
        raise ValueError("Unknown task")
    item = checked(root, name, expected)
    context = checked(root, "context.json", files["context.json"])[item["lang"]]
    return {
        "instructions": [context["common"], context[item["scenario"]]],
        **{k: item[k] for k in ("scenario", "lang", "question", "inputs")},
    }


def corpus(root: Path = ROOT) -> Data:
    return checked(root, CORPUS, manifest(root)["files"][CORPUS])


def trial_context(task: str, variant: str, kb: Knowledge | None = None, key: str = "") -> Data:
    """Prepare equal inputs and record actual evidence. Never start a model or a tool plan."""
    if variant not in VARIANTS:
        raise ValueError("Invalid trial variant")
    item = packet(task)
    hits: list[Data] = []
    if variant == "llm_rag":
        if kb is None:
            raise ValueError("Missing benchmark index")
        verify_index(kb, key)
        hits = kb.retrieve(key, item["question"])
    elif kb is not None or key:
        raise ValueError("Unexpected retrieval context")
    return {
        "release": RELEASE,
        "task": task,
        "variant": variant,
        "input_sha256": sha(item),
        "snapshot": key,
        "retrieved": [hit["source_id"] for hit in hits],
        "prompt": {"case": item, "evidence": hits},
    }


def verify_index(kb: Knowledge, key: str) -> Data:
    """Require the reviewed metadata and the entire stored chunk set before benchmark use."""
    refresh = Refresh.model_validate(corpus())
    docs = [d.model_dump() | {"text_sha256": sha(d.text)} for d in refresh.documents]
    expected = dict(
        schema=1,
        index_revision=refresh.index_revision,
        embedding=kb.lock[EMBED],
        dimension=384,
        chunk_chars=400,
        documents=docs,
    )
    if key != sha(expected) or key != kb.store.preference("snapshot"):
        raise ValueError("Wrong benchmark index")
    path = kb.store.root / "indexes" / (key + ".json")
    if path.is_symlink() or path.parent.is_symlink() or read_object(path.read_text()) != expected:
        raise ValueError("Index metadata drift")
    chunks = {
        f"{d.source_id}.{i}": d.text[i : i + 400]
        for d in refresh.documents
        for i in range(0, len(d.text), 400)
    }
    data = kb.collection(key, False).get(include=["documents", "metadatas"])
    if (
        len(data["ids"]) != len(chunks)
        or dict(zip(data["ids"], data["documents"], strict=True)) != chunks
        or any(data["metadatas"])
    ):
        raise ValueError("Unreviewed index content")
    return {
        "snapshot": key,
        "chunks": len(chunks),
        "sources": [d.source_id for d in refresh.documents],
    }
