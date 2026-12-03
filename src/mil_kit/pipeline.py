"""
One-command pipeline for MIL downloads.

Runs the same steps as ``export`` and ``watermark`` in sequence:

    0. Verify every zip download is intact (stop if any is not).
    1. Extract the PSD files from the zips.
    2. Hide non-image layers and export each PSD as PNG.
    3. Watermark the PNGs using the metadata file and/or fallback text.

Intermediate files live in a ``.mil-kit-work`` directory that is removed
when the run finishes, unless ``keep_intermediate`` is set.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import shutil
from typing import Iterable, Optional

from mil_kit.archive import collect_zips, extract_psds, verify_zips
from mil_kit.psd.batch import BatchJob
from mil_kit.watermark.batch import WatermarkJob

WORK_DIR_NAME = ".mil-kit-work"
# Lossless format for the export step; the final format is configurable.
INTERMEDIATE_FORMAT = "png"


class PipelineJob:
    """Extract PSDs from zip downloads, export to PNG, and watermark them."""

    def __init__(
        self,
        inputs: Iterable[str | Path],
        output_dir: str | Path,
        meta_file: Optional[str] = None,
        watermark_text: Optional[str] = None,
        opacity: float = 0.8,
        max_resolution: Optional[int] = None,
        max_workers: Optional[int] = None,
        file_timeout: float = 300.0,
        limit: Optional[int] = None,
        log_file: Optional[str] = None,
        overwrite: bool = True,
        verbose: bool = True,
        keep_intermediate: bool = False,
        work_dir: Optional[str | Path] = None,
        output_format: str = "png",
    ) -> None:
        if not meta_file and not watermark_text:
            raise ValueError("Either meta_file or watermark_text must be provided.")
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("opacity must be between 0.0 and 1.0.")
        if limit is not None and limit < 1:
            raise ValueError("limit must be at least 1.")

        self.output_format = output_format.lower()
        if self.output_format not in WatermarkJob.SUPPORTED_FORMATS:
            raise ValueError(
                f"Unsupported format: {self.output_format}. "
                f"Supported formats: {', '.join(WatermarkJob.SUPPORTED_FORMATS)}"
            )

        self.zip_paths = collect_zips(inputs)
        self.output_dir = Path(output_dir).expanduser()
        self.meta_file = meta_file
        self.watermark_text = watermark_text
        self.opacity = opacity
        self.max_resolution = max_resolution
        self.max_workers = max_workers
        self.file_timeout = file_timeout
        self.limit = limit
        self.log_file = log_file
        self.overwrite = overwrite
        self.verbose = verbose
        self.keep_intermediate = keep_intermediate

        work_root = Path(work_dir).expanduser() if work_dir else self.output_dir
        self.work_dir = work_root / WORK_DIR_NAME
        self.psd_dir = self.work_dir / "psd"
        self.png_dir = self.work_dir / "png"

    def run(self) -> dict:
        """Run all pipeline steps and return per-step statistics."""
        start = datetime.now()
        results: dict = {"extracted": 0, "export": None, "watermark": None}

        self._step("Step 1/4: Verifying zip downloads")
        verify_zips(self.zip_paths, verbose=self.verbose)

        self.output_dir.mkdir(parents=True, exist_ok=True)
        # Start from a clean work dir so stale files from an earlier run
        # are never watermarked.
        if self.work_dir.exists():
            shutil.rmtree(self.work_dir)

        try:
            self._step("Step 2/4: Extracting PSD files")
            skip_stems = None if self.overwrite else self._existing_output_stems()
            extracted = extract_psds(
                self.zip_paths,
                self.psd_dir,
                limit=self.limit,
                skip_stems=skip_stems,
                verbose=self.verbose,
            )
            results["extracted"] = len(extracted)
            print(f"Extracted {len(extracted)} PSD file(s) to {self.psd_dir}")
            if not extracted:
                print("Nothing to process.")
                return results

            self._step("Step 3/4: Exporting PSDs to PNG")
            results["export"] = BatchJob(
                input_dir=str(self.psd_dir),
                output_dir=str(self.png_dir),
                output_format=INTERMEDIATE_FORMAT,
                max_workers=self.max_workers,
                file_timeout=self.file_timeout,
                max_resolution=self.max_resolution,
                log_file=self.log_file,
                overwrite=True,
                verbose=self.verbose,
            ).run()
            self._keep_failed_exports()

            self._step("Step 4/4: Watermarking PNGs")
            results["watermark"] = WatermarkJob(
                input_dir=str(self.png_dir),
                meta_file=self.meta_file,
                watermark_text=self.watermark_text,
                output_dir=str(self.output_dir),
                output_format=self.output_format,
                opacity=self.opacity,
                max_workers=self.max_workers,
                file_timeout=self.file_timeout,
                log_file=self.log_file,
                overwrite=self.overwrite,
                verbose=self.verbose,
            ).run()
        finally:
            if self.keep_intermediate:
                print(f"Intermediate files kept in {self.work_dir}")
            else:
                shutil.rmtree(self.work_dir, ignore_errors=True)

        self._print_summary(results, datetime.now() - start)
        return results

    def _step(self, title: str) -> None:
        print("\n" + "-" * 60)
        print(title)
        print("-" * 60)

    def _existing_output_stems(self) -> set[str]:
        return {
            p.stem for p in self.output_dir.glob(f"*.{self.output_format}") if p.is_file()
        }

    def _keep_failed_exports(self) -> None:
        """Move PSDs that failed export out of the work dir before cleanup."""
        failed_src = self.png_dir / "failed_files"
        if not failed_src.is_dir():
            return
        failed_dest = self.output_dir / "failed_files"
        failed_dest.mkdir(parents=True, exist_ok=True)
        for path in failed_src.iterdir():
            if path.is_file():
                shutil.copy2(path, failed_dest / path.name)
        print(f"PSDs that failed export copied to {failed_dest}")

    def _print_summary(self, results: dict, duration) -> None:
        export = results["export"] or {}
        watermark = results["watermark"] or {}
        print("\n" + "=" * 60)
        print("PIPELINE COMPLETE")
        print("=" * 60)
        print(f"Zip files:            {len(self.zip_paths)}")
        print(f"PSDs extracted:       {results['extracted']}")
        print(f"Exported to PNG:      {export.get('success', 0)}")
        print(f"Export failed:        {export.get('failed', 0)}")
        print(f"Watermarked:          {watermark.get('success', 0)}")
        print(f"Watermark failed:     {watermark.get('failed', 0)}")
        print(f"No metadata match:    {watermark.get('no_metadata', 0)}")
        print(f"Total time:           {duration}")
        print(f"Output directory:     {self.output_dir}")
        print("=" * 60)
