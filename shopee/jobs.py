"""A tiny background-job runner, so the browser and the network work never block the UI."""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any


class Pause:
    """One account paused mid-download, waiting for a human to clear a captcha."""

    def __init__(self, account: str):
        self.id = uuid.uuid4().hex[:8]
        self.account = account
        self.event = threading.Event()
        self.since = time.time()


class PauseManager:
    """Tracks accounts currently paused for captcha, and lets the UI resume them by id."""

    def __init__(self):
        self._items: dict[str, Pause] = {}
        self._lock = threading.Lock()

    def add(self, account: str) -> Pause:
        p = Pause(account)
        with self._lock:
            self._items[p.id] = p
        return p

    def wait(self, pause: Pause, should_stop=lambda: False, timeout: float = 900) -> bool:
        """Block until the user resumes this pause. Returns True if resumed, False on stop/timeout."""
        end = time.time() + timeout
        try:
            while time.time() < end:
                if should_stop():
                    return False
                if pause.event.wait(0.4):
                    return True
            return False
        finally:
            with self._lock:
                self._items.pop(pause.id, None)

    def resolve(self, pause_id: str) -> bool:
        with self._lock:
            p = self._items.get(pause_id)
        if p:
            p.event.set()
            return True
        return False

    def active(self) -> list[dict]:
        with self._lock:
            return [{"id": p.id, "account": p.account} for p in self._items.values()]


@dataclass
class Job:
    id: str
    kind: str
    status: str = "running"  # running | done | error
    message: str = ""
    result: Any = None
    cancelled: bool = False
    log: list[str] = field(default_factory=list)
    pauses: PauseManager = field(default_factory=PauseManager)

    def say(self, line: str) -> None:
        self.log.append(line)
        self.message = line

    def cancel(self) -> None:
        self.cancelled = True
        self.say("Da yeu cau dung — se dung sau khi xong tai khoan hien tai...")

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "message": self.message,
            "result": self.result,
            "log": self.log,
            "pauses": self.pauses.active(),
        }


_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def start(kind: str, fn: Callable[[Job], Any]) -> Job:
    job = Job(id=uuid.uuid4().hex[:12], kind=kind)
    with _lock:
        _jobs[job.id] = job

    def run() -> None:
        try:
            job.result = fn(job)
            job.status = "done"
        except Exception as exc:
            job.status = "error"
            job.message = str(exc) or exc.__class__.__name__
            job.log.append(f"LOI: {job.message}")
            traceback.print_exc()

    threading.Thread(target=run, daemon=True).start()
    return job


def get(job_id: str) -> Job | None:
    return _jobs.get(job_id)
