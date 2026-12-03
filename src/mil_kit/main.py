import argparse
import sys
from importlib.metadata import version
from pathlib import Path

from mil_kit.psd.batch import BatchJob
from mil_kit.watermark.batch import WatermarkJob
from mil_kit.meta.mdd import MetadataForMdd
from mil_kit.meta.audit import MilCountryAudit
from mil_kit.pipeline import PipelineJob


def get_version() -> str:
    try:
        return version("mil-kit")
    except Exception:
        return "unknown"


def add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-d", "--dir",
        required=True,
        help="Input directory containing image files",
    )
    parser.add_argument(
        "-o", "--output",
        help="Output directory (default: input directory)",
    )
    parser.add_argument(
        "-f", "--output-format",
        default="png",
        help="Output format (default: png)",
    )
    parser.add_argument(
        "-r", "--recursive",
        action="store_true",
        help="Process subdirectories recursively",
    )
    add_processing_args(parser)


def add_processing_args(parser: argparse.ArgumentParser) -> None:
    """Flags shared by every image-processing command."""
    parser.add_argument(
        "--max-resolution",
        type=int,
        help="Maximum resolution for output images",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="Limit the number of files to process",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        help="Maximum number of parallel workers (default: CPU count)",
    )
    parser.add_argument(
        "--file-timeout",
        type=float,
        default=300.0,
        help="Maximum processing time per file in seconds (default: 300)",
    )
    parser.add_argument(
        "--log-file",
        help="Path to log file",
    )
    parser.add_argument(
        "--no-overwrite",
        action="store_true",
        help="Skip files that already exist in the output directory",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress detailed progress output",
    )


def get_arg() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Batch process PSD files and apply watermarks.",
    )
    parser.add_argument(
        "-v", "--version",
        action="version",
        version=get_version(),
        help="Show program's version number and exit",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        metavar="<command>",
    )

    # --- export subcommand ---
    export_parser = subparsers.add_parser(
        "export",
        help="Batch hide text layers in PSDs and export images",
    )
    add_common_args(export_parser)

    # --- watermark subcommand ---
    watermark_parser = subparsers.add_parser(
        "watermark",
        help="Apply a copyright watermark to a directory of images",
    )
    add_common_args(watermark_parser)

    watermark_source = watermark_parser.add_argument_group(
        "watermark source (at least one required)"
    )
    watermark_source.add_argument(
        "-m", "--meta-file",
        help=(
            "Path to an Excel or CSV metadata file. Image file stems are "
            "matched against MIL# and the watermark text is set to "
            "'Photographer / ASM-MIL' for each matched file."
        ),
    )
    watermark_source.add_argument(
        "-t", "--text",
        help=(
            "Static fallback watermark text used when a file has no "
            "metadata match, or as the sole watermark source when "
            "--meta-file is not provided."
        ),
    )
    watermark_parser.add_argument(
        "--opacity",
        type=float,
        default=0.8,
        help="Watermark opacity between 0.0 and 1.0 (default: 0.8)",
    )

    # --- process subcommand ---
    process_parser = subparsers.add_parser(
        "process",
        help=(
            "Verify zip downloads, extract PSDs, export to PNG, and "
            "watermark in one step"
        ),
    )
    process_parser.add_argument(
        "-i", "--input",
        required=True,
        nargs="+",
        help="Zip file(s), or directories containing zip files",
    )
    process_parser.add_argument(
        "-o", "--output",
        required=True,
        help="Output directory for the watermarked images",
    )
    process_parser.add_argument(
        "-f", "--output-format",
        default="png",
        help="Format of the final watermarked images (default: png)",
    )
    process_source = process_parser.add_argument_group(
        "watermark source (at least one required)"
    )
    process_source.add_argument(
        "-m", "--meta-file",
        help="Path to an Excel or CSV metadata file (matched by MIL#)",
    )
    process_source.add_argument(
        "-t", "--text",
        help="Static fallback watermark text for files with no metadata match",
    )
    process_parser.add_argument(
        "--opacity",
        type=float,
        default=0.8,
        help="Watermark opacity between 0.0 and 1.0 (default: 0.8)",
    )
    process_parser.add_argument(
        "--work-dir",
        help=(
            "Where to put intermediate files "
            "(default: a .mil-kit-work folder inside the output directory)"
        ),
    )
    process_parser.add_argument(
        "--keep-intermediate",
        action="store_true",
        help="Keep the extracted PSDs and unwatermarked PNGs",
    )
    add_processing_args(process_parser)

    # --- mdd subcommand ---
    mdd_parser = subparsers.add_parser(
        "mdd",
        help="Merge MIL and MDD metadata and export as JSON",
    )
    mdd_parser.add_argument(
        "--mil-file",
        required=True,
        type=Path,
        help="Path to the MIL metadata file (CSV or Excel)",
    )
    mdd_parser.add_argument(
        "--mdd-file",
        required=True,
        type=Path,
        help="Path to the MDD metadata file (CSV or Excel)",
    )
    mdd_parser.add_argument(
        "--mil-img-dir",
        required=True,
        type=Path,
        help="Path to the MIL image directory",
    )
    mdd_parser.add_argument(
        "-o", "--output",
        required=True,
        type=Path,
        help="Output path for the exported JSON file",
    )

    # --- audit subcommand ---
    audit_parser = subparsers.add_parser(
        "audit",
        help="Flag MIL images taken outside the species' MDD country distribution",
    )
    audit_parser.add_argument(
        "--mil-file",
        required=True,
        type=Path,
        help="Path to the MIL metadata file (CSV or Excel)",
    )
    audit_parser.add_argument(
        "--mdd-file",
        required=True,
        type=Path,
        help="Path to the MDD metadata file (CSV or Excel)",
    )
    audit_parser.add_argument(
        "-o", "--output",
        type=Path,
        default=Path("results/mil_country_audit.csv"),
        help="Output path for the audit CSV (default: results/mil_country_audit.csv)",
    )

    return parser


