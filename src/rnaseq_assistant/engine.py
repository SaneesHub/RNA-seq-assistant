"""Single dispatcher for trusted plans, resumable receipts and scoped user decisions."""

import json
import resource
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal
from uuid import uuid4

from .doctor import LOCK_FILES, digest, project_quota
from .knowledge import PROMPT, Knowledge
from .policy import GRANT, POLICY, Data, Plan, authorize, clean, contract, encode, sha
from .store import Store, inspect, now, remove, signature

CLEANUP = "Only the derived file is removed. Replay retains decisions. Regenerate for reuse."


def manifest() -> Data:
    """Bind the plan to versioned inputs, policies and the installed tool code."""
    return {
        "files": {
            f: digest(Path(f)) for f in (*LOCK_FILES, "docs/architecture/contracts/pilot.jsonl")
        },
        "source": {f.name: digest(f) for f in sorted(Path(__file__).parent.glob("*.py"))},
        "prompt": sha(PROMPT),
        "policy": POLICY,
    }


def active_manifest(store: Store, data: Data) -> Data:
    snapshot = manifest()
    if data.get("study"):
        from .workflow import pins

        snapshot["study"] = pins(store, data["study"])
    return snapshot


def scope(r: Data) -> str:
    return sha({k: r[k] for k in ("project", "id", "revision", "plan", "manifest")})


def approval_scope(r: Data, step: str) -> Data:
    """Fields shared by the decision writer and the dispatch-time verifier."""
    return dict(
        v=1,
        kind="approval",
        project_id=r["project"],
        run_id=r["id"],
        plan_id="main",
        revision=r["revision"],
        step_id=step,
        scope_sha256=r["scope"],
        actor="user",
    )


def pilot() -> Data:
    """Expose the frozen pilot card without downloading or selecting new data."""
    records = [
        json.loads(line)
        for line in Path("docs/architecture/contracts/pilot.jsonl").read_text().splitlines()
    ]
    return {
        "dataset": records[1],
        "cohort": records[-1],
        "samples": [x for x in records if x["kind"] == "sample"],
        "method": "Salmon",
        "quota_bytes": project_quota(),
        "scope": "Local selection only. No acquisition or analysis.",
    }


def search(args: Data) -> Data:
    """Show the single M0 candidate with an explicit limitation."""
    return {"query": args["query"], "candidate": pilot(), "source": "M0 only. Live search is M4."}


def select(args: Data) -> Data:
    """Record a local pilot selection without granting any subsequent workflow."""
    return {"selection": args["dataset"], "card": pilot()}


