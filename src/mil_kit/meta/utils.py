"""
Shared helpers for loading and cleaning MIL and MDD metadata files.
"""
import polars as pl
import re

from pathlib import Path


def load_file(file_path: Path) -> pl.DataFrame:
    """
    Dispatch file loading based on the file extension.

    Polars reads all columns as strings (``infer_schema_length=0``) to
    prevent MIL numbers from being silently cast to floats or integers,
    which would break string-based key matching.

    Returns:
        pl.DataFrame: Raw dataframe from the source file.
    """
    suffix = file_path.suffix.lower()
    if suffix in (".xlsx", ".xls"):
        return pl.read_excel(file_path, infer_schema_length=0)
    return pl.read_csv(file_path, infer_schema_length=0)


def clean_column_names(df: pl.DataFrame) -> pl.DataFrame:
    """
    Clean column names by stripping whitespace, replacing '#' with 'No',
    removing special characters, and converting to camelCase.

    Args:
        df (pl.DataFrame): Input dataframe with raw column names.

    Returns:
        pl.DataFrame: Dataframe with cleaned column names.
    """
    def to_camel(col: str) -> str:
        col = col.strip().replace("#", "No")
        col = re.sub(r"[^\w\s]", "", col)
        words = re.sub(r"([a-z])([A-Z])", r"\1 \2", col).split()
        return words[0].lower() + "".join(w.capitalize() for w in words[1:])

    return df.rename(to_camel)
