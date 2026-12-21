"""Streamlit navigation and one start per saved preview, using the engine transaction."""

from pathlib import Path

from rnaseq_assistant.engine import Engine, active_manifest, scope
from rnaseq_assistant.policy import Data, read_object
from rnaseq_assistant.store import Store
from rnaseq_assistant.study import Request


class Changed(ValueError):
    """The reviewed parameters or inputs are no longer current."""


class AlreadyOpen(Exception):
    """A different tab has already created this record."""


def example_settings() -> Data:
    settings: Data = read_object(Path("M4-results/pilot.json").read_text())["pilot"]
    return settings


def guided(db: Store) -> Data | None:
    """Find the latest open exercise first, then the latest outcome, including older M4 runs."""
    if db.project != "demo4":
        return None
    cfg = example_settings()
    outcome = None
    for row in db.history():
        rid = row["id"]
        run = db.get(rid)
        if run["plan"].get("study") != cfg or db.preference("started." + rid):
            continue
        if row["state"] == "PREVIEWED" and not current(db, run):
            continue
        if row["state"] in ("WAITING", "READY", "RUNNING", "RECONCILING", "PREVIEWED"):
            return row
        if outcome is None:
            outcome = row
    return outcome


def current(db: Store, preview: Data) -> bool:
    """Only a canonical unaltered study can be rebuilt in supervised mode."""
    try:
        plan = preview["plan"]
        q = Request.model_validate(plan["study"])
        return (
            preview["state"] == "PREVIEWED"
            and not q.approved_ids
            and preview["scope"] == scope(preview)
            and plan == q.plan(True).model_dump()
            and preview["manifest"] == active_manifest(db, plan)
        )
    except (OSError, ValueError, KeyError):
        return False


class PanelStore(Store):
    """Attach the preview link inside the same BEGIN IMMEDIATE as Engine.prepare."""

    reviewing: Data | None = None
    exercise = False

    def save(self, r: Data, state: str, reason: str) -> None:
        if r["state"] == "PLANNING":
            if self.exercise:
                previous = guided(self)
                if previous and previous["state"] in (
                    "WAITING",
                    "READY",
                    "RUNNING",
                    "RECONCILING",
                    "PREVIEWED",
                ):
                    raise AlreadyOpen(previous["id"])
            if self.reviewing is not None:
                preview = self.reviewing
                link = "started." + preview["id"]
                existing = self.preference(link)
                if existing:
                    raise AlreadyOpen(existing)
                if (
                    state != "READY"
                    or not current(self, self.get(preview["id"]))
                    or self.get(preview["id"])["scope"] != preview["scope"]
                    or r["manifest"] != preview["manifest"]
                    or r["plan"] != {**preview["plan"], "mode": "supervised"}
                ):
                    raise Changed
                if title := self.preference("title." + preview["id"]):
                    self.remember("title." + r["id"], title)
                self.remember(link, r["id"])
                self.remember("preview." + r["id"], preview["id"])
        super().save(r, state, reason)

    def preview(self, request: Request, *, exercise: bool = False) -> str:
        self.exercise = exercise
        try:
            return str(Engine(self).prepare(request.plan(True))["id"])
        except AlreadyOpen as other:
            return str(other.args[0])
        finally:
            self.exercise = False

    def start(self, preview: Data) -> tuple[str, bool]:
        """Only the transaction that creates the run may advance it automatically."""
        if not current(self, preview):
            raise Changed
        self.reviewing = preview
        try:
            plan = Request.model_validate(preview["plan"]["study"]).plan()
            return str(Engine(self).prepare(plan)["id"]), True
        except AlreadyOpen as other:
            return str(other.args[0]), False
        finally:
            self.reviewing = None
