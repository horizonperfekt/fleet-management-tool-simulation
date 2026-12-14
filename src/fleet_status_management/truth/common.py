"""Small helpers shared by the truth generator steps."""

import numpy as np
import pandas as pd

from fleet_status_management.truth.service import to_minutes


def as_of_end(config: dict) -> pd.Timestamp:
    """End of the as_of day: anything starting after this hasn't happened yet."""
    return pd.Timestamp(config["simulation"]["as_of"]) + pd.Timedelta(days=1)


def simulation_days(config: dict) -> pd.DatetimeIndex:
    simulation = config["simulation"]
    return pd.date_range(simulation["start_date"], simulation["end_date"], freq="D")


def time_in_window(day: pd.Timestamp, window: list[str], rng: np.random.Generator) -> pd.Timestamp:
    """A random moment on `day` between window[0] and window[1] ('HH:MM')."""
    low, high = (to_minutes(t) for t in window)
    return day.normalize() + pd.Timedelta(minutes=int(rng.integers(low, high + 1)))


def random_hours(hour_range: list[float], rng: np.random.Generator) -> pd.Timedelta:
    low, high = hour_range
    return pd.Timedelta(minutes=round(rng.uniform(low, high) * 60))


def random_days(day_range: list[int], rng: np.random.Generator) -> pd.Timedelta:
    low, high = day_range
    return pd.Timedelta(days=int(rng.integers(low, high + 1)))


def daily_odometer(trainsets: pd.DataFrame, services: pd.DataFrame, config: dict) -> pd.DataFrame:
    """Odometer at the end of each day: one row per day, one column per set.

    Mileage isn't stored in the truth: it's start mileage + distance_km of the
    services the set actually ran (not cancelled).
    """
    days = simulation_days(config)
    ran = services[~services["cancelled"]]
    km_per_day = ran.groupby(["service_date", "set_id"])["distance_km"].sum().unstack(fill_value=0)
    km_per_day.index = pd.to_datetime(km_per_day.index)
    km_per_day = km_per_day.reindex(index=days, columns=trainsets["set_id"], fill_value=0)
    return km_per_day.cumsum() + trainsets.set_index("set_id")["start_mileage_km"]


def chronological_ids(df: pd.DataFrame, id_col: str, prefix: str,
                      sort_cols: list[str]) -> tuple[pd.DataFrame, dict]:
    """Replace temporary ids with readable ones numbered in time order.

    Returns the renumbered table and the old -> new mapping, so tables that
    point to these ids can be updated too.
    """
    df = df.sort_values(sort_cols, kind="stable").reset_index(drop=True)
    mapping = {old: f"{prefix}{i:05d}" for i, old in enumerate(df[id_col], start=1)}
    df[id_col] = df[id_col].map(mapping)
    return df, mapping
