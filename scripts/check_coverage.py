"""Enforce all six section 8 thresholds on statement and branch counts."""

import json
from pathlib import Path
from typing import Any

Data = dict[str, Any]
ROOT = "src/rnaseq_assistant"
SCOPES = {
    "project": (80, ()),
    "policy": (95, ("policy",)),
    "validation": (90, ("policy", "study", "statistics", "qc")),
    "supervisor": (85, ("supervisor",)),
    "agents_tools": (
        80,
        (
            "engine",
            "workflow",
            "launch",
            "qc",
            "qc_advice",
            "statistics",
            "enrichment",
            "report",
            "healing",
            "knowledge",
            "experiments",
            "benchmark",
            "rehearsal",
        ),
    ),
    "tracing_replay": (85, ("store",)),
    # Keep the original module checks in addition to the group gates.
    "policy_module": (95, ("policy",)),
    "store": (85, ("store",)),
    "engine": (80, ("engine",)),
    "knowledge": (80, ("knowledge",)),
}
FUNCTIONS = {
    "validation": (
        "workflow",
        ("inbox", "upload", "pins", "columns", "usable_results", "preflight", "Domain.file"),
    ),
    "policy": ("engine", ("approval_scope", "Engine.decide", "Engine._grants", "Engine._claim")),
    "tracing_replay": ("engine", ("Engine._record", "Engine._finish")),
}


def evaluate(report: Data) -> Data:
    if not report["meta"]["branch_coverage"]:
        raise ValueError("Branch coverage required")
    files = report["files"]
    expected = {p.as_posix() for root in (ROOT, "scripts") for p in Path(root).rglob("*.py")}
    if expected != files.keys():
        raise ValueError(f"Unexpected coverage scope: {sorted(expected ^ files.keys())}")
    result = {}
    for name, (minimum, modules) in SCOPES.items():
        paths = [f"{ROOT}/{module}.py" for module in modules] or sorted(files)
        parts = {path: files[path]["summary"] for path in paths}
        if name in FUNCTIONS:
            module, functions = FUNCTIONS[name]
            source = f"{ROOT}/{module}.py"
            for func in functions:
                parts[f"{source}:{func}"] = files[source]["functions"][func]["summary"]
        hit = sum(p["covered_lines"] + p["covered_branches"] for p in parts.values())
        total = sum(p["num_statements"] + p["num_branches"] for p in parts.values())
        if total <= 0 or not 0 <= hit <= total:
            raise ValueError(f"Invalid coverage counts for {name}")
        result[name] = {
            "minimum": minimum,
            "covered": hit,
            "total": total,
            "percent": round(100 * hit / total, 4),
            "passed": 100 * hit >= minimum * total,
            "members": list(parts),
        }
    return result


def main() -> None:
    report = json.loads(Path(".runtime/coverage.json").read_text())
    gates = evaluate(report)
    Path(".runtime/coverage-gates.json").write_text(json.dumps(gates, indent=2) + "\n")
    for name, row in gates.items():
        print(f"{name} {row['percent']:.2f}% (required {row['minimum']}%)")
    failed = [name for name, row in gates.items() if not row["passed"]]
    if failed:
        raise SystemExit("Coverage below threshold: " + ", ".join(failed))


if __name__ == "__main__":
    main()
