"""Managed subprocess launch and verified process-tree termination."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
from ctypes import wintypes
from dataclasses import dataclass


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ManagedProcess:
    process: subprocess.Popen
    job_handle: int | None = None


@dataclass(frozen=True)
class TerminationResult:
    stopped: bool
    method: str
    detail: str = ""


if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.TerminateJobObject.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


def _create_windows_job(proc: subprocess.Popen) -> int | None:
    if sys.platform != "win32":
        return None
    job = _kernel32.CreateJobObjectW(None, None)
    if not job:
        logger.warning("CreateJobObjectW failed: %d", ctypes.get_last_error())
        return None
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not _kernel32.SetInformationJobObject(
        job,
        _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        error = ctypes.get_last_error()
        _kernel32.CloseHandle(job)
        logger.warning("SetInformationJobObject failed: %d", error)
        return None
    process_handle = wintypes.HANDLE(int(getattr(proc, "_handle")))
    if not _kernel32.AssignProcessToJobObject(job, process_handle):
        error = ctypes.get_last_error()
        _kernel32.CloseHandle(job)
        logger.warning("AssignProcessToJobObject failed for PID=%d: %d", proc.pid, error)
        return None
    return int(job)


def close_job_handle(job_handle: int | None) -> None:
    if sys.platform == "win32" and job_handle:
        _kernel32.CloseHandle(wintypes.HANDLE(job_handle))


def start_managed_process(command: list[str], **kwargs) -> ManagedProcess:
    launch_kwargs = dict(kwargs)
    if sys.platform == "win32":
        launch_kwargs["creationflags"] = int(launch_kwargs.get("creationflags", 0)) | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        launch_kwargs["start_new_session"] = True
    proc = subprocess.Popen(command, **launch_kwargs)
    return ManagedProcess(process=proc, job_handle=_create_windows_job(proc))


def terminate_process_tree(
    proc: subprocess.Popen,
    *,
    job_handle: int | None = None,
    timeout_seconds: float = 5.0,
) -> TerminationResult:
    if proc.poll() is not None:
        return TerminationResult(True, "already_exited")

    if sys.platform == "win32" and job_handle:
        if _kernel32.TerminateJobObject(wintypes.HANDLE(job_handle), 130):
            try:
                proc.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                pass
            if proc.poll() is not None:
                return TerminationResult(True, "windows_job")
        if proc.poll() is not None:
            return TerminationResult(True, "already_exited")

    if sys.platform == "win32":
        completed = subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        try:
            proc.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            pass
        if proc.poll() is not None:
            return TerminationResult(
                True,
                "taskkill" if completed.returncode == 0 else "already_exited",
            )
        detail = (completed.stderr or completed.stdout or "taskkill failed").strip()
    else:
        detail = "process group did not stop"
        try:
            os.killpg(os.getpgid(proc.pid), 15)
            proc.wait(timeout=timeout_seconds)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if proc.poll() is not None:
            return TerminationResult(True, "process_group")

    try:
        proc.kill()
        proc.wait(timeout=timeout_seconds)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return TerminationResult(False, "unverified", detail)


__all__ = [
    "ManagedProcess",
    "TerminationResult",
    "close_job_handle",
    "start_managed_process",
    "terminate_process_tree",
]
