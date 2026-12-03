import os
from pathlib import Path
import shutil
import time

from PIL import Image

from mil_kit.concurrency import ProcessJob, run_process_jobs
from mil_kit.main import get_arg
from mil_kit.psd.batch import BatchJob
from mil_kit.watermark.batch import WatermarkJob


def _test_worker(mode: str, value: str):
    if mode == "hang":
        time.sleep(30)
    if mode == "crash":
        os._exit(17)
    return value


def test_timed_out_worker_is_stopped_and_next_job_runs(tmp_path):
    leftover = tmp_path / "partial.tmp"
    leftover.write_text("partial")
    jobs = [
        ProcessJob(
            path=Path("stuck.png"),
            args=("hang", "never"),
            cleanup_paths=(leftover,),
        ),
        ProcessJob(path=Path("good.png"), args=("ok", "finished")),
    ]

    started_at = time.monotonic()
    outcomes = list(
        run_process_jobs(
            jobs,
            _test_worker,
            max_workers=1,
            timeout=0.2,
        )
    )

    assert time.monotonic() - started_at < 3
    assert outcomes[0].timed_out
    assert outcomes[1].result == "finished"
    assert not leftover.exists()


def test_crashed_worker_does_not_block_remaining_jobs():
    jobs = [
        ProcessJob(path=Path("broken.png"), args=("crash", "never")),
        ProcessJob(path=Path("good.png"), args=("ok", "finished")),
    ]

    outcomes = list(
        run_process_jobs(
            jobs,
            _test_worker,
            max_workers=1,
            timeout=2,
        )
    )

    assert outcomes[0].crashed
    assert "17" in outcomes[0].error
    assert outcomes[1].result == "finished"


def test_watermark_continues_after_corrupt_image(tmp_path):
    input_dir = tmp_path / "input"
    output_dir = tmp_path / "output"
    input_dir.mkdir()
    Image.new("RGB", (32, 32), "white").save(input_dir / "good.png")
    (input_dir / "broken.png").write_bytes(b"not an image")

    stats = WatermarkJob(
        input_dir=str(input_dir),
        output_dir=str(output_dir),
        watermark_text="Test",
        max_workers=2,
        file_timeout=2,
        verbose=False,
    ).run()

    assert stats["success"] == 1
    assert stats["failed"] == 1
    assert (output_dir / "good.png").exists()
    assert (output_dir / "failed_files" / "broken.png").exists()
    assert not list(output_dir.glob(".*.tmp"))


def test_export_continues_after_corrupt_psd(tmp_path):
    input_dir = tmp_path / "input"
    output_dir = tmp_path / "output"
    input_dir.mkdir()
    shutil.copy(
        "tests/data/simple-1textlayer-with-artboard.psd",
        input_dir / "good.psd",
    )
    (input_dir / "broken.psd").write_bytes(b"not a psd")

    stats = BatchJob(
        input_dir=str(input_dir),
        output_dir=str(output_dir),
        max_workers=2,
        file_timeout=2,
        verbose=False,
    ).run()

    assert stats["success"] == 1
    assert stats["failed"] == 1
    assert (output_dir / "good.png").exists()
    assert (output_dir / "failed_files" / "broken.psd").exists()
    assert not list(output_dir.glob(".*.tmp"))


def test_file_timeout_cli_default_and_override():
    parser = get_arg()

    defaults = parser.parse_args(["export", "-d", "images"])
    custom = parser.parse_args(
        ["watermark", "-d", "images", "-t", "Test", "--file-timeout", "12.5"]
    )

    assert defaults.file_timeout == 300.0
    assert custom.file_timeout == 12.5


def test_result_sent_just_before_exit_is_not_reported_as_crash(monkeypatch):
    """Regression: a worker that sends its result and exits between wait()
    and the liveness check was reported as 'Worker exited with code 0'."""
    import mil_kit.concurrency as concurrency

    def wait_never_ready(connections, timeout=None):
        # Simulate the result arriving just after wait() returns.
        time.sleep(0.05)
        return []

    monkeypatch.setattr(concurrency, "wait", wait_never_ready)
    jobs = [
        ProcessJob(path=Path(f"{i}.png"), args=("ok", f"done-{i}"))
        for i in range(3)
    ]

    outcomes = list(
        run_process_jobs(jobs, _test_worker, max_workers=2, timeout=10)
    )

    assert sorted(o.result for o in outcomes) == ["done-0", "done-1", "done-2"]
    assert not any(o.crashed for o in outcomes)
