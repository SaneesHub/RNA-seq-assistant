"""Offline preflight and CLI regression tests."""

import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rnaseq_assistant import cli
from rnaseq_assistant import doctor as d

ROOT = Path(__file__).parents[1]
LOCK = json.loads((ROOT / "locks/pilot.json").read_text())


def test_project_quota_boundary() -> None:
    quota = d.project_quota()
    assert quota == LOCK["quota_bytes"] == 60_000_000_000
    used = 50_000_000_000
    assert all(c.ok for c in d.budget(used, quota - used, quota, {"host": quota}))
    exceeded = d.budget(used, quota - used + 1, quota, {"host": quota})
    assert [c.name for c in exceeded if not c.ok] == ["quota"]


def test_disk_limits() -> None:
    assert all(c.ok for c in d.budget(10, 5, 15, {"host": 5}))
    assert not d.budget(11, 5, 15, {"host": 9})[0].ok
    limits = d.budget(1, 5, 15, {"guest": 500, "host": 4})
    assert [c.name for c in limits if not c.ok] == ["disk.host"]
    with pytest.raises(ValueError):
        d.budget(1, -1, 15, {})


@pytest.mark.parametrize("value", ["", "tool 13.0.3", "tool 3.0.31", "tool 3.0.3.1"])
def test_version_failures(value: str) -> None:
    check = d.version("prefetch", value, "3.0.3")
    assert not check.ok and "3.0.3" in check.remedy


def test_probe() -> None:
    assert d.probe(sys.executable, "-c", "print('OK')") == "OK"
    assert d.probe("no-such-program-m2") == ""
    assert d.probe(sys.executable, "-c", "raise SystemExit(1)") == ""


def test_engines(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "probe", lambda *args: "")
    assert not d.engines(LOCK, True)[0].ok
    monkeypatch.setattr(d, "probe", lambda *args: "Linux")
    assert not d.engines(LOCK, True)[0].ok
    assert [c.ok for c in d.engines(LOCK, False)] == [True, False, False]


def test_python_lock(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname="typer"\nversion="0"\n'
        '[[package]]\nname="nonexistent-m2-test"\nversion="1"\n'
    )
    result = d.packages(tmp_path)
    assert not result.ok and "typer" in result.observed and "nonexistent" in result.observed


def test_missing_and_corrupt_pilot(tmp_path: Path) -> None:
    (tmp_path / "fastq").mkdir()
    read = tmp_path / "fastq/SRR1871481.fastq.gz"
    read.write_bytes(b"corrupt")
    basic = d.inputs(ROOT, tmp_path, LOCK, False)
    deep = d.inputs(ROOT, tmp_path, LOCK, True)
    assert [x.ok for x in basic if x.name.endswith(read.name)] == [True]
    assert not any(c.ok for c in deep)
    assert all(c.remedy for c in deep)


def test_cli_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli.app, ["doctor"]).exit_code == 2
    assert runner.invoke(cli.app, ["doctor", "--extra-bytes", "-1"]).exit_code == 2
    for ok in (True, False):
        item = {"ok": ok, "checks": [], "run_id": str(ok)}
        monkeypatch.setattr(cli, "diagnose", lambda *args, value=item: value)
        out = runner.invoke(cli.app, ["doctor", "--json"])
        assert out.exit_code == int(not ok)
        assert json.loads(out.stdout) == item
        assert json.loads(Path(f".runtime/manifests/{ok}.json").read_text()) == item


def test_offline_diagnosis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def simulated(*args: str) -> str:
        if args[0] == "du":
            return "1000 project"
        if args[:2] == ("docker", "info"):
            return "Docker Desktop|29|8188510208|fake"
        if args[:2] == ("docker", "image"):
            return "\n".join(item["id"] for item in LOCK["images"])
        if args[:2] == ("docker", "volume"):
            return LOCK["models_volume"]
        return ""

    monkeypatch.setattr(d, "probe", simulated)
    monkeypatch.setattr(d.platform, "release", lambda: "microsoft")
    report = d.diagnose(ROOT, tmp_path, tmp_path, LOCK["quota_bytes"], False)
    assert not report["ok"]
    assert report["expected"]["pipeline_commit"] == LOCK["pipeline_commit"]
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["images"]["ok"] and not checks["quota"]["ok"]
    assert not checks["java"]["ok"]
    assert report["sha256"]["uv.lock"] == d.digest(ROOT / "uv.lock")


@pytest.mark.heavy
def test_real_pilot() -> None:
    out = CliRunner().invoke(cli.app, ["doctor", "--deep"])
    assert out.exit_code == 0, out.stdout
    assert "OK images" in out.stdout and out.stdout.count("OK fastq/") == 6
