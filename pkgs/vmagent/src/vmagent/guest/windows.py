"""Win32 through ctypes: the virtio-serial port, and programs in the user's session."""

from __future__ import annotations

import contextlib
import ctypes
import itertools
import msvcrt
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import TYPE_CHECKING, Final

import anyio
import anyio.abc
import anyio.to_thread

from .server import Finished

if TYPE_CHECKING:
    from collections.abc import Sequence

if sys.platform != "win32":
    msg = "vmagent.guest.windows runs on Windows only"
    raise ImportError(msg)

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
userenv = ctypes.WinDLL("userenv", use_last_error=True)

GENERIC_READ: Final = 0x80000000
GENERIC_WRITE: Final = 0x40000000
OPEN_EXISTING: Final = 3
FILE_FLAG_OVERLAPPED: Final = 0x40000000
ERROR_IO_PENDING: Final = 997
ERROR_OPERATION_ABORTED: Final = 995
INVALID_HANDLE: Final = wintypes.HANDLE(-1).value
INFINITE: Final = 0xFFFFFFFF
WAIT_TIMEOUT: Final = 0x102
MAXIMUM_ALLOWED: Final = 0x02000000
SECURITY_IMPERSONATION: Final = 2
TOKEN_PRIMARY: Final = 1
CREATE_UNICODE_ENVIRONMENT: Final = 0x400
STARTF_USESTDHANDLES: Final = 0x100
NO_SESSION: Final = 0xFFFFFFFF

PORT_PREFIX: Final = "\\\\.\\Global\\"
# vioserial fails a 64 KiB read with ERROR_NO_SYSTEM_RESOURCES (1450, measured
# 2026-12-06, virtio-win 0.1.302); qemu-ga reads 4 KiB.
READ_MAX: Final = 4096
RUNS: Final = (
    Path(os.environ.get("PROGRAMDATA", "C:\\ProgramData")) / "vmagent" / "runs"
)


class OVERLAPPED(ctypes.Structure):
    _fields_ = (
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    )


class STARTUPINFOW(ctypes.Structure):
    _fields_ = (
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    )


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = (
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    )


kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = (
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
)
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.CreateEventW.argtypes = (
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.BOOL,
    wintypes.LPCWSTR,
)
kernel32.ReadFile.argtypes = (
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(OVERLAPPED),
)
kernel32.WriteFile.argtypes = kernel32.ReadFile.argtypes
kernel32.GetOverlappedResult.argtypes = (
    wintypes.HANDLE,
    ctypes.POINTER(OVERLAPPED),
    ctypes.POINTER(wintypes.DWORD),
    wintypes.BOOL,
)
kernel32.CancelIoEx.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
kernel32.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
wtsapi32.WTSQueryUserToken.argtypes = (wintypes.ULONG, ctypes.POINTER(wintypes.HANDLE))
advapi32.DuplicateTokenEx.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(wintypes.HANDLE),
)
advapi32.CreateProcessAsUserW.argtypes = (
    wintypes.HANDLE,
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.LPCWSTR,
    ctypes.POINTER(STARTUPINFOW),
    ctypes.POINTER(PROCESS_INFORMATION),
)
userenv.CreateEnvironmentBlock.argtypes = (
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.BOOL,
)
userenv.DestroyEnvironmentBlock.argtypes = (ctypes.c_void_p,)


def _fail(what: str) -> OSError:
    return ctypes.WinError(ctypes.get_last_error(), what)


