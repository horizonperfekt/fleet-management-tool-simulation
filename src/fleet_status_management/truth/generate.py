"""
Run the truth generator: load config, build each table, write to data/truth/.

Run from anywhere with:
    uv run python -m fleet_status_management.truth.generate
"""

import io
from contextlib import redirect_stdout
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import yaml

from fleet_status_management.truth import checks
from fleet_status_management.truth.cleaning import generate_cleaning
from fleet_status_management.truth.complaints import generate_complaints
from fleet_status_management.truth.defects import generate_defects
from fleet_status_management.truth.delays import apply_delays, generate_delays
from fleet_status_management.truth.exams import generate_exams
from fleet_status_management.truth.fleet import generate_coaches, generate_trainsets
from fleet_status_management.truth.maintenance import assign_ids, cover_or_cancel
from fleet_status_management.truth.service import generate_services

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_ROWS = 5  # rows printed per table after writing


def load_config() -> dict:
    with open(PROJECT_ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_seed(config: dict, name: str) -> pd.DataFrame:
    return pd.read_csv(PROJECT_ROOT / config["paths"]["seeds_dir"] / f"{name}.csv")


def write_table(df: pd.DataFrame, name: str, output_dir: Path) -> None:
    """Write one table as Parquet (readable by DuckDB and dbt later)."""
    path = output_dir / f"{name}.parquet"
    duckdb.sql(f"COPY (SELECT * FROM df) TO '{path.as_posix()}' (FORMAT parquet)")
    print(f"\n{name}: {len(df)} rows -> {path.relative_to(PROJECT_ROOT)}")
    print(df.head(SAMPLE_ROWS).to_string(index=False))


def main() -> None:
    config = load_config()
    rng = np.random.default_rng(config["simulation"]["seed"])
    output_dir = PROJECT_ROOT / config["paths"]["output_dir"]
    output_dir.mkdir(parents=True, exist_ok=True)
    fault_types = load_seed(config, "fault_types")
    exam_types = load_seed(config, "exam_types")

    # 1. Fleet
    trainsets = generate_trainsets(config, rng)
    coaches = generate_coaches(trainsets, config)
    checks.check_fleet(trainsets, coaches)

    # 2. Services (as timetabled; step 5 hands some to spares or cancels them)
    services = generate_services(trainsets, config, rng)

    # 3. Exams: schedule + exam events (due by days or km)
    exam_schedule, exam_events = generate_exams(trainsets, services, exam_types, config, rng)

    # 4. Defects + repair events
    defects, repair_events = generate_defects(trainsets, coaches, services, fault_types, config, rng)
    exam_schedule, defects, events = assign_ids(exam_schedule, defects, exam_events, repair_events)

    # 5. A set in the depot can't run: a spare covers, or the service is cancelled
    services = cover_or_cancel(services, events, defects, trainsets, config)

    # 6. Delays, and the actual times they cause
    delays = generate_delays(services, defects, fault_types, config, rng)
    services = apply_delays(services, delays)

    # 7. Cleaning, then complaints (cleanliness complaints follow the cleaning score)
    #    Complaints: NOT USED by the pipeline (out of scope for v1); kept so the random draws don't change.
    cleaning = generate_cleaning(trainsets, services, config, rng)
    complaints = generate_complaints(services, coaches, defects, events, delays, cleaning,
                                     fault_types, config, rng)

    # Sanity checks across all tables
    checks.check_services(services, trainsets, config)
    checks.check_maintenance(exam_schedule, defects, events, trainsets, coaches, services,
                             exam_types, fault_types)
    checks.check_delays_complaints_cleaning(delays, complaints, cleaning, services, coaches, defects)

    tables = {
        "trainset": trainsets,
        "coaches": coaches,
        "service": services,
        "exam_schedule": exam_schedule,
        "defects": defects,
        "maintenance_event": events,
        "delays": delays,
        "cleaning_inspection": cleaning,
        "complaints": complaints,
    }
    print("Writing truth tables:")
    for name, df in tables.items():
        write_table(df, name, output_dir)

    # Print the summary and keep a copy next to the tables.
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        checks.summarise(tables, exam_types, fault_types, config)
    summary = buffer.getvalue()
    print(summary)
    summary_path = output_dir / "summary.txt"
    summary_path.write_text(summary.lstrip(), encoding="utf-8")
    print(f"Summary saved to {summary_path.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