class Engine:
    """Only registered actions on typed plans reach the domain dispatcher."""

    def __init__(self, store: Store):
        self.store = store
        self.db = store.db
        kb = Knowledge(store)
        self.tools: dict[str, Callable[[Data], Data]] = {
            "catalog.search": search,
            "dataset.select": select,
            "knowledge.refresh": kb.publish,
            "knowledge.lookup": kb.answer,
            "storage.delete": self._remove,
        }

    def _remove(self, args: Data) -> Data:
        """Recheck the file under a lock before deletion."""
        return remove(self.store, args)

    def prepare(
        self,
        plan: Plan,
        run_id: str | None = None,
        version: int | None = None,
        *,
        revised: bool = False,
    ) -> Data:
        """Validate a new plan or supersede an undecided/declined revision."""
        data = plan.model_dump()
        if plan.study and plan.study.get("approved_ids") and not (run_id and revised):
            raise ValueError("Use resolve to revise the cohort")
        with self.store.transaction():
            if run_id:
                r = self.store.get(run_id)
                if (
                    r["state"] not in ("WAITING", "PAUSED")
                    or r["version"] != version
                    or r["reason"] == "uncertain effect"
                ):
                    raise ValueError("Revision conflict")
                r["revision"] += 1
            else:
                r = {
                    "project": self.store.project,
                    "id": uuid4().hex,
                    "state": "PLANNING",
                    "seq": 0,
                    "version": 0,
                    "revision": 1,
                }
            for step in data["steps"]:
                if step["action"] == "knowledge.lookup" and not step["args"]["evaluation"]:
                    if step["args"]["locale"] == "auto":
                        step["args"]["locale"] = self.store.preference("locale", "auto")
                if step["action"] == "knowledge.lookup" and not step["args"]["snapshot"]:
                    if step["args"]["variant"] == "llm_rag":
                        step["args"]["snapshot"] = self.store.preference("snapshot")
                if step["action"] == "storage.delete":
                    if inspect(self.store, step["args"]["artifact"]) != step["args"]:
                        raise ValueError("Stale deletion target")
            r.pop("block", None)
            r.update(plan=data, cursor=0, manifest=active_manifest(self.store, data), outputs=[])
            r["scope"] = scope(r)
            self.store.event(
                r,
                "policy",
                "skip" if plan.mode == "dry-run" else "ok",
                {"plan": contract(r), "arguments": data, "manifest": r["manifest"]},
            )
            if data["steps"][0]["action"] == "storage.delete":
                self.store.event(
                    r, "storage", "wait", {"preview": data["steps"][0], "impact": CLEANUP}
                )
            self.store.save(r, "PREVIEWED" if plan.mode == "dry-run" else "READY", "validated")
        self.store.flush(r["id"])
        return self.status(r["id"])

    def status(self, run_id: str) -> Data:
        r = self.store.get(run_id)
        r["contract"] = contract(r)
        if r["cursor"] < len(r["plan"]["steps"]):
            current = r["plan"]["steps"][r["cursor"]]
            r["step"] = f"s{r['cursor']}"
            if current["action"] == "storage.delete":
                r["impact"] = CLEANUP
            if current["action"] == "dataset.select":
                if r["plan"].get("study"):
                    r["candidate"] = r["plan"]["study"]
                else:
                    r["candidate"] = pilot()
        return r

    def decide(
        self,
        run_id: str,
        decision: Literal["approve", "reject"],
        expected: str,
        step: str,
        version: int,
        via: Literal["cli", "streamlit"] = "cli",
    ) -> Data:
        """Record one user response, never execute a tool from a button callback."""
        if decision not in ("approve", "reject") or via not in ("cli", "streamlit"):
            raise ValueError("Invalid user decision")
        with self.store.transaction():
            r = self.store.get(run_id)
            if r.get("block"):
                raise ValueError("Resolve the sample discrepancy first")
            if (
                r["scope"] != expected
                or scope(r) != expected
                or r["manifest"] != active_manifest(self.store, r["plan"])
            ):
                raise ValueError("Stale approval")
            prior = self.db.execute(
                "SELECT body FROM decisions WHERE scope=? AND step=?", (expected, step)
            ).fetchone()
            if prior:
                if json.loads(prior[0])["decision"] != decision:
                    raise ValueError("Conflicting decision")
                return self.status(run_id)
            if r["state"] != "WAITING" or r["version"] != version or step != f"s{r['cursor']}":
                raise ValueError("No matching pending request")
            record = dict(
                **approval_scope(r, step),
                approval_id=uuid4().hex,
                decision=decision,
                via=via,
                decided_at=now(),
            )
            self.db.execute("INSERT INTO decisions VALUES(?,?,?)", (expected, step, encode(record)))
            self.store.event(r, "approval", "ok", record)
            self.store.save(r, "READY" if decision == "approve" else "PAUSED", decision)
        self.store.flush(run_id)
        return self.status(run_id)

    def _grants(self, r: Data, plan: Plan) -> set[str] | None:
        """Only accept decisions matching a user event committed for this exact step."""
        actions = {f"s{i}": step.action for i, step in enumerate(plan.steps[: r["cursor"] + 1])}
        approved = set()
        rows = self.db.execute(
            """SELECT d.step, d.body, e.header FROM decisions d
               LEFT JOIN events e ON e.run=? AND e.payload=d.body WHERE d.scope=?""",
            (r["id"], r["scope"]),
        )
        for sid, body, header in rows:
            if not header or actions.get(sid) not in GRANT:
                return None
            event = json.loads(header)
            decision = json.loads(body)
            expected = approval_scope(r, sid) | {"decision": "approve"}
            if (
                event["type"] != "approval"
                or event["outcome"] != "ok"
                or event["step_id"] != sid
                or event["payload_sha256"] != sha(decision)
                or not expected.items() <= decision.items()
                or decision.get("via") not in ("cli", "streamlit")
            ):
                return None
            approved.add(actions[sid])
        return approved

    def _claim(self, run_id: str) -> Data | None:
        """Claim atomically. An unfinished effect is never submitted a second time."""
        with self.store.transaction():
            r = self.store.get(run_id)
            if r["state"] not in ("READY", "RUNNING", "RECONCILING"):
                return None
            if r["scope"] != scope(r) or active_manifest(self.store, r["plan"]) != r["manifest"]:
                self.store.save(r, "PAUSED", "scope changed")
                return None
            plan = Plan.model_validate(r["plan"])
            step = plan.steps[r["cursor"]]
            key = (r["scope"], f"s{r['cursor']}")
            prior = self.db.execute(
                "SELECT receipt FROM claims WHERE scope=? AND step=?", key
            ).fetchone()
            if prior:
                if prior[0]:
                    self.store.save(r, "RECONCILING", "verified receipt pending")
                    return {"receipt": True, "run": r}
                if r["state"] != "RECONCILING":
                    self.store.save(r, "RECONCILING", "uncertain effect")
                return None
            approved = self._grants(r, plan)
            evidence = {"action": step.action, "scope": key[0]}
            if approved is None:
                self.store.event(r, "policy", "deny", evidence)
                self.store.save(r, "PAUSED", "unverified approval")
                return None
            verdict = authorize(step.action, plan.mode, plan.profile, approved)
            self.store.event(r, "policy", verdict, evidence)
            available = bool(plan.study) or step.action in self.tools
            if verdict != "allow" or not available:
                waiting = verdict == "wait" and available
                self.store.save(
                    r,
                    "WAITING" if waiting else "PAUSED",
                    "decision required" if waiting else "not registered for this plan or denied",
                )
                return None
            self.db.execute("INSERT INTO claims VALUES(?,?,NULL)", key)
            self.store.event(r, "tool", "start", step.model_dump())
            self.store.save(r, "RUNNING", "claimed")
            return {"run": r, "action": step.action, "args": step.args}

    def _record(self, r: Data, result: Data, elapsed: int) -> None:
        with self.store.transaction():
            current = self.store.get(r["id"])
            key = (r["scope"], f"s{r['cursor']}")
            if current["scope"] != r["scope"] or current["cursor"] != r["cursor"]:
                raise ValueError("Lost claim")
            receipt = clean(
                {
                    "result": result,
                    "elapsed_ms": elapsed,
                    "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                }
            )
            self.db.execute(
                "UPDATE claims SET receipt=? WHERE scope=? AND step=? AND receipt IS NULL",
                (encode(receipt), *key),
            )

    def _finish(self, r: Data) -> None:
        with self.store.transaction():
            current = self.store.get(r["id"])
            if current["scope"] != r["scope"] or current["cursor"] != r["cursor"]:
                return
            r = current
            key = (r["scope"], f"s{r['cursor']}")
            action = r["plan"]["steps"][r["cursor"]]["action"]
            receipt = json.loads(
                self.db.execute(
                    "SELECT receipt FROM claims WHERE scope=? AND step=?", key
                ).fetchone()[0]
            )
            result = receipt["result"]
            ms = receipt["elapsed_ms"]
            for kind in ("retrieval", "model"):
                if kind in result:
                    self.store.event(r, kind, "ok", result[kind], ms)
            if action == "knowledge.refresh":
                self.store.remember("snapshot", result["snapshot"])
            if action == "storage.delete":
                self.store.event(r, "storage", "ok", result, ms)
            if action in ("dataset.select", "knowledge.lookup"):
                name = sha(key)[:32]
                target = self.store.files / name
                if self.store.files.is_symlink() or target.is_symlink():
                    raise ValueError("Unsafe output")
                if not target.exists():
                    with target.open("x") as f:
                        f.write(encode(result))
                if target.read_text() != encode(result):
                    raise ValueError("Changed output")
                self.db.execute(
                    "INSERT INTO files VALUES(?,?,?,?)",
                    (name, r["id"], signature(target), target.stat().st_size),
                )
                result["artifact"] = name
            self.store.event(r, "tool", "ok", {"action": action, **receipt}, ms)
            r["outputs"].append(result)
            r["cursor"] += 1
            if action == "pipeline.run" and result.get("blocked"):
                r["block"] = result
                self.store.save(r, "WAITING", "cohort mismatch: repeat, revise or stop")
                return
            if action in ("de.compute", "de.import") and r["plan"].get("study"):
                if not result["eligible"]:
                    r["outputs"].extend([{"skipped": True}, {"sources": [], "skipped": True}])
                    r["cursor"] += 2
                    self.store.event(r, "policy", "skip", {"reason": "No eligible method"})
                elif r["plan"]["study"]["method"] not in result["eligible"]:
                    self.store.save(r, "PAUSED", "Revise plan to select an eligible method")
                    return
            done = r["cursor"] == len(r["plan"]["steps"])
            state = "PARTIAL" if result.get("partial") else "SUCCEEDED"
            self.store.save(r, state if done else "READY", "receipt verified")

    def resume(self, run_id: str) -> Data:
        """Advance through local steps until a user decision, stop or terminal state."""
        self.store.flush(run_id)
        while claim := self._claim(run_id):
            self.store.flush(run_id)
            r = claim["run"]
            if not claim.get("receipt"):
                started = time.monotonic()
                try:
                    if r["plan"].get("study"):
                        from .workflow import Domain

                        output = Domain(self.store, r).execute(claim["action"])
                    else:
                        output = self.tools[claim["action"]](claim["args"])
                except Exception as exc:
                    with self.store.transaction():
                        r = self.store.get(run_id)
                        self.store.event(
                            r,
                            "tool",
                            "error",
                            {"action": claim["action"], "error": type(exc).__name__},
                        )
                        self.store.save(
                            r,
                            "FAILED",
                            clean(str(exc))[:240]
                            if isinstance(exc, ValueError)
                            else "tool failed, check local prerequisites",
                        )
                    break
                self._record(r, output, int((time.monotonic() - started) * 1000))
            self._finish(r)
        self.store.flush(run_id)
        return self.status(run_id)

    def resolve(self, run_id: str, decision: str, version: int) -> Data:
        """Require a new scoped plan after an explicitly resolved sample discrepancy."""
        from .statistics import design
        from .study import Request

        with self.store.transaction():
            r = self.store.get(run_id)
            if (
                r["state"] != "WAITING"
                or not r.get("block")
                or version != r["version"]
                or decision not in ("stop", "repeat", "revise")
            ):
                raise ValueError("No matching cohort discrepancy")
            data = r["plan"]["study"]
            ids = r["block"]["observed"]
            if decision == "revise":
                cohort = pilot()["cohort"]
                samples = [s for s in pilot()["samples"] if s["sample_id"] in ids]
                cohort["sample_ids"] = ids
                design(cohort, samples, ids)
                data = data | {"approved_ids": ids, "observed_sha": r["block"]["sha256"]}
            elif decision == "repeat":
                data = data | {"pipeline": "nextflow", "approved_ids": [], "observed_sha": ""}
            self.store.event(
                r, "approval", "ok", {"choice": decision, "observed": ids, "scope": r["scope"]}
            )
            self.store.save(r, "CANCELLED" if decision == "stop" else "PAUSED", "cohort decision")
        if decision == "stop":
            self.store.flush(run_id)
            return self.status(run_id)
        self.prepare(Request.model_validate(data).plan(), run_id, r["version"], revised=True)
        return self.resume(run_id)
