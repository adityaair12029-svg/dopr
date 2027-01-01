"""CLI/control-flow integration tests; native app/provider lifecycle is stubbed."""

import json
import sys
from types import SimpleNamespace

import pytest

from freefall import bench_live, cli
from freefall.audio.sources import write_wav
from freefall.config import Config


pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bench live requires the macOS app")


@pytest.fixture
def offline_bench(monkeypatch, tmp_path):
    module = bench_live
    monkeypatch.setattr(cli, "load_config", lambda *_args, **_kwargs: Config())
    events = []
    wav = tmp_path / "request.wav"
    write_wav(wav, b"\x00\x00" * 240 + b"\x00\x10" * 240, 24000)
    original_read_wav = module.read_wav

    def read_wav(path):
        events.append("read_wav")
        return original_read_wav(path)

    def make_wav(*_args):
        events.append("make_wav")
        return wav

    class OfflineBench:
        def __init__(self, *_args, **_kwargs):
            events.append("Bench")
            self.server = SimpleNamespace(close=lambda: events.append("server.close"))

        async def calibrate(self):
            events.append("calibrate")
            return []

        async def start_brain(self):
            events.append("start_brain")

        async def run_one(self, mode, run, *_args, client, **_kwargs):
            events.append(("run_one", mode, run, client))
            return module.RunResult(mode, run, client, ok=True)

    def cleanup(argv, *, check):
        assert argv == ["pkill", "-x", "FixtureApp"] and check is False
        events.append("cleanup (intercepted)")

    monkeypatch.setattr(module, "read_wav", read_wav)
    monkeypatch.setattr(module, "make_wav", make_wav)
    monkeypatch.setattr(module, "Bench", OfflineBench)
    # Local binding only: never patch the shared subprocess.run function.
    monkeypatch.setattr(module, "subprocess", SimpleNamespace(run=cleanup))
    out = tmp_path / "results"
    exported = tmp_path / "export.json"
    argv = [
        "bench",
        "live",
        "--freefall",
        str(tmp_path),
        "--fixture",
        str(tmp_path),
        "--out-dir",
        str(out),
        "--json",
        str(exported),
        "--wav",
        str(wav),
        "--live-provider",
        "fake:fixture",
        "--planner",
        "fake:fixture",
        "--runs",
        "1",
        "--modes",
        "live",
        "--pause",
        "0",
    ]
    return argv, out, exported, events


@pytest.mark.parametrize("clients", ["", " , ", " \t,\n"])
def test_cli_rejects_empty_clients_without_any_setup(offline_bench, clients, capsys):
    argv, out, exported, events = offline_bench
    rc = cli.main([*argv, "--clients", clients])
    assert rc == 2
    assert "--clients requires at least one client" in capsys.readouterr().out
    assert events == []
    assert not out.exists()
    assert not exported.exists()


def test_cli_valid_selection_is_not_an_inert_harness(offline_bench):
    argv, out, exported, events = offline_bench
    assert cli.main([*argv, "--clients", " headless, overlay "]) == 0
    report = json.loads((out / "results.json").read_text())
    assert [(r["mode"], r["run"], r["client"], r["ok"]) for r in report["runs"]] == [
        ("live", 1, "headless", True),
        ("live", 1, "overlay", True),
    ]
    assert len(report["summary"]) == 2
    assert exported.read_bytes() == (out / "results.json").read_bytes()
    assert events == [
        "read_wav",
        "Bench",
        "calibrate",
        "start_brain",
        ("run_one", "live", 1, "headless"),
        ("run_one", "live", 1, "overlay"),
        "cleanup (intercepted)",
        "server.close",
    ]


def test_cli_empty_clients_skips_implicit_tempdir_and_speech(offline_bench, monkeypatch):
    argv, out, exported, events = offline_bench
    for flag in ("--out-dir", "--wav"):
        index = argv.index(flag)
        del argv[index : index + 2]

    def mkdtemp(**_kwargs):
        events.append("mkdtemp")
        return str(out)

    # Avoid mutating the process-wide tempfile module and creating a leaked dir
    # if this validation regresses; make_wav is already safely intercepted.
    monkeypatch.setattr(bench_live, "tempfile", SimpleNamespace(mkdtemp=mkdtemp))
    assert cli.main([*argv, "--clients", " , "]) == 2
    assert events == []
    assert not out.exists()
    assert not exported.exists()
