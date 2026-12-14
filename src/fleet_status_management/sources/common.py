"""Helpers shared by the source generator: loading, ID formatting, typos."""

import re
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[3]
TRUTH_TABLES = ["trainset", "coaches", "service", "exam_schedule", "defects",
                "maintenance_event", "delays", "cleaning_inspection", "complaints"]


def load_settings() -> dict:
    with open(PROJECT_ROOT / "sources.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_truth(settings: dict) -> dict[str, pd.DataFrame]:
    truth_dir = PROJECT_ROOT / settings["paths"]["truth_dir"]
    return {name: duckdb.read_parquet(str(truth_dir / f"{name}.parquet")).df() for name in TRUTH_TABLES}


def load_fault_types() -> pd.DataFrame:
    return pd.read_csv(PROJECT_ROOT / "seeds" / "fault_types.csv").set_index("fault_type")


def set_number(set_id: str) -> str:
    """'S101' -> '101'."""
    return set_id.lstrip("S")


def format_set(set_id: str, pattern: str) -> str:
    """Write a set id the way a source does: format_set('S101', 'TS-{n}') -> 'TS-101'."""
    return pattern.format(n=set_number(set_id))


def coach_position(coach_id) -> int | None:
    """'S101-C03' -> 3."""
    if not isinstance(coach_id, str):
        return None
    return int(coach_id.split("-C")[1])


def format_date(value, date_format: str) -> str:
    return "" if pd.isna(value) else pd.Timestamp(value).strftime(date_format)


def keep_share(df: pd.DataFrame, share: float, rng: np.random.Generator) -> pd.DataFrame:
    """A random subset of rows (each kept with chance `share`), order preserved."""
    return df[rng.random(len(df)) < share]


WORD = re.compile(r"[A-Za-z]{4,}")  # words worth a typo: letters only, 4+ long


def add_typos(text: str, rate: float, rng: np.random.Generator) -> str:
    """Swap two neighbouring letters in some words. IDs and numbers are left alone
    (they contain digits, so they never match WORD as a whole word)."""
    def maybe_typo(match: re.Match) -> str:
        word = match.group(0)
        if rng.random() >= rate:
            return word
        i = int(rng.integers(1, len(word) - 1))
        return word[:i - 1] + word[i] + word[i - 1] + word[i + 1:]
    return re.sub(r"(?<![\w-])" + WORD.pattern + r"(?![\w-])", maybe_typo, text)
