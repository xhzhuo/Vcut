"""Process-tree cancellation tests for Web manual tasks."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import pytest

from vcut.web.process_control import (
    close_job_handle,
    start_managed_process,
    terminate_process_tree,
)


def _windows_process_is_running(pid: int) -> bool:
    synchronize = 0x00100000
    wait_timeout = 0x00000102
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == wait_timeout
    finally:
        kernel32.CloseHandle(handle)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process-tree behavior")
def test_managed_abort_stops_parent_and_child_process(tmp_path) -> None:
    child_pid_file = tmp_path / "child.pid"
    child_code = "import time; time.sleep(60)"
    parent_code = (
        "import pathlib, subprocess, sys, time; "
        f"p=subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        f"pathlib.Path({str(child_pid_file)!r}).write_text(str(p.pid), encoding='utf-8'); "
        "time.sleep(60)"
    )
    managed = start_managed_process(
        [sys.executable, "-c", parent_code],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=str(tmp_path),
    )
    child_pid = 0
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not child_pid_file.exists():
            time.sleep(0.02)
        assert child_pid_file.exists()
        child_pid = int(child_pid_file.read_text(encoding="utf-8"))
        assert _windows_process_is_running(managed.process.pid)
        assert _windows_process_is_running(child_pid)

        result = terminate_process_tree(
            managed.process,
            job_handle=managed.job_handle,
            timeout_seconds=5,
        )

        assert result.stopped is True
        assert managed.process.poll() is not None
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and _windows_process_is_running(child_pid):
            time.sleep(0.02)
        assert not _windows_process_is_running(child_pid)
    finally:
        if managed.process.poll() is None:
            managed.process.kill()
            managed.process.wait(timeout=5)
        close_job_handle(managed.job_handle)