class Port(anyio.abc.ByteStream):
    """A virtio-serial port. Overlapped, so a read waiting in one thread lets a write through."""

    def __init__(self, name: str) -> None:
        self.handle = kernel32.CreateFileW(
            PORT_PREFIX + name,
            GENERIC_READ | GENERIC_WRITE,
            0,
            None,
            OPEN_EXISTING,
            FILE_FLAG_OVERLAPPED,
            None,
        )
        if self.handle == INVALID_HANDLE:
            raise _fail(f"open {name}")

    def _io(self, call: object, buffer: ctypes.Array[ctypes.c_char], size: int) -> int:
        event = kernel32.CreateEventW(None, True, False, None)
        if not event:
            raise _fail("CreateEvent")
        try:
            overlapped = OVERLAPPED(hEvent=event)
            done = wintypes.DWORD()
            if not call(self.handle, buffer, size, None, ctypes.byref(overlapped)):  # type: ignore[operator]
                error = ctypes.get_last_error()
                if error != ERROR_IO_PENDING:
                    raise ctypes.WinError(error)
            if not kernel32.GetOverlappedResult(
                self.handle, ctypes.byref(overlapped), ctypes.byref(done), True
            ):
                raise _fail("GetOverlappedResult")
            return done.value
        finally:
            kernel32.CloseHandle(event)

    def _read(self, size: int) -> bytes:
        buffer = ctypes.create_string_buffer(size)
        try:
            got = self._io(kernel32.ReadFile, buffer, size)
        except OSError as e:
            if e.winerror == ERROR_OPERATION_ABORTED:
                return b""
            raise
        return buffer.raw[:got]

    def _write(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            buffer = ctypes.create_string_buffer(bytes(view), len(view))
            view = view[self._io(kernel32.WriteFile, buffer, len(view)) :]

    async def receive(self, max_bytes: int = READ_MAX) -> bytes:
        # The read cannot be interrupted from Python; aclose cancels it with CancelIoEx.
        data = await anyio.to_thread.run_sync(
            self._read, min(max_bytes, READ_MAX), abandon_on_cancel=True
        )
        if not data:
            raise anyio.EndOfStream
        return data

    async def send(self, item: bytes) -> None:
        await anyio.to_thread.run_sync(self._write, item)

    async def send_eof(self) -> None:
        await anyio.lowlevel.checkpoint()

    async def aclose(self) -> None:
        if self.handle is not None:
            kernel32.CancelIoEx(self.handle, None)
            kernel32.CloseHandle(self.handle)
            self.handle = None
        await anyio.lowlevel.checkpoint()


_runs = itertools.count()


def _user_token() -> wintypes.HANDLE:
    session = kernel32.WTSGetActiveConsoleSessionId()
    if session == NO_SESSION:
        msg = "nobody is logged in at the console"
        raise OSError(msg)
    token = wintypes.HANDLE()
    if not wtsapi32.WTSQueryUserToken(session, ctypes.byref(token)):
        raise _fail("WTSQueryUserToken (the agent must run as SYSTEM)")
    primary = wintypes.HANDLE()
    ok = advapi32.DuplicateTokenEx(
        token,
        MAXIMUM_ALLOWED,
        None,
        SECURITY_IMPERSONATION,
        TOKEN_PRIMARY,
        ctypes.byref(primary),
    )
    kernel32.CloseHandle(token)
    if not ok:
        raise _fail("DuplicateTokenEx")
    return primary


def run_as_user(argv: Sequence[str], cwd: str | None, limit: float | None) -> Finished:
    """Run `argv` on the user's desktop and wait; blocking, so call it in a thread."""
    RUNS.mkdir(parents=True, exist_ok=True)
    stem = RUNS / f"{os.getpid()}-{next(_runs)}"
    token = _user_token()
    env = ctypes.c_void_p()
    try:
        if not userenv.CreateEnvironmentBlock(ctypes.byref(env), token, False):
            raise _fail("CreateEnvironmentBlock")
        with (
            Path(f"{stem}.out").open("wb") as out,
            Path(f"{stem}.err").open("wb") as err,
            Path(os.devnull).open("rb") as null,
        ):
            handles = [msvcrt.get_osfhandle(f.fileno()) for f in (null, out, err)]
            for h in handles:
                os.set_handle_inheritable(h, True)
            si = STARTUPINFOW(
                cb=ctypes.sizeof(STARTUPINFOW), lpDesktop="winsta0\\default"
            )
            si.dwFlags = STARTF_USESTDHANDLES
            si.hStdInput, si.hStdOutput, si.hStdError = handles
            pi = PROCESS_INFORMATION()
            start = time.monotonic()
            if not advapi32.CreateProcessAsUserW(
                token,
                None,
                ctypes.create_unicode_buffer(subprocess.list2cmdline(argv)),
                None,
                None,
                True,
                CREATE_UNICODE_ENVIRONMENT,
                env,
                cwd,
                ctypes.byref(si),
                ctypes.byref(pi),
            ):
                raise _fail(f"CreateProcessAsUser {argv[0]}")
            try:
                wait = INFINITE if limit is None else int(limit * 1000)
                if kernel32.WaitForSingleObject(pi.hProcess, wait) == WAIT_TIMEOUT:
                    kernel32.TerminateProcess(pi.hProcess, 1)
                    msg = f"{argv[0]} ran longer than {limit} s"
                    raise TimeoutError(msg)
                code = wintypes.DWORD()
                kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
                seconds = time.monotonic() - start
            finally:
                kernel32.CloseHandle(pi.hThread)
                kernel32.CloseHandle(pi.hProcess)
        stdout = Path(f"{stem}.out").read_bytes()
        stderr = Path(f"{stem}.err").read_bytes()
        # A child the program left running can still hold them open.
        for leftover in (f"{stem}.out", f"{stem}.err"):
            with contextlib.suppress(OSError):
                Path(leftover).unlink()
    finally:
        if env:
            userenv.DestroyEnvironmentBlock(env)
        kernel32.CloseHandle(token)
    return Finished(code.value, stdout, stderr, seconds)


async def user_launcher(
    argv: Sequence[str], cwd: str | None, limit: float | None
) -> Finished:
    return await anyio.to_thread.run_sync(run_as_user, argv, cwd, limit)
