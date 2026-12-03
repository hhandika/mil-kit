from pathlib import Path
import zipfile

from PIL import Image
import pytest

from mil_kit.archive import collect_zips, extract_psds, verify_zips
from mil_kit.main import get_arg
from mil_kit.pipeline import WORK_DIR_NAME, PipelineJob

SAMPLE_PSD = Path(__file__).parent / "data" / "simple-1textlayer-with-artboard.psd"


def _make_zip(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def _download_zip(path: Path, stem: str = "1234") -> Path:
    data = SAMPLE_PSD.read_bytes()
    return _make_zip(
        path,
        {
            f"{stem}.psd": data,
            f"__MACOSX/._{stem}.psd": b"junk",
            ".DS_Store": b"junk",
            "../evil.psd": data,
        },
    )


def _corrupt_member(path: Path) -> Path:
    """Flip bytes inside the first member's stored data (CRC mismatch)."""
    with zipfile.ZipFile(path) as zf:
        info = zf.infolist()[0]
    raw = bytearray(path.read_bytes())
    # Local header is 30 bytes + filename + extra; data follows.
    start = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
    for i in range(start + 10, start + 40):
        raw[i] ^= 0xFF
    path.write_bytes(bytes(raw))
    return path


# --- verify_zips -----------------------------------------------------------


def test_verify_zips_accepts_intact_download(tmp_path, capsys):
    zip_path = _download_zip(tmp_path / "ok.zip")
    assert verify_zips([zip_path]) == 2  # 1234.psd and ../evil.psd
    assert "ok.zip: 2 PSD(s) OK" in capsys.readouterr().out


def test_verify_zips_rejects_truncated_download(tmp_path):
    good = _download_zip(tmp_path / "good.zip")
    truncated = tmp_path / "truncated.zip"
    truncated.write_bytes(good.read_bytes()[: good.stat().st_size // 2])
    with pytest.raises(ValueError, match="truncated.zip"):
        verify_zips([truncated], verbose=False)


def test_verify_zips_rejects_crc_mismatch(tmp_path):
    bad = _corrupt_member(_download_zip(tmp_path / "bad.zip"))
    with pytest.raises(ValueError, match="bad.zip"):
        verify_zips([bad], verbose=False)


def test_verify_zips_rejects_non_zip_and_empty_zip(tmp_path):
    not_zip = tmp_path / "fake.zip"
    not_zip.write_text("not a zip")
    empty = _make_zip(tmp_path / "empty.zip", {"readme.txt": b"hi"})
    good = _download_zip(tmp_path / "good.zip")

    with pytest.raises(ValueError) as excinfo:
        verify_zips([not_zip, good, empty], verbose=False)

    message = str(excinfo.value)
    assert "fake.zip" in message
    assert "empty.zip" in message
    assert "no PSD" in message
    assert "good.zip" not in message


# --- collect_zips / extract_psds -------------------------------------------


def test_collect_zips_from_directory(tmp_path):
    a = _download_zip(tmp_path / "dl" / "a.zip")
    b = _download_zip(tmp_path / "dl" / "b.zip")
    (tmp_path / "dl" / "notes.txt").write_text("x")
    assert collect_zips([tmp_path / "dl"]) == [a.resolve(), b.resolve()]


def test_collect_zips_requires_some_zip(tmp_path):
    with pytest.raises(FileNotFoundError):
        collect_zips([tmp_path])


def test_extract_psds_skips_junk_and_stays_in_dest(tmp_path):
    zip_path = _download_zip(tmp_path / "dl.zip")
    dest = tmp_path / "work" / "psd"

    extracted = extract_psds([zip_path], dest, verbose=False)

    assert sorted(p.name for p in extracted) == ["1234.psd", "evil.psd"]
    assert sorted(p.name for p in dest.iterdir()) == ["1234.psd", "evil.psd"]
    assert not (tmp_path / "work" / "evil.psd").exists()
    assert not (dest / "__MACOSX").exists()


def test_extract_psds_keeps_first_duplicate_and_honors_limit(tmp_path):
    a = _make_zip(tmp_path / "a.zip", {"1.psd": b"first", "2.psd": b"two"})
    b = _make_zip(tmp_path / "b.zip", {"1.psd": b"second", "3.psd": b"three"})
    dest = tmp_path / "out"

    extracted = extract_psds([a, b], dest, verbose=False)
    assert sorted(p.name for p in extracted) == ["1.psd", "2.psd", "3.psd"]
    assert (dest / "1.psd").read_bytes() == b"first"

    limited = extract_psds([a, b], tmp_path / "limited", limit=1, verbose=False)
    assert len(limited) == 1


# --- PipelineJob -----------------------------------------------------------


def _job(tmp_path, inputs, **kwargs):
    kwargs.setdefault("watermark_text", "Test")
    kwargs.setdefault("max_workers", 1)
    kwargs.setdefault("verbose", False)
    return PipelineJob(inputs=inputs, output_dir=tmp_path / "out", **kwargs)


def test_pipeline_runs_end_to_end(tmp_path):
    zip_path = _make_zip(
        tmp_path / "dl" / "OneDrive_1.zip",
        {"1234.psd": SAMPLE_PSD.read_bytes(), "__MACOSX/._1234.psd": b"junk"},
    )

    stats = _job(tmp_path, [tmp_path / "dl"]).run()

    out = tmp_path / "out" / "1234.png"
    assert out.exists()
    with Image.open(out) as img:
        assert img.format == "PNG"
    assert stats["extracted"] == 1
    assert stats["export"]["success"] == 1
    assert stats["watermark"]["success"] == 1
    assert not (tmp_path / "out" / WORK_DIR_NAME).exists()
    assert zip_path.exists()  # the download is left untouched


def test_pipeline_keep_intermediate(tmp_path):
    _make_zip(tmp_path / "a.zip", {"1234.psd": SAMPLE_PSD.read_bytes()})

    _job(tmp_path, [tmp_path / "a.zip"], keep_intermediate=True).run()

    work = tmp_path / "out" / WORK_DIR_NAME
    assert (work / "psd" / "1234.psd").exists()
    assert (work / "png" / "1234.png").exists()


def test_pipeline_stops_on_corrupt_zip_before_extracting(tmp_path):
    good = _download_zip(tmp_path / "good.zip")
    bad = _corrupt_member(_download_zip(tmp_path / "bad.zip"))
    job = _job(tmp_path, [good, bad])

    with pytest.raises(ValueError, match="bad.zip"):
        job.run()

    # Verification runs before anything is created or extracted.
    assert not (tmp_path / "out").exists()


def test_pipeline_requires_watermark_source(tmp_path):
    _download_zip(tmp_path / "a.zip")
    with pytest.raises(ValueError, match="meta_file or watermark_text"):
        PipelineJob(inputs=[tmp_path / "a.zip"], output_dir=tmp_path / "out")


def test_process_cli_arguments():
    args = get_arg().parse_args(
        ["process", "-i", "a.zip", "b", "-o", "out", "-t", "X", "--limit", "2"]
    )
    assert args.command == "process"
    assert args.input == ["a.zip", "b"]
    assert args.limit == 2
    assert args.keep_intermediate is False


def test_pipeline_webp_output_at_max_resolution(tmp_path):
    _make_zip(tmp_path / "a.zip", {"1234.psd": SAMPLE_PSD.read_bytes()})

    _job(tmp_path, [tmp_path / "a.zip"], output_format="webp", max_resolution=50).run()

    out = tmp_path / "out" / "1234.webp"
    with Image.open(out) as img:
        assert img.format == "WEBP"
        assert max(img.size) <= 50
    assert not list((tmp_path / "out").glob("*.png"))


def test_pipeline_rejects_unknown_format(tmp_path):
    _download_zip(tmp_path / "a.zip")
    with pytest.raises(ValueError, match="Unsupported format"):
        _job(tmp_path, [tmp_path / "a.zip"], output_format="gif")
