"""Generate the fleet: train sets and their coaches."""

import numpy as np
import pandas as pd

FIRST_SET_NUMBER = 101  # sets are S101, S102, ...


def generate_trainsets(config: dict, rng: np.random.Generator) -> pd.DataFrame:
    """One row per train set: set_id, n_coaches, hidden reliability_factor, is_spare.

    The timetabled sets come first (S101...), then the spares.
    """
    fleet = config["fleet"]
    n_timetabled = fleet["n_sets"]
    n_sets = n_timetabled + fleet["n_spare_sets"]
    reliability = fleet["reliability"]

    set_ids = [f"S{FIRST_SET_NUMBER + i}" for i in range(n_sets)]
    n_coaches = rng.choice(fleet["n_coaches_options"], size=n_sets)

    # Most sets vary a little around the mean (lognormal: always positive,
    # a slightly longer tail towards "worse").
    factors = rng.lognormal(mean=np.log(reliability["mean"]),
                            sigma=reliability["spread"], size=n_sets)

    # A few "bad actor" sets that fail much more often than the rest
    # (picked among the timetabled sets, so they show up in service).
    low, high = reliability["bad_actor_factor"]
    bad_actors = rng.choice(n_timetabled, size=reliability["bad_actors"], replace=False)
    factors[bad_actors] = rng.uniform(low, high, size=len(bad_actors))

    # Odometer at the start of the simulation (sets have different ages).
    low_km, high_km = fleet["start_mileage_km"]
    start_mileage = rng.integers(low_km, high_km + 1, size=n_sets)

    return pd.DataFrame({
        "set_id": set_ids,
        "reliability_factor": factors.round(2),
        "n_coaches": n_coaches,
        "start_mileage_km": start_mileage,
        "is_spare": [i >= n_timetabled for i in range(n_sets)],
    })


def coach_types_for_set(n_coaches: int, coach_types: dict) -> list[str]:
    """Coach type for each position 1..n_coaches.

    Layout: driving coach at each end, cafe coach(es) in the middle,
    first class right behind the front driving coach, the rest standard.
    """
    types = ["standard"] * n_coaches
    types[0] = "driving"
    types[-1] = "driving"

    # Cafe coaches centred in the set.
    n_cafe = coach_types["cafe_coaches"]
    cafe_start = (n_coaches - n_cafe) // 2
    for i in range(cafe_start, cafe_start + n_cafe):
        types[i] = "cafe"

    # First class in the front
    n_remaining = types.count("standard")
    n_first = max(1, round(n_remaining * coach_types["first_class_share"]))
    for i in range(1, n_coaches - 1):
        if n_first == 0:
            break
        if types[i] == "standard":
            types[i] = "first"
            n_first -= 1

    return types


def generate_coaches(trainsets: pd.DataFrame, config: dict) -> pd.DataFrame:
    """One row per coach: coach_id, set_id, position, type."""
    coach_types = config["fleet"]["coach_types"]
    rows = []
    for set_id, n_coaches in zip(trainsets["set_id"], trainsets["n_coaches"]):
        for position, coach_type in enumerate(coach_types_for_set(n_coaches, coach_types), start=1):
            rows.append({
                "coach_id": f"{set_id}-C{position:02d}",
                "set_id": set_id,
                "position": position,
                "type": coach_type,
            })
    return pd.DataFrame(rows)
