import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from scripts import run_with_timeout


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "scripts" / "run_with_timeout.py"


def test_run_with_timeout_preserves_success_output():
    result = subprocess.run(
        [sys.executable, str(WRAPPER), "--timeout-seconds", "10", "--",
         sys.executable, "-c", "print('child-ok')"],
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0
    assert "child-ok" in result.stdout


def test_run_with_timeout_exits_nonzero_after_terminating_own_child():
    result = subprocess.run(
        [sys.executable, str(WRAPPER), "--timeout-seconds", "1", "--",
         sys.executable, "-c", "import time; time.sleep(10)"],
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 124
    assert "COMMAND_TIMEOUT after 1s" in result.stderr


def test_windows_taskkill_exception_falls_back_to_private_job_and_launched_process(monkeypatch):
    events = []

    class FakeProcess:
        pid = 2345
        def kill(self): events.append("process.kill")

    class FakeJob:
        def terminate(self): events.append("job.terminate")

    monkeypatch.setattr(run_with_timeout, "os", SimpleNamespace(name="nt"))
    def taskkill_fails(*args, **kwargs):
        raise RuntimeError("simulated taskkill failure")
    monkeypatch.setattr(run_with_timeout.subprocess, "run", taskkill_fails)

    run_with_timeout.terminate_child_tree(FakeProcess(), FakeJob())
    assert events == ["job.terminate", "process.kill"]


def test_windows_taskkill_nonzero_uses_private_job_fallback(monkeypatch):
    events = []

    class FakeProcess:
        pid = 2346
        def kill(self): events.append("process.kill")

    class FakeJob:
        def terminate(self): events.append("job.terminate")

    monkeypatch.setattr(run_with_timeout, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(run_with_timeout.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=5))
    run_with_timeout.terminate_child_tree(FakeProcess(), FakeJob())
    assert events == ["job.terminate", "process.kill"]


def test_main_continues_when_windows_job_object_cannot_be_created(monkeypatch, capsys):
    class FakeProcess:
        pid = 2347
        returncode = 0

        def communicate(self, timeout=None):
            return "child-ok\n", None

    monkeypatch.setattr(run_with_timeout, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(run_with_timeout.sys, "argv", [
        str(WRAPPER), "--timeout-seconds", "10", "--", "child.exe",
    ])
    monkeypatch.setattr(run_with_timeout.subprocess, "Popen", lambda *args, **kwargs: FakeProcess())

    def unavailable_job(_process):
        raise OSError("simulated Job Object creation failure")

    monkeypatch.setattr(run_with_timeout, "WindowsProcessJob", unavailable_job)

    assert run_with_timeout.main() == 0
    output = capsys.readouterr()
    assert "PROCESS_TREE_JOB_UNAVAILABLE: simulated Job Object creation failure" in output.err
    assert "child-ok" in output.out
