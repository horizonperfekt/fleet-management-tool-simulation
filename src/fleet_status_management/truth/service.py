"""Generate the services: which pair of sets runs which train on which day."""

import pandas as pd

TURNAROUND_MIN = 30      # minimum minutes at the end of the line before the next leg
DEPARTURE_STEP_MIN = 60  # gap between the first departures of pairs sharing a line


def make_pairs(set_ids: list[str], sets_per_service: int) -> list[list[str]]:
    """Group consecutive sets: [S101, S102], [S103, S104], ..."""
    if len(set_ids) % sets_per_service != 0:
        raise ValueError("n_sets must be divisible by sets_required_per_service")
    return [set_ids[i:i + sets_per_service] for i in range(0, len(set_ids), sets_per_service)]


def to_minutes(hhmm: str) -> int:
    """'06:30' -> 390 (minutes after midnight)."""
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def build_timetable(pairs: list[list[str]], services: dict) -> list[dict]:
    """The daily timetable: one entry per pair per leg, identical every day."""
    lines = services["lines"]
    n_legs = services["per_set_per_day"]
    first = to_minutes(services["first_departure"])
    last = to_minutes(services["last_departure"])
    leg_gap = (last - first) // n_legs  # spread a set's journeys/ services across the day

    timetable = []
    for p, pair in enumerate(pairs):
        line = lines[p % len(lines)]   # pairs take turns over the lines
        slot = p // len(lines)         # 0 = first pair on this line, 1 = second, ...

        if leg_gap < line["duration_min"] + TURNAROUND_MIN:
            raise ValueError(f"too many legs per day to fit line {line['stops']}")

        for leg in range(n_legs):
            departure_min = first + slot * DEPARTURE_STEP_MIN + leg * leg_gap
            if departure_min > last:
                raise ValueError("departures run past last_departure: too many pairs per line")
            timetable.append({
                "train_service": f"T{p + 1:02d}{leg + 1}",  # pair 1 leg 1 -> T011
                "pair": pair,
                "line": line,
                "slot": slot,
                "leg": leg,
                "departure_min": departure_min,
            })
    return timetable


def generate_services(trainsets: pd.DataFrame, config: dict, rng) -> pd.DataFrame:
    """One row per set per service (a service run by two sets gives two rows)."""
    services = config["services"]
    simulation = config["simulation"]
    n_legs = services["per_set_per_day"]

    timetabled = trainsets.loc[~trainsets["is_spare"], "set_id"].tolist()  # spares only cover
    pairs = make_pairs(timetabled, services["sets_required_per_service"])
    timetable = build_timetable(pairs, services)
    days = pd.date_range(simulation["start_date"], simulation["end_date"], freq="D")

    rows = []
    for day_no, day in enumerate(days):
        for entry in timetable:
            stops = entry["line"]["stops"]
            # Each leg goes the opposite way to the one before, carrying on from
            # yesterday, so a pair always starts where it last stopped.
            # Odd slots start from the other end, so both directions run in the morning.
            reverse = (entry["slot"] + day_no * n_legs + entry["leg"]) % 2 == 1
            origin, destination = (stops[-1], stops[0]) if reverse else (stops[0], stops[-1])

            sched_departure = day + pd.Timedelta(minutes=entry["departure_min"])
            sched_arrival = sched_departure + pd.Timedelta(minutes=entry["line"]["duration_min"])
            cancelled = bool(rng.random() < services["cancel_rate"])

            for set_id in entry["pair"]:  # same service, one row per set
                rows.append({
                    "service_id": f"{day:%Y%m%d}-{entry['train_service']}",
                    "service_date": day.date(),
                    "train_service": entry["train_service"],
                    "set_id": set_id,
                    "origin": origin,
                    "destination": destination,
                    "sched_departure": sched_departure,
                    "sched_arrival": sched_arrival,
                    # Placeholder: on time. The delay step adds the late minutes later.
                    "actual_departure": pd.NaT if cancelled else sched_departure,
                    "actual_arrival": pd.NaT if cancelled else sched_arrival,
                    "cancelled": cancelled,
                    "distance_km": entry["line"]["distance_km"],
                })
    return pd.DataFrame(rows)
