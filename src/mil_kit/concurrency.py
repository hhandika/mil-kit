"""Process-isolated helpers for running potentially unsafe file decoders."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import multiprocessing
from multiprocessing.connection import Connection, wait
from pathlib import Path
import time
import traceback
from typing import Any, Callable, Iterable, Iterator


@dataclass(frozen=True)
class ProcessJob:
    """A serializable unit of work executed in its own child process."""

    path: Path
    args: tuple[Any, ...]
    cleanup_paths: tuple[Path, ...] = ()


@dataclass(frozen=True)
class ProcessOutcome:
    """The terminal state of an isolated job."""

    job: ProcessJob
    result: Any = None
    error: str | None = None
    timed_out: bool = False
    crashed: bool = False


@dataclass
class _ActiveJob:
    job: ProcessJob
    process: multiprocessing.Process
    receiver: Connection
    started_at: float


def _run_worker(
    sender: Connection,
    worker: Callable[..., Any],
    args: tuple[Any, ...],
) -> None:
    """Run one job and send either its result or exception to the parent."""
    try:
        sender.send((True, worker(*args)))
    except BaseException:
        sender.send((False, traceback.format_exc()))
    finally:
        sender.close()


def _remove_cleanup_paths(job: ProcessJob) -> None:
    for path in job.cleanup_paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # Cleanup failure must not keep the rest of the batch from running.
            pass


def _stop_process(process: multiprocessing.Process) -> None:
    """Stop a worker without ever waiting indefinitely for it to exit."""
    if process.is_alive():
        process.terminate()
        process.join(timeout=1.0)
    if process.is_alive():
        process.kill()
        process.join(timeout=1.0)


def _close_active(active: _ActiveJob, *, stop: bool = False) -> None:
    if stop:
        _stop_process(active.process)
    else:
        active.process.join(timeout=1.0)
        if active.process.is_alive():
            _stop_process(active.process)

    active.receiver.close()
    if not active.process.is_alive():
        active.process.close()


def run_process_jobs(
    jobs: Iterable[ProcessJob],
    worker: Callable[..., Any],
    *,
    max_workers: int,
    timeout: float,
) -> Iterator[ProcessOutcome]:
    """Run jobs in bounded, disposable child processes.

    Each file receives a fresh process. This is intentionally different from a
    process pool: a decoder stuck in native code can be terminated without
    poisoning a reusable worker or blocking executor shutdown.
    """
    if max_workers < 1:
        raise ValueError("max_workers must be at least 1.")
    if timeout <= 0:
        raise ValueError("timeout must be greater than 0 seconds.")

    pending = deque(jobs)
    active: list[_ActiveJob] = []
    context = multiprocessing.get_context()

    try:
        while pending or active:
            while pending and len(active) < max_workers:
                job = pending.popleft()
                receiver, sender = context.Pipe(duplex=False)
                process = context.Process(
                    target=_run_worker,
                    args=(sender, worker, job.args),
                    daemon=True,
                )
                process.start()
                sender.close()
                active.append(
                    _ActiveJob(
                        job=job,
                        process=process,
                        receiver=receiver,
                        started_at=time.monotonic(),
                    )
                )

            now = time.monotonic()
            next_deadline = min(
                item.started_at + timeout for item in active
            )
            wait_timeout = max(0.0, min(0.1, next_deadline - now))
            ready = set(
                wait([item.receiver for item in active], timeout=wait_timeout)
            )

            for item in list(active):
                # A worker can send its result and exit after wait() returns.
                # Check the pipe once more after seeing it exit, so a finished
                # job is never reported as a crash.
                has_message = item.receiver in ready or (
                    not item.process.is_alive() and item.receiver.poll()
                )
                if has_message:
                    try:
                        successful, payload = item.receiver.recv()
                    except EOFError:
                        successful = False
                        payload = None

                    active.remove(item)
                    exit_code = item.process.exitcode
                    _close_active(item)
                    if successful:
                        yield ProcessOutcome(job=item.job, result=payload)
                    else:
                        _remove_cleanup_paths(item.job)
                        if payload:
                            yield ProcessOutcome(job=item.job, error=payload)
                        else:
                            yield ProcessOutcome(
                                job=item.job,
                                error=f"Worker exited with code {exit_code}",
                                crashed=True,
                            )
                    continue

                if not item.process.is_alive():
                    active.remove(item)
                    exit_code = item.process.exitcode
                    _close_active(item)
                    _remove_cleanup_paths(item.job)
                    yield ProcessOutcome(
                        job=item.job,
                        error=f"Worker exited with code {exit_code}",
                        crashed=True,
                    )
                    continue

                if time.monotonic() - item.started_at >= timeout:
                    active.remove(item)
                    _close_active(item, stop=True)
                    _remove_cleanup_paths(item.job)
                    yield ProcessOutcome(
                        job=item.job,
                        error=f"Timed out after {timeout:g} seconds",
                        timed_out=True,
                    )
    finally:
        for item in active:
            _close_active(item, stop=True)
            _remove_cleanup_paths(item.job)
