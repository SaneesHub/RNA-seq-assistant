"""Versioned requests shared by CLI, Streamlit and the M3 engine."""

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .policy import ID, Closed, Plan, Text

MODE = Literal["search", "launch", "study", "qc", "post_de", "incident", "fit"]
PILOT = Path.home() / "pet-test-m0"


class Request(Closed):
    task: MODE
    question: Text = "Arabidopsis thaliana ATHB1 seedling expression"
    live: bool = False
    pipeline: Literal["reuse", "nextflow", "acquire"] = "reuse"
    before: list[ID] = Field(default_factory=list, max_length=100)
    after: list[ID] = Field(default_factory=list, max_length=100)
    table: ID | None = None
    matrix: ID | None = None
    background: ID | None = None
    reactome: ID | None = None
    metadata: ID | None = None
    log: ID | None = None
    design_file: ID | None = None
    approved_ids: list[ID] = Field(default_factory=list)
    observed_sha: str = Field(default="", pattern="^(?:[a-f0-9]{64})?$")
    tool: Literal["STAR", "featureCounts", "Salmon"] = "Salmon"
    source: Literal["DESeq2", "edgeR"] = "DESeq2"
    contrast: Text = "athb1-1 / WT"
    complete: bool = False
    alpha: float = Field(default=0.05, gt=0, lt=1)
    effect: float = Field(default=1.0, ge=0, le=20)
    method: Literal["GSEA", "ORA"] = "GSEA"
    seed: int = Field(default=42, ge=0, lt=2147483647)
    permutations: int = Field(default=1000, ge=10, le=1000)
    advice: Literal["baseline", "llm", "llm_rag"] = "baseline"

    @model_validator(mode="after")
    def check(self) -> "Request":
        if self.task != "post_de" and self.source != "DESeq2":
            raise ValueError("edgeR is an import format only")
        if self.approved_ids or self.observed_sha:
            if not (self.task in ("launch", "study") and self.approved_ids and self.observed_sha):
                raise ValueError("Invalid cohort revision")
        if self.task == "incident" and not self.log:
            raise ValueError("Provide a diagnostic log")
        if self.task == "post_de" and not self.table:
            raise ValueError("Provide an input table")
        if self.task == "qc" and not self.before:
            raise ValueError("Provide at least one QC file")
        if bool(self.reactome) != bool(self.metadata):
            raise ValueError("Reactome GMT needs its source manifest")
        if self.task == "study" and self.contrast != "athb1-1 / WT":
            raise ValueError("Pilot contrast is fixed")
        if self.task == "fit" and (not self.design_file or not self.table):
            raise ValueError("Provide a length-scaled count matrix and a design JSON")
        if self.task in ("post_de", "fit") and "contrast" not in self.model_fields_set:
            raise ValueError("Declare the direction of the imported contrast")
        return self

    def files(self) -> list[str]:
        return (
            self.before
            + self.after
            + [
                v
                for v in (
                    self.table,
                    self.matrix,
                    self.background,
                    self.reactome,
                    self.metadata,
                    self.log,
                    self.design_file,
                )
                if v
            ]
        )

    def actions(self) -> list[str]:
        launch = ["catalog.search", "dataset.select", "inputs.acquire", "pipeline.run"]
        tail = ["method.choose", "enrichment.run", "report.render"]
        return {
            "search": ["catalog.search"],
            "launch": launch,
            "study": launch + ["qc.review", "de.compute"] + tail,
            "qc": ["qc.review"],
            "post_de": ["de.import"] + tail,
            "fit": ["dataset.select", "de.compute"] + tail,
            "incident": ["incident.diagnose"],
        }[self.task]

    def plan(self, dry: bool = False) -> Plan:
        steps = [
            {
                "action": action,
                "args": {"query": self.question}
                if action != "dataset.select"
                else {"dataset": "local" if self.task == "fit" else "GSE66666"},
            }
            for action in self.actions()
        ]
        entry = {
            "qc": "adaptive_qc",
            "post_de": "post_de",
            "incident": "self_healing",
            "study": "supervisor",
        }.get(self.task, "smart_launch")
        return Plan.model_validate(
            {
                "entry": entry,
                "steps": steps,
                "study": self.model_dump(),
                "mode": "dry-run" if dry else "supervised",
            }
        )
