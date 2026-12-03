"""
Zip archive helpers for MIL downloads.

OneDrive delivers MIL images as zip files of PSDs named by MIL number.
These helpers check that every download is intact before anything is
extracted, then extract only the PSD files into a flat directory.
"""

from __future__ import annotations

import logging
from pathlib import Path, PurePosixPath
import shutil
from typing import Iterable, Optional, Sequence
import zipfile

logger = logging.getLogger(__name__)

PSD_SUFFIX = ".psd"


def collect_zips(inputs: Iterable[str | Path]) -> list[Path]:
    """Resolve zip files and directories of zip files into a sorted zip list.

    Raises:
        FileNotFoundError: If an input path does not exist, or no zip files
            are found.
        ValueError: If an input file is not a ``.zip`` file.
    """
    zips: list[Path] = []
    for raw in inputs:
        path = Path(raw).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"Input not found: {path}")
        if path.is_dir():
            zips.extend(
                sorted(p for p in path.glob("*.zip") if p.is_file())
            )
        elif path.suffix.lower() == ".zip":
            zips.append(path)
        else:
            raise ValueError(f"Input is not a zip file or directory: {path}")

    # Drop duplicates while keeping order.
    unique = list(dict.fromkeys(p.resolve() for p in zips))
    if not unique:
        raise FileNotFoundError("No zip files found in the given input(s).")
    return unique


def _is_psd_member(info: zipfile.ZipInfo) -> bool:
    """Return True for real PSD entries, skipping macOS and hidden junk."""
    if info.is_dir():
        return False
    parts = PurePosixPath(info.filename.replace("\\", "/")).parts
    if not parts or "__MACOSX" in parts:
        return False
    name = parts[-1]
    if name.startswith("."):
        return False
    return name.lower().endswith(PSD_SUFFIX)


def _check_zip(zip_path: Path) -> tuple[Optional[str], int]:
    """Check one zip. Returns ``(problem, psd_count)``; problem is None if OK."""
    if not zip_path.is_file():
        return "file not found", 0
    if not zipfile.is_zipfile(zip_path):
        return "not a valid zip file (incomplete or corrupt download?)", 0
    try:
        with zipfile.ZipFile(zip_path) as archive:
            bad_member = archive.testzip()
            if bad_member is not None:
                return f"corrupt member '{bad_member}' (CRC check failed)", 0
            psd_count = sum(
                1 for info in archive.infolist() if _is_psd_member(info)
            )
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError) as exc:
        return f"unreadable zip ({exc})", 0
    except Exception as exc:  # zlib.error and similar decoder failures
        return f"failed integrity check ({exc})", 0

    if psd_count == 0:
        return "contains no PSD files", 0
    return None, psd_count


def verify_zips(zip_paths: Sequence[Path], verbose: bool = True) -> int:
    """Check that every zip is intact before any processing starts.

    Each zip must be a valid archive, every member must pass its CRC check
    (which catches truncated or partial downloads), and it must contain at
    least one PSD file. All zips are checked so a single error lists every
    bad download.

    Returns:
        int: Total number of PSD files across all zips.

    Raises:
        ValueError: If one or more zips fail the check.
    """
    problems: list[str] = []
    total = 0
    for zip_path in zip_paths:
        problem, count = _check_zip(Path(zip_path))
        if problem:
            problems.append(f"  ✗ {Path(zip_path).name}: {problem}")
            if verbose:
                print(f"✗ {Path(zip_path).name}: {problem}")
        else:
            total += count
            if verbose:
                print(f"✓ {Path(zip_path).name}: {count} PSD(s) OK")

    if problems:
        raise ValueError(
            "Zip integrity check failed; nothing was processed. "
            "Re-download these file(s):\n" + "\n".join(problems)
        )
    return total


def extract_psds(
    zip_paths: Sequence[Path],
    dest_dir: Path,
    limit: Optional[int] = None,
    skip_stems: Optional[set[str]] = None,
    verbose: bool = True,
) -> list[Path]:
    """Extract PSD files from zips into a flat ``dest_dir``.

    Only PSD members are extracted; ``__MACOSX`` entries, hidden files and
    directories are ignored. Member paths are flattened to their file name,
    and any name that would resolve outside ``dest_dir`` is rejected. When
    two zips contain the same file name, the first one wins.

    Args:
        zip_paths: Zip files to extract, in order.
        dest_dir: Directory to extract into (created if missing).
        limit: Stop after extracting this many PSD files.
        skip_stems: File stems to leave out (e.g. outputs that already exist).
        verbose: Print a line per skipped or duplicate file.

    Returns:
        list[Path]: Extracted PSD paths.
    """
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    skip_stems = skip_stems or set()

    extracted: list[Path] = []
    seen: dict[str, Path] = {}

    for zip_path in zip_paths:
        zip_path = Path(zip_path)
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                if limit is not None and len(extracted) >= limit:
                    return extracted
                if not _is_psd_member(info):
                    continue

                name = PurePosixPath(info.filename.replace("\\", "/")).name
                target = (dest_dir / name).resolve()
                if target.parent != dest_root:
                    logger.warning(
                        "Rejected unsafe path in %s: %s",
                        zip_path.name,
                        info.filename,
                    )
                    continue

                key = name.lower()
                if key in seen:
                    message = (
                        f"⚠ {name} in {zip_path.name} duplicates "
                        f"{seen[key].name}; keeping the first copy"
                    )
                    logger.warning(message)
                    if verbose:
                        print(message)
                    continue
                seen[key] = zip_path

                if Path(name).stem in skip_stems:
                    continue

                with archive.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                extracted.append(target)

    return extracted
