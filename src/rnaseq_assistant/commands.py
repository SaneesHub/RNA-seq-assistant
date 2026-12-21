"""Command-line access to the shared local executor."""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

import typer
from pydantic import ValidationError

from .engine import Engine
from .policy import Data, Plan, clean, read_object
from .store import Store, inspect, space

app = typer.Typer(no_args_is_help=True)


@app.callback()
def project(ctx: typer.Context, project: Annotated[str, typer.Option()] = "pilot") -> None:
    """Select a private project namespace."""
    ctx.obj = project


@contextmanager
def context(ctx: typer.Context, readonly: bool = False) -> Iterator[Store]:
    home = Path(os.environ.get("RNA_HOME", Path.home() / ".local/share/pet-test-m2"))
    try:
        store = Store(home, ctx.obj, readonly)
        try:
            yield store
        finally:
            store.db.close()
    except ValidationError as exc:
        typer.echo("Invalid plan: " + ", ".join(e["type"] for e in exc.errors()), err=True)
        raise typer.Exit(2) from exc
    except (ValueError, OSError, sqlite3.Error, KeyError) as exc:
        typer.echo(f"Request stopped: {clean(str(exc))}", err=True)
        raise typer.Exit(2) from exc


def show(value: object) -> None:
    typer.echo(json.dumps(value, ensure_ascii=False, indent=2))


def start(store: Store, data: Data) -> None:
    engine = Engine(store)
    r = engine.prepare(Plan.model_validate(data))
    advance(engine, r["id"])


def advance(engine: Engine, run: str) -> None:
    result = engine.resume(run)
    show(result)
    if result["state"] == "FAILED":
        raise typer.Exit(1)


def single(store: Store, action: str, args: Data, dry: bool) -> None:
    start(
        store,
        {"mode": "dry-run" if dry else "supervised", "steps": [{"action": action, "args": args}]},
    )


@app.command()
def plan(ctx: typer.Context, query: str, dry_run: bool = False) -> None:
    """Route one RU or EN request. Only the local pilot is selectable in M3."""
    from .supervisor import route

    with context(ctx) as store:
        start(store, route(query, dry_run).model_dump())


@app.command()
def chat(ctx: typer.Context) -> None:
    """Preview requests in one session. Use + to extend the last request or /exit to end."""
    from .supervisor import route

    with context(ctx) as store:
        while True:
            line = typer.prompt("Request").strip()
            if line == "/exit":
                return
            if line.startswith("+") and store.session:
                line = store.session[-1] + " " + line[1:].strip()
            proposed = route(line, True)
            store.session = (store.session + [line])[-8:]
            start(store, proposed.model_dump())


@app.command()
def submit(ctx: typer.Context, path: Path) -> None:
    """Validate a typed JSON plan and advance to its first checkpoint."""
    with context(ctx) as store:
        data = Plan.model_validate(read_object(path.read_text()))
        start(store, data.model_dump())


@app.command()
def revise(ctx: typer.Context, run: str, path: Path, version: int) -> None:
    """Replace a pending plan. Grants from the old scope cannot be used."""
    with context(ctx) as store:
        e = Engine(store)
        e.prepare(Plan.model_validate(read_object(path.read_text())), run, version)
        advance(e, run)


@app.command()
def status(ctx: typer.Context, run: str) -> None:
    """Show the current revision, decision context and scope."""
    with context(ctx, True) as s:
        show(Engine(s).status(run))


@app.command()
def history(ctx: typer.Context) -> None:
    """List project runs, including pending decisions."""
    with context(ctx, True) as s:
        show(s.history())


@app.command()
def decide(
    ctx: typer.Context,
    run: str,
    decision: Literal["approve", "reject"],
    scope: str,
    step: str,
    version: int,
) -> None:
    """Bind the user's response to a displayed step, version and scope."""
    with context(ctx) as store:
        show(Engine(store).decide(run, decision, scope, step, version))


@app.command()
def resume(ctx: typer.Context, run: str) -> None:
    """Continue a run without repeating completed effects."""
    with context(ctx) as store:
        advance(Engine(store), run)


@app.command()
def replay(ctx: typer.Context, run: str) -> None:
    """Read verified historical events without inference, dispatch or network."""
    with context(ctx, True) as store:
        show(store.replay(run))


@app.command()
def index(ctx: typer.Context, path: Path, dry_run: bool = False) -> None:
    """Propose an immutable local document snapshot for review."""
    with context(ctx) as store:
        single(store, "knowledge.refresh", read_object(path.read_text()), dry_run)


@app.command()
def ask(
    ctx: typer.Context,
    query: str,
    variant: str = "llm_rag",
    snapshot: str = "",
    evaluation: bool = False,
    online_term: str = "",
    dry_run: bool = False,
) -> None:
    """Ask offline by default. Only an explicit public term can reach PubMed on a gap."""
    with context(ctx) as store:
        single(
            store,
            "knowledge.lookup",
            dict(
                query=query,
                variant=variant,
                snapshot=snapshot,
                evaluation=evaluation,
                online_term=online_term,
            ),
            dry_run,
        )


@app.command()
def storage(ctx: typer.Context) -> None:
    """List private derivatives and estimated disk headroom."""
    with context(ctx) as store:
        show(space(store))


@app.command()
def cleanup(ctx: typer.Context, artifact: str, dry_run: bool = False) -> None:
    """Preview removal of one inactive derivative. Explicit consent is required."""
    with context(ctx) as store:
        single(store, "storage.delete", inspect(store, artifact), dry_run)


@app.command()
def locale(ctx: typer.Context, language: Literal["ru", "en"]) -> None:
    """Remember a language preference for this project only."""
    with context(ctx) as store:
        store.remember("locale", language)
        show({"locale": store.preference("locale")})


@app.command()
def stage(ctx: typer.Context, path: Path) -> None:
    """Copy one explicitly supplied file into the project's immutable inbox."""
    from .workflow import upload

    with context(ctx) as store:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 100_000_000:
            raise ValueError("Expected a regular local file up to 100 MB")
        show({"file": path.name, "sha256": upload(store, path.name, path.read_bytes())})


@app.command()
def study(ctx: typer.Context, path: Path, dry_run: bool = False) -> None:
    """Prepare a typed scientific task from JSON and wait at critical decisions."""
    from .study import Request

    with context(ctx) as store:
        request = Request.model_validate(read_object(path.read_text()))
        start(store, request.plan(dry_run).model_dump())


@app.command()
def resolve(
    ctx: typer.Context, run: str, decision: Literal["stop", "repeat", "revise"], version: int
) -> None:
    """Resolve a cohort mismatch. A new selection requires separate approval."""
    with context(ctx) as store:
        show(Engine(store).resolve(run, decision, version))


@app.command()
def annotations(ctx: typer.Context) -> None:
    """Prepare the verified Arabidopsis GO release in the shared environment cache."""
    from .enrichment import prepare_go

    with context(ctx) as store:
        show({"cache": str(prepare_go(store.home, True))})


@app.command()
def experiment(ctx: typer.Context) -> None:
    """Run the three-variant development control on approved local documentation."""
    from .experiments import compare

    with context(ctx) as store:
        show(compare(store))
