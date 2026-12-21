"""Closed plans and deterministic authorization for both clients."""

import hashlib
import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Data = dict[str, Any]
ID = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$")]
Text = Annotated[str, Field(min_length=1, max_length=4000)]
GRANT = frozenset(
    (
        "dataset.select cohort.revise method.choose knowledge.refresh analysis.revise "
        "resources.raise storage.delete cloud.transfer release.apply"
    ).split()
)
BOUND = {
    "inputs.acquire": "dataset.select",
    "pipeline.run": "dataset.select",
    "de.compute": "dataset.select",
    "enrichment.run": "method.choose",
    "recovery.retry": "pipeline.run",
}
AUTO = frozenset(
    "catalog.search qc.review de.import report.render incident.diagnose knowledge.lookup".split()
)
ACTIONS = GRANT | AUTO | BOUND.keys()
POLICY = "m3.1"
SECRET = re.compile(
    r"(?i)(?:bearer\s+\S+|(?:api[_-]?key|password|secret|access[_-]?token|token)\s*[:=]\s*\S+|sk-[\w-]{12,}|gh[pousr]_\w+|https?://[^/\s]+:[^/\s]+@)"
)


def read_object(raw: str) -> Data:
    """Reject ambiguous objects before parsing an untrusted plan or source bundle."""

    def unique(pairs: list[tuple[str, Any]]) -> Data:
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate JSON field")
        return obj

    value = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def encode(value: Any) -> str:
    """Serialize the restricted plan types deterministically."""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def sha(value: Any) -> str:
    return hashlib.sha256(encode(value).encode()).hexdigest()


def clean(value: Any) -> Any:
    """Remove credentials from nested tool and model observations before persistence."""
    if isinstance(value, dict):
        return {
            k: "[redacted]"
            if re.fullmatch(
                r"(?i)authorization|api[_-]?key|password|secret|(?:access[_-]?)?token|cookie", k
            )
            else clean(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [clean(v) for v in value]
    return SECRET.sub("[redacted]", value) if isinstance(value, str) else value


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Question(Closed):
    query: Text


class Select(Closed):
    dataset: Literal["GSE66666", "local"] = "GSE66666"


class Source(Closed):
    source_id: ID
    kind: Literal["manual", "issue", "publication", "project"]
    title: Text
    version: ID
    url: Text
    author: Text
    license: Text
    retrieved: Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\d$")]
    text: Text

    @model_validator(mode="after")
    def trusted(self) -> "Source":
        patterns = {
            "manual": r"https://(?:nf-co\.re|docs\.seqera\.io|www\.nextflow\.io)/[^\s]+",
            "publication": r"https://pubmed\.ncbi\.nlm\.nih\.gov/\d+/?",
            "issue": r"https://github\.com/(?:nf-core/rnaseq|nextflow-io/nextflow)/issues/\d+",
            "project": r"local://(?:requirements|architecture)/[a-zA-Z0-9._-]+",
        }
        if not re.fullmatch(patterns[self.kind], self.url):
            raise ValueError("Untrusted source")
        return self


class Refresh(Closed):
    index_revision: int = Field(default=1, ge=1)
    documents: list[Source] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def distinct(self) -> "Refresh":
        if len(set(d.source_id for d in self.documents)) != len(self.documents):
            raise ValueError("Duplicate source ID")
        return self


class Lookup(Question):
    locale: Literal["ru", "en", "auto"] = "auto"
    variant: Literal["baseline", "llm", "llm_rag"] = "llm_rag"
    evaluation: bool = False
    online_term: str = Field(default="", max_length=150)
    snapshot: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")

    @model_validator(mode="after")
    def offline(self) -> "Lookup":
        if self.online_term and (self.evaluation or self.variant != "llm_rag"):
            raise ValueError("Online search forbidden in this configuration")
        if self.evaluation and self.variant == "llm_rag" and not self.snapshot:
            raise ValueError("Pin a snapshot for evaluation")
        return self


class Delete(Closed):
    artifact: ID
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    size: int = Field(ge=0)


ARGUMENTS: dict[str, type[Closed]] = {
    "catalog.search": Question,
    "dataset.select": Select,
    "knowledge.refresh": Refresh,
    "knowledge.lookup": Lookup,
    "storage.delete": Delete,
}


class Step(Closed):
    action: str
    args: Data

    @model_validator(mode="after")
    def check(self) -> "Step":
        if self.action not in ACTIONS:
            raise ValueError("Unknown operation")
        self.args = ARGUMENTS.get(self.action, Question).model_validate(self.args).model_dump()
        return self


class Plan(Closed):
    study: Data | None = None
    mode: Literal["supervised", "dry-run"] = "supervised"
    profile: Literal["local", "research"] = "local"
    entry: Literal["smart_launch", "adaptive_qc", "post_de", "self_healing", "supervisor"] = (
        "supervisor"
    )
    steps: list[Step] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def valid(self) -> "Plan":
        if self.study is not None:
            from .study import Request

            request = Request.model_validate(self.study)
            if [s.action for s in self.steps] != request.actions():
                raise ValueError("Unexpected study steps")
            for step in self.steps:
                if step.action != "dataset.select" and step.args != {"query": request.question}:
                    raise ValueError("Inconsistent study arguments")
            self.study = request.model_dump()
        seen: set[str] = set()
        for step in self.steps:
            if step.action == "dataset.select" and (step.args["dataset"] == "local") != bool(
                self.study and self.study["task"] == "fit"
            ):
                raise ValueError("Wrong selection type")
            if step.action in seen or (step.action in BOUND and BOUND[step.action] not in seen):
                raise ValueError("Duplicate action or missing prerequisite")
            if step.action in {"storage.delete", "knowledge.refresh"} and len(self.steps) != 1:
                raise ValueError("Use a separate maintenance plan")
            seen.add(step.action)
        if clean(self.model_dump()) != self.model_dump():
            raise ValueError("Do not include secrets in plans")
        return self


def authorize(action: str, mode: str, profile: str, approved: set[str]) -> str:
    """Decide on verified grants loaded exclusively from the run ledger."""
    if action not in ACTIONS or profile not in ("local", "research"):
        return "deny"
    if mode == "dry-run":
        return "skip"
    if mode != "supervised" or (action == "cloud.transfer" and profile != "research"):
        return "deny"
    if action in GRANT:
        return "allow" if action in approved else "wait"
    if action in BOUND and BOUND[action] not in approved:
        return "deny"
    return "allow"


def contract(run: Data) -> Data:
    """Export a v1 plan with ordered dependency edges."""
    steps = []
    for i, step in enumerate(run["plan"]["steps"]):
        steps.append(
            dict(
                step_id=f"s{i}",
                action=step["action"],
                input_ids=[],
                arguments_sha256=sha(step["args"]),
                requires=[f"s{i - 1}"] if i else [],
            )
        )
    return dict(
        v=1,
        kind="plan",
        project_id=run["project"],
        run_id=run["id"],
        plan_id="main",
        revision=run["revision"],
        policy_version=POLICY,
        scope_sha256=run["scope"],
        steps=steps,
        profile=run["plan"]["profile"],
        mode=run["plan"]["mode"],
    )
