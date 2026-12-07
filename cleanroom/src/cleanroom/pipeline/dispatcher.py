"""Run analyses in worker processes, with a per-file timeout the parent enforces.

Why not concurrent.futures.ProcessPoolExecutor? It does not deliver the two
properties the scanner needs. When one worker dies (say, a C parser
segfaults on a hostile PDF), the whole executor is marked broken and every
queued file fails with it. And a task that hangs cannot be stopped without
tearing down the pool. So this module keeps its own small pool:

  - each worker gets one file at a time, so a crash or a timeout is
    attributed to exactly that file;
  - the parent kills a worker that overruns the timeout and starts a fresh one;
  - a dead worker is replaced, and the run continues;
  - results come back in submission order, from a bounded window, so memory
    stays flat however large the corpus.

jobs=1 runs everything in this process, with no pool at all, for debugging and
for environments that forbid multiprocessing. There the timeout uses SIGALRM
where the platform has it.
"""

from __future__ import annotations

import contextlib
import multiprocessing
import os
import signal
import threading
import time
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from multiprocessing.connection import Connection, wait
from typing import Any

from cleanroom.models import FileAnalysis


@dataclass
class Job:
    name: str  # the file name: Unseen sniffs plain text by extension
    data: bytes
    tag: Any = None  # the caller's own bookkeeping, handed back untouched


@dataclass
class Outcome:
    analysis: FileAnalysis | None
    status: str  # "ok" | "timeout" | "crash" | "error"
    error: str | None = None
    duration_ms: int = 0


# An item is either work (a Job) or an already-known answer that only needs its place
# in the output order (a cache hit, a skipped file).
Item = Any


class _Alarm(BaseException):
    """Raised by SIGALRM in-process. BaseException, so parsers' `except Exception` miss it."""


def _limit_memory(memory_limit_mb: int | None) -> None:
    if not memory_limit_mb:
        return
    try:
        import resource

        limit = memory_limit_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, ValueError, OSError):
        pass


def _make_engine(user_rules: list[dict[str, Any]]) -> Any:
    from cleanroom.analysis.injection.engine import Engine, load_ruleset

    return Engine(load_ruleset(user_rules))


def _analyse(engine: Any, job: Job) -> FileAnalysis:
    from cleanroom.analysis.adapter import analyse

    return analyse(job.data, job.name, engine)


def _worker_main(conn: Connection, user_rules: list[dict[str, Any]], memory_mb: int | None) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the parent handles Ctrl-C
    _limit_memory(memory_mb)
    engine = _make_engine(user_rules)
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            return
        if msg is None:
            return
        name, data = msg
        try:
            result = _analyse(engine, Job(name, data))
            conn.send(("ok", result.to_dict()))
        except MemoryError:
            conn.send(("error", "ran out of memory while parsing"))
        except Exception as exc:
            conn.send(("error", f"{type(exc).__name__}: {exc}"))


def _context() -> Any:
    methods = multiprocessing.get_all_start_methods()
    method = "forkserver" if "forkserver" in methods else "spawn"
    ctx = multiprocessing.get_context(method)
    if method == "forkserver":
        ctx.set_forkserver_preload(["cleanroom.analysis.adapter"])
    return ctx