def run_export(args: argparse.Namespace) -> None:
    job = BatchJob(
        input_dir=args.dir,
        output_dir=args.output,
        recursive=args.recursive,
        output_format=args.output_format,
        max_workers=args.max_workers,
        file_timeout=args.file_timeout,
        max_resolution=args.max_resolution,
        limit=args.limit,
        log_file=args.log_file,
        overwrite=not args.no_overwrite,
        verbose=not args.quiet,
    )
    job.run()


def run_watermark(args: argparse.Namespace) -> None:
    if not args.meta_file and not args.text:
        print(
            "Error: watermark requires --meta-file, --text, or both.",
            file=sys.stderr,
        )
        sys.exit(1)

    job = WatermarkJob(
        input_dir=args.dir,
        meta_file=args.meta_file,
        watermark_text=args.text,
        output_dir=args.output,
        recursive=args.recursive,
        output_format=args.output_format,
        opacity=args.opacity,
        max_workers=args.max_workers,
        file_timeout=args.file_timeout,
        max_resolution=args.max_resolution,
        limit=args.limit,
        log_file=args.log_file,
        overwrite=not args.no_overwrite,
        verbose=not args.quiet,
    )
    job.run()


def run_process(args: argparse.Namespace) -> None:
    if not args.meta_file and not args.text:
        print(
            "Error: process requires --meta-file, --text, or both.",
            file=sys.stderr,
        )
        sys.exit(1)

    job = PipelineJob(
        inputs=args.input,
        output_dir=args.output,
        meta_file=args.meta_file,
        watermark_text=args.text,
        opacity=args.opacity,
        max_resolution=args.max_resolution,
        max_workers=args.max_workers,
        file_timeout=args.file_timeout,
        limit=args.limit,
        log_file=args.log_file,
        overwrite=not args.no_overwrite,
        verbose=not args.quiet,
        keep_intermediate=args.keep_intermediate,
        work_dir=args.work_dir,
        output_format=args.output_format,
    )
    job.run()


def run_mdd(args: argparse.Namespace) -> None:
    job = MetadataForMdd(
        mil_path=args.mil_file,
        mdd_path=args.mdd_file,
        mil_img_dir=args.mil_img_dir,
    )
    job.to_json(args.output)


def run_audit(args: argparse.Namespace) -> None:
    job = MilCountryAudit(
        mil_path=args.mil_file,
        mdd_path=args.mdd_file,
    )
    job.to_csv(args.output)


def main() -> None:
    parser = get_arg()
    args = parser.parse_args()

    if args.command is None:
        parser.print_help(sys.stderr)
        sys.exit(1)

    handlers = {
        "export": run_export,
        "watermark": run_watermark,
        "process": run_process,
        "mdd": run_mdd,
        "audit": run_audit,
    }

    try:
        handlers[args.command](args)
    except Exception as e:
        print(f"Critical Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
