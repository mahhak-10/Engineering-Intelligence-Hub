"""Run one child command with a bounded runtime and captured combined output."""
import argparse
import ctypes
import os
import signal
import subprocess
import sys
from ctypes import wintypes


class _JobBasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
    )]


class _JobExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JobBasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class WindowsProcessJob:
    """Own a launched process and descendants; closing the job terminates its members."""

    KILL_ON_JOB_CLOSE = 0x00002000
    EXTENDED_LIMIT_INFORMATION = 9

    def __init__(self, process):
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        self._kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        self._kernel32.SetInformationJobObject.argtypes = (
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
        )
        self._kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        self._kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        self._handle = self._kernel32.CreateJobObjectW(None, None)
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _JobExtendedLimitInformation()
        info.BasicLimitInformation.LimitFlags = self.KILL_ON_JOB_CLOSE
        if not self._kernel32.SetInformationJobObject(
            self._handle, self.EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info), ctypes.sizeof(info),
        ):
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())
        if not self._kernel32.AssignProcessToJobObject(
            self._handle, wintypes.HANDLE(int(process._handle))
        ):
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)

    def terminate(self):
        """Closing this private job terminates only its assigned process tree."""
        return self.close()

    def close(self):
        if not self._handle:
            return True
        handle, self._handle = self._handle, None
        return bool(self._kernel32.CloseHandle(handle))


def terminate_child_tree(process, job=None):
    if os.name == "nt":
        # First use taskkill's tree operation; fallback is scoped to this private job.
        try:
            result = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    check=False, timeout=10)
            if result.returncode == 0:
                return
        except Exception:
            pass
        if job is not None:
            try:
                job.terminate()
            except Exception as exc:
                print(f"PROCESS_TREE_JOB_TERMINATION_FAILED: {exc}", file=sys.stderr)
        try:
            process.kill()
        except OSError:
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout-seconds", type=int, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command and args.command[0] == "--" else args.command
    if args.timeout_seconds < 1 or not command:
        parser.error("timeout must be positive and a command is required after --")
    windows_cmd = os.name == "nt" and command[0].lower().endswith((".cmd", ".bat"))
    popen_command = subprocess.list2cmdline(command) if windows_cmd else command
    job = None
    try:
        process = subprocess.Popen(
            popen_command,
            shell=windows_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=os.name != "nt",
        )
        if os.name == "nt":
            try:
                job = WindowsProcessJob(process)
            except (AttributeError, OSError) as exc:
                print(f"PROCESS_TREE_JOB_UNAVAILABLE: {exc}", file=sys.stderr)
        try:
            output, _ = process.communicate(timeout=args.timeout_seconds)
        except subprocess.TimeoutExpired:
            terminate_child_tree(process, job)
            job = None
            try:
                output, _ = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    output, _ = process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    output = ""
            except OSError:
                output = ""
            if output:
                print(output, end="" if output.endswith("\n") else "\n")
            print(f"COMMAND_TIMEOUT after {args.timeout_seconds}s: {command[0]}", file=sys.stderr)
            return 124
        if output:
            print(output, end="" if output.endswith("\n") else "\n")
        return process.returncode
    except OSError as exc:
        print(f"COMMAND_START_FAILED: {exc}", file=sys.stderr)
        return 127
    finally:
        if job is not None:
            job.close()


if __name__ == "__main__":
    raise SystemExit(main())
