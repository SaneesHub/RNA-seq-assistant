"""Project boundaries, transactional state and offline audit replay."""

import json
import os
import re
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .policy import Data, clean, encode, sha


def now() -> str:
    return datetime.now(UTC).isoformat()


def identifier(value: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", value):
        raise ValueError("Invalid local identifier")
    return value


class Store:
    """Own one project's SQLite file and append-only event outbox."""

    def __init__(self, home: Path, project: str, readonly: bool = False):
        self.home = home.resolve()
        self.project = identifier(project)
        self.root = self.home / "projects" / self.project
        self.logs = self.root / "events"
        self.files = self.root / "artifacts"
        self.session: list[str] = []
        path = self.root / "state.sqlite"
        for folder in (self.root.parent, self.root, self.logs, self.files, self.root / "indexes"):
            if folder.is_symlink():
                raise ValueError("Linked project directory")
            if not readonly:
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
            raise ValueError("Linked database")
        self.db = sqlite3.connect(
            path.as_uri() + ("?mode=ro" if readonly else "?mode=rwc"),
            uri=True,
            timeout=10,
            isolation_level=None,
        )
        if readonly:
            return
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS prefs(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS decisions(scope TEXT, step TEXT, body TEXT NOT NULL,
            PRIMARY KEY(scope,step));
        CREATE TABLE IF NOT EXISTS claims(scope TEXT, step TEXT, receipt TEXT,
            PRIMARY KEY(scope,step));
        CREATE TABLE IF NOT EXISTS events(run TEXT, seq INTEGER, header TEXT, payload TEXT,
            PRIMARY KEY(run,seq));
        CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, run TEXT,
            signature TEXT, size INTEGER);
        """)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def get(self, run_id: str) -> Data:
        row = self.db.execute("SELECT body FROM runs WHERE id=?", (identifier(run_id),)).fetchone()
        if not row:
            raise ValueError("Unknown run in this project")
        run: Data = json.loads(row[0])
        if run["project"] != self.project:
            raise ValueError("Foreign run")
        return run

    def remember(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO prefs VALUES (?,?)", (key, value))

    def preference(self, key: str, default: str = "") -> str:
        row = self.db.execute("SELECT value FROM prefs WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def history(self) -> list[Data]:
        rows = self.db.execute("SELECT body FROM runs ORDER BY rowid DESC")
        return [
            {k: r[k] for k in ("id", "state", "revision", "version", "scope", "cursor")}
            for r in (json.loads(row[0]) for row in rows)
        ]

    def event(self, r: Data, kind: str, outcome: str, payload: Data, ms: int = 0) -> None:
        data = clean(payload)
        r["seq"] += 1
        header = dict(
            v=1,
            kind="event",
            project_id=self.project,
            run_id=r["id"],
            seq=r["seq"],
            event_id=uuid4().hex,
            step_id=f"s{r['cursor']}" if r["cursor"] < len(r["plan"]["steps"]) else None,
            at=now(),
            type=kind,
            outcome=outcome,
            payload_sha256=sha(data),
            elapsed_ms=ms,
        )
        self.db.execute(
            "INSERT INTO events VALUES(?,?,?,?)", (r["id"], r["seq"], encode(header), encode(data))
        )

    def save(self, r: Data, state: str, reason: str) -> None:
        before = r["state"]
        r.update(state=state, version=r["version"] + 1, reason=reason)
        self.event(
            r,
            "state",
            "ok",
            dict(
                before=before,
                after=state,
                reason=reason,
                revision=r["revision"],
                scope=r["scope"],
                version=r["version"],
            ),
        )
        self.db.execute("INSERT OR REPLACE INTO runs VALUES(?,?)", (r["id"], encode(r)))

    def audit(self, run_id: str, export: bool = False) -> list[Data]:
        """Match every line against the outbox. Only export can append a missing suffix."""
        r = self.get(run_id)
        path = self.logs / (run_id + ".jsonl")
        if path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
            raise ValueError("Linked event stream")
        raw = path.read_text() if path.exists() else ""
        if raw and not raw.endswith("\n"):
            raise ValueError("Torn audit line")
        lines = raw.splitlines()
        rows = self.db.execute(
            "SELECT header,payload FROM events WHERE run=? ORDER BY seq", (run_id,)
        ).fetchall()
        if r["seq"] != len(rows) or len(lines) > len(rows):
            raise ValueError("Inconsistent event stream")
        result = []
        for i, (header, payload) in enumerate(rows):
            h = json.loads(header)
            body = json.loads(payload)
            if (
                h["seq"] != i + 1
                or h["project_id"] != self.project
                or h["run_id"] != run_id
                or h["payload_sha256"] != sha(body)
            ):
                raise ValueError("Invalid audit payload")
            target = self.logs / (h["payload_sha256"] + ".json")
            if target.is_symlink():
                raise ValueError("Linked audit payload")
            if export and not target.exists():
                with target.open("x") as f:
                    f.write(payload)
            if not target.is_file() or target.read_text() != payload:
                raise ValueError("Missing or altered audit payload")
            if i >= len(lines):
                if not export:
                    raise ValueError("Incomplete export. Resume to flush the outbox.")
                with path.open("a") as out:
                    out.write(header + "\n")
                    out.flush()
                    os.fsync(out.fileno())
            elif lines[i] != header:
                raise ValueError("Altered event stream")
            result.append({"event": h, "payload": body})
        return result

    def flush(self, run_id: str) -> None:
        with self.transaction():
            self.audit(run_id, True)

    def replay(self, run_id: str) -> list[Data]:
        """Read a consistent snapshot without creating a grant or invoking any tool."""
        self.db.execute("BEGIN")
        try:
            return self.audit(run_id)
        finally:
            self.db.rollback()


def breakdown(root: Path) -> tuple[dict[str, int], dict[str, int]]:
    """Partition logical file sizes once. Per-study folders are a subset of studies."""
    categories = dict.fromkeys(
        ("studies", "inbox", "artifacts", "experiments", "events", "indexes", "database", "other"),
        0,
    )
    studies: dict[str, int] = {}
    seen: set[tuple[int, int]] = set()
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        identity = info.st_dev, info.st_ino
        if not stat.S_ISREG(info.st_mode) or identity in seen:
            continue
        seen.add(identity)
        parts = path.relative_to(root).parts
        name = parts[0]
        if name == "state.sqlite":
            name = "database"
        categories[name if name in categories else "other"] += info.st_size
        if name == "studies" and len(parts) > 2:
            studies[parts[1]] = studies.get(parts[1], 0) + info.st_size
    return categories, studies


def candidates(store: Store) -> Data:
    """Keep cleanup arguments separate from explanatory metadata. Recheck on execution."""
    files = []
    owners: Data = {}
    blocked = 0
    for artifact, run in store.db.execute("SELECT id,run FROM files ORDER BY rowid DESC"):
        try:
            item = inspect(store, artifact)
            record = store.get(run)
            action = next(
                (
                    step["action"]
                    for step, out in zip(record["plan"]["steps"], record["outputs"], strict=False)
                    if out.get("artifact") == artifact
                ),
                None,
            )
            if action not in ("knowledge.lookup", "dataset.select"):
                raise ValueError("Unverified owner")
        except (OSError, ValueError):
            blocked += 1
            continue
        files.append(item)
        owners[artifact] = {"run": run, "action": action}
    return {"files": files, "owners": owners, "protected_files": blocked}


def space(store: Store) -> Data:
    """Return one quota estimate, independent disk limits and nested project details."""
    from .doctor import storage_snapshot

    lock = json.loads(Path("locks/pilot.json").read_text())
    stand = os.environ.get("RNA_UI8_STAND") == "1" and store.home.name in ("ui8-stand", "ui8-check")
    totals, free = storage_snapshot(
        Path.cwd(),
        store.home.parent if stand else store.home,
        Path.home() / "pet-test-m0",
        lock,
        "microsoft" in os.uname().release.lower(),
    )
    used = sum(totals.values()) if totals is not None else None
    categories, studies = breakdown(store.root)
    return {
        "project_bytes": sum(categories.values()),
        "categories": categories,
        "study_bytes": studies,
        "database": categories["database"],
        "quota_categories": totals,
        "disks": free,
        "free_bytes": free["linux"],
        "quota_bytes": lock["quota_bytes"],
        "retained_estimate": used,
        "remaining_estimate": lock["quota_bytes"] - used if used is not None else None,
        **candidates(store),
    }


def signature(path: Path) -> str:
    from .doctor import digest

    st = path.lstat()
    if path.is_symlink() or not path.is_file() or st.st_nlink != 1:
        raise ValueError("Unsafe artifact")
    return sha([st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, digest(path)])


def inspect(store: Store, artifact: str) -> Data:
    row = store.db.execute(
        "SELECT run,signature,size FROM files WHERE id=?", (identifier(artifact),)
    ).fetchone()
    if not row or store.files.is_symlink() or store.root.is_symlink():
        raise ValueError("Unknown project artifact")
    path = store.files / artifact
    if not path.exists() or signature(path) != row[1] or path.stat().st_size != row[2]:
        raise ValueError("Missing or modified artifact")
    if store.get(row[0])["state"] not in ("SUCCEEDED", "CANCELLED", "FAILED", "PARTIAL"):
        raise ValueError("Active artifact")
    return {"artifact": artifact, "fingerprint": row[1], "size": row[2]}


def remove(store: Store, args: Data) -> Data:
    """Delete exactly one verified inactive derivative while holding the project write lock."""
    with store.transaction():
        if inspect(store, args["artifact"]) != args:
            raise ValueError("Cleanup target changed")
        (store.files / args["artifact"]).unlink()
        store.db.execute("DELETE FROM files WHERE id=?", (args["artifact"],))
    return {
        "removed": args["artifact"],
        "logical_bytes": args["size"],
        "replay": "audit retained",
        "resume": "regenerate the derived file",
    }
