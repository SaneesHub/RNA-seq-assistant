"""English CLI for M2 diagnostics."""

import json
import os
from pathlib import Path
from typing import Annotated

import typer

from .commands import app as core
from .doctor import diagnose

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)
app.add_typer(core, name="core")
DEFAULT_PILOT = Path.home() / "pet-test-m0"


@app.callback()
def main() -> None:
    """Inspect the local RNA-seq environment."""


@app.command()
def doctor(
    pilot: Annotated[Path, typer.Option(help="M0 directory.")] = DEFAULT_PILOT,
    extra_bytes: Annotated[int, typer.Option(min=0, help="Additional peak bytes.")] = 0,
    deep: Annotated[bool, typer.Option(help="Also hash all FASTQ files.")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Inspect local resources and write a versioned manifest without downloading data."""
    home = Path(os.getenv("RNA_HOME", Path.home() / ".local/share/pet-test-m2"))
    try:
        report = diagnose(Path.cwd(), pilot, home, extra_bytes, deep)
        out = Path(".runtime/manifests") / (report["run_id"] + ".json")
        out.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(report, indent=2)
        with out.open("x", encoding="utf-8") as stream:
            stream.write(data + "\n")
    except (OSError, ValueError, KeyError) as exc:
        typer.echo(f"Preflight error: {exc}. Check the checkout root and locks.", err=True)
        raise typer.Exit(2) from exc
    if as_json:
        typer.echo(data)
    else:
        for check in report["checks"]:
            status = "OK" if check["ok"] else "FAIL"
            typer.echo(f"{status} {check['name']}  {check['observed']} {check['remedy']}".rstrip())
        typer.echo(f"Manifest: {out}")
    if not report["ok"]:
        raise typer.Exit(1)