class _Worker:
    def __init__(self, ctx: Any, user_rules: list[dict[str, Any]], memory_mb: int | None) -> None:
        parent, child = ctx.Pipe(duplex=True)
        self.conn: Connection = parent
        self.proc = ctx.Process(
            target=_worker_main, args=(child, user_rules, memory_mb), daemon=True
        )
        self.proc.start()
        child.close()
        self.seq: int | None = None
        self.started = 0.0

    def submit(self, seq: int, job: Job) -> None:
        self.seq = seq
        self.started = time.monotonic()
        self.conn.send((job.name, job.data))

    def kill(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            self.proc.kill()
        self.proc.join(timeout=5)
        self.conn.close()

    def stop(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            self.conn.send(None)
        self.proc.join(timeout=2)
        if self.proc.is_alive():
            self.kill()
        else:
            self.conn.close()


class Dispatcher:
    def __init__(
        self,
        *,
        jobs: int,
        timeout: float,
        user_rules: list[dict[str, Any]] | None = None,
        memory_limit_mb: int | None = None,
    ) -> None:
        self.jobs = max(1, jobs)
        self.timeout = timeout
        self.user_rules = user_rules or []
        self.memory_limit_mb = memory_limit_mb

    def run(self, items: Iterable[Item]) -> Iterator[tuple[Item, Outcome | None]]:
        """Yield (item, outcome) in input order. outcome is None for items that are not Jobs."""
        if self.jobs == 1:
            yield from self._run_inline(items)
        else:
            yield from self._run_pool(items)

    # -- in-process ---------------------------------------------------------

    def _run_inline(self, items: Iterable[Item]) -> Iterator[tuple[Item, Outcome | None]]:
        engine = _make_engine(self.user_rules)
        can_alarm = (
            hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()
        )
        for item in items:
            if not isinstance(item, Job):
                yield item, None
                continue
            started = time.monotonic()
            previous = None
            if can_alarm:

                def on_alarm(signum: int, frame: object) -> None:
                    raise _Alarm()

                previous = signal.signal(signal.SIGALRM, on_alarm)
                signal.setitimer(signal.ITIMER_REAL, self.timeout)
            try:
                outcome = Outcome(_analyse(engine, item), "ok")
            except _Alarm:
                outcome = Outcome(None, "timeout", f"gave up after {self.timeout:g}s")
            except MemoryError:
                outcome = Outcome(None, "error", "ran out of memory while parsing")
            except Exception as exc:
                outcome = Outcome(None, "error", f"{type(exc).__name__}: {exc}")
            finally:
                if can_alarm:
                    signal.setitimer(signal.ITIMER_REAL, 0)
                    signal.signal(signal.SIGALRM, previous or signal.SIG_DFL)
            outcome.duration_ms = round((time.monotonic() - started) * 1000)
            yield item, outcome

    # -- the pool -----------------------------------------------------------

    def _run_pool(self, items: Iterable[Item]) -> Iterator[tuple[Item, Outcome | None]]:
        ctx = _context()
        workers = [self._spawn(ctx) for _ in range(self.jobs)]
        window = self.jobs * 4
        source = iter(items)
        exhausted = False
        queue: deque[tuple[int, Job]] = deque()
        held: dict[int, Item] = {}
        done: dict[int, Outcome | None] = {}
        next_in = 0
        next_out = 0
        try:
            while True:
                # Take input while the window has room.
                while not exhausted and next_in - next_out < window:
                    try:
                        item = next(source)
                    except StopIteration:
                        exhausted = True
                        break
                    held[next_in] = item
                    if isinstance(item, Job):
                        queue.append((next_in, item))
                    else:
                        done[next_in] = None
                    next_in += 1

                # Give idle workers work.
                for i, w in enumerate(workers):
                    if w.seq is None and queue:
                        seq, job = queue.popleft()
                        try:
                            w.submit(seq, job)
                        except (OSError, ValueError):
                            w.kill()
                            workers[i] = self._spawn(ctx)
                            done[seq] = Outcome(None, "crash", "the worker process died")

                # Hand back everything that is ready, in order.
                while next_out in done:
                    outcome = done.pop(next_out)
                    yield held.pop(next_out), outcome
                    next_out += 1

                busy = [w for w in workers if w.seq is not None]
                if exhausted and not busy and not queue and next_out == next_in:
                    return
                if not busy:
                    continue

                now = time.monotonic()
                wait_for = max(0.0, min(w.started + self.timeout - now for w in busy))
                ready = wait(
                    [w.conn for w in busy] + [w.proc.sentinel for w in busy],
                    timeout=wait_for + 0.01,
                )
                for i, w in enumerate(workers):
                    if w.seq is None:
                        continue
                    seq = w.seq
                    elapsed = round((time.monotonic() - w.started) * 1000)
                    if w.conn in ready:
                        try:
                            kind, payload = w.conn.recv()
                        except (EOFError, OSError):
                            kind, payload = "crash", None
                        if kind == "ok":
                            done[seq] = Outcome(
                                FileAnalysis.from_dict(payload), "ok", None, elapsed
                            )
                            w.seq = None
                            continue
                        if kind == "error":
                            done[seq] = Outcome(None, "error", str(payload), elapsed)
                            w.seq = None
                            continue
                    if w.conn in ready or w.proc.sentinel in ready:
                        w.proc.join(timeout=1)
                        code = w.proc.exitcode
                        why = f"signal {-code}" if code is not None and code < 0 else f"exit {code}"
                        done[seq] = Outcome(None, "crash", f"the parser crashed ({why})", elapsed)
                        w.kill()
                        workers[i] = self._spawn(ctx)
                    elif time.monotonic() - w.started >= self.timeout:
                        done[seq] = Outcome(
                            None, "timeout", f"gave up after {self.timeout:g}s", elapsed
                        )
                        w.kill()
                        workers[i] = self._spawn(ctx)
        finally:
            for w in workers:
                if w.seq is None:
                    w.stop()
                else:
                    w.kill()

    def _spawn(self, ctx: Any) -> _Worker:
        return _Worker(ctx, self.user_rules, self.memory_limit_mb)


def default_jobs() -> int:
    return max(1, os.cpu_count() or 1)
