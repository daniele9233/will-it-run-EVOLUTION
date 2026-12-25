"""Commands that stay on while the work goes on: a server to try, a long build. They end with Prism, or when somebody stops them."""

from __future__ import annotations

import atexit
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

from .computer_use import _kill_process_tree

MOST = 6  # running at the same time in one chat
MAX_READ = 200_000
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class _Task:
    def __init__(self, session_id: str, number: int, command: str, argv: list[str], folder: Path, env: dict[str, str]) -> None:
        self.session_id, self.id, self.command, self.started = session_id, f"bg{number}", command, time.time()
        self.output: BinaryIO = tempfile.TemporaryFile()  # noqa: SIM115 - it lives as long as the task
        self.told = 0  # how much of the output the model has seen
        self.stopped = False
        self.proc = subprocess.Popen(
            argv, cwd=str(folder), stdin=subprocess.DEVNULL, stdout=self.output, stderr=subprocess.STDOUT,
            creationflags=_NO_WINDOW, start_new_session=os.name != "nt", env=env,
        )

    @property
    def size(self) -> int:
        return os.fstat(self.output.fileno()).st_size

    def news(self) -> bytes:
        """The output not seen yet, or its end when it is too long."""
        size = self.size
        start = max(self.told, size - MAX_READ)
        self.told = size
        if os.name == "nt":  # the running program writes at its own position: the shared one must not move
            import msvcrt

            handle = msvcrt.get_osfhandle(self.output.fileno())
            return _read_at(handle, start, size - start)
        return os.pread(self.output.fileno(), size - start, start)

    def state(self) -> str:
        code = self.proc.poll()
        if self.stopped:
            return "fermato"
        return "in esecuzione" if code is None else f"terminato con codice {code}"


def _read_at(handle: int, start: int, size: int) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Overlapped(ctypes.Structure):
        _fields_ = [("internal", ctypes.c_void_p), ("high", ctypes.c_void_p), ("offset", wintypes.DWORD), ("offset_high", wintypes.DWORD), ("event", wintypes.HANDLE)]

    if size <= 0:
        return b""
    data, done = ctypes.create_string_buffer(size), wintypes.DWORD()
    where = Overlapped(offset=start & 0xFFFFFFFF, offset_high=start >> 32)
    ok = ctypes.windll.kernel32.ReadFile(wintypes.HANDLE(handle), data, size, ctypes.byref(done), ctypes.byref(where))
    return data.raw[: done.value] if ok else b""


_tasks: dict[str, list[_Task]] = {}
_lock = threading.Lock()


def _find(session_id: str, task_id: str) -> _Task | None:
    with _lock:
        return next((task for task in _tasks.get(session_id, []) if task.id == task_id), None)


def start(session_id: str, command: str, argv: list[str], folder: Path, env: dict[str, str], cancelled: Callable[[], bool]) -> tuple[_Task, bytes]:
    """Start a command and look at it until it has something to say: many fail in the first second."""
    with _lock:
        mine = _tasks.setdefault(session_id, [])
        if sum(task.proc.poll() is None for task in mine) >= MOST:
            raise ValueError(f"Ci sono già {MOST} comandi in background: fermane uno con background_task.")
        task = _Task(session_id, len(mine) + 1, command, argv, folder, env)
        mine.append(task)
    wait(task, 6.0, cancelled, quiet_s=1.5)
    return task, task.news()


def wait(task: _Task, seconds: float, cancelled: Callable[[], bool], quiet_s: float | None = None) -> None:
    """Until the command ends, or time is up, or (with `quiet_s`) it has written something and then keeps silent."""
    limit, seen, since = time.monotonic() + seconds, task.told, time.monotonic()
    while time.monotonic() < limit and task.proc.poll() is None and not cancelled():
        time.sleep(0.1)
        if task.size != seen:
            seen, since = task.size, time.monotonic()
        elif quiet_s is not None and seen > task.told and time.monotonic() - since >= quiet_s:
            return


def stop(session_id: str, task_id: str) -> bool:
    task = _find(session_id, task_id)
    if task is None or task.proc.poll() is not None:
        return False
    task.stopped = True
    _kill_process_tree(task.proc)
    return True


def running(session_id: str) -> list[dict[str, Any]]:
    with _lock:
        return [{"id": task.id, "command": task.command, "started": task.started} for task in _tasks.get(session_id, []) if task.proc.poll() is None]


def names(session_id: str) -> str:
    with _lock:
        return ", ".join(f"{task.id} ({task.state()}): {task.command[:80]}" for task in _tasks.get(session_id, []))


def stop_all() -> None:
    with _lock:
        everything = [task for tasks in _tasks.values() for task in tasks]
        _tasks.clear()
    for task in everything:
        if task.proc.poll() is None:
            _kill_process_tree(task.proc)
        task.output.close()


atexit.register(stop_all)
