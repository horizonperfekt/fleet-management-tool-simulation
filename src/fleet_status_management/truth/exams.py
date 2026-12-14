"""Generate the exam schedule and the exam maintenance events.

Each set runs its own cycle per exam type: an exam is due at whichever comes
first, interval_days after the last one or interval_km more on the odometer.
The task appears 7-21 days before the due date, gets planned on time or late,
and is then carried out (sometimes after a cancelled first attempt) or skipped.

A skipped exam is never carried out: the next exam of that type is counted
from its due date. So "is a set overdue?" = is its latest exam of a type past
due + tolerance with no completed event.
"""

import math

import numpy as np
import pandas as pd

from fleet_status_management.truth.common import (
    as_of_end, daily_odometer, random_days, time_in_window,
)

ON_TIME_MAX_DAYS_EARLY = 3  # on-time exams are planned 0-3 days before due


class Odometer:
    """One set's odometer by day, extrapolated outside the simulation window."""

    def __init__(self, by_day: pd.Series, start_mileage: int):
        self.by_day = by_day  # odometer at the end of each day
        self.first_day = by_day.index[0]
        self.last_day = by_day.index[-1]
        self.start_mileage = start_mileage
        self.avg_daily_km = (float(by_day.iloc[-1]) - start_mileage) / len(by_day)

    def km_at(self, day: pd.Timestamp) -> float:
        """Odometer at the end of `day`."""
        if day < self.first_day:  # before the window: assume an average day's running
            return self.start_mileage - (self.first_day - day).days * self.avg_daily_km
        if day > self.last_day:
            return float(self.by_day.iloc[-1]) + (day - self.last_day).days * self.avg_daily_km
        return float(self.by_day.loc[day])

    def day_reaching(self, target_km: float) -> pd.Timestamp:
        """First day the odometer reaches target_km."""
        if target_km <= self.start_mileage:
            return self.first_day
        if self.avg_daily_km == 0:  # a set that never ran (a spare): km never triggers
            return pd.Timestamp.max.normalize()
        reached = self.by_day[self.by_day >= target_km]
        if len(reached):
            return reached.index[0]
        days_more = math.ceil((target_km - self.by_day.iloc[-1]) / self.avg_daily_km)
        return self.last_day + pd.Timedelta(days=days_more)


def plan_exam(due: pd.Timestamp, raised: pd.Timestamp, exams: dict,
              rng: np.random.Generator) -> pd.Timestamp:
    """Planned date: on or a few days before due, or late."""
    if rng.random() < exams["on_time_share"]:
        max_early = min(ON_TIME_MAX_DAYS_EARLY, (due - raised).days)
        return due - pd.Timedelta(days=int(rng.integers(0, max_early + 1)))
    return due + random_days(exams["late_days"], rng)


def generate_exams(trainsets: pd.DataFrame, services: pd.DataFrame, exam_types: pd.DataFrame,
                   config: dict, rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (exam_schedule, exam events). Events use temporary record ids "X1", "X2", ..."""
    exams = config["exams"]
    night_window = config["depot"]["night_window"]
    start = pd.Timestamp(config["simulation"]["start_date"])
    as_of = pd.Timestamp(config["simulation"]["as_of"])
    end_of_as_of = as_of_end(config)
    odometer = daily_odometer(trainsets, services, config)

    categories = list(exams["campaign_category_weights"])
    category_weights = np.array(list(exams["campaign_category_weights"].values()))
    category_weights = category_weights / category_weights.sum()

    schedule_rows, event_rows = [], []

    def add_event(set_id, exam_key, start_ts, end_ts, status):
        event_rows.append({
            "set_id": set_id,
            "record_id": f"X{len(event_rows) + 1}",
            "exam_id": exam_key,
            "defect_id": None,
            "start_date": start_ts,
            "end_date": end_ts,
            "execution_status": status,
            "type": "exam",
        })

    for set_id, start_mileage in zip(trainsets["set_id"], trainsets["start_mileage_km"]):
        odo = Odometer(odometer[set_id], start_mileage)

        for exam in exam_types.to_dict("records"):
            exam_type = str(exam["exam_type"])
            interval_days = int(exam["interval_days"])
            interval_km = float(exam["interval_km"])
            duration = pd.Timedelta(hours=float(exam["duration_hours"]))

            # Where the set is in this exam's cycle at the start: the last exam
            # was done somewhere within one cycle before the window.
            km_cycle_days = interval_km / odo.avg_daily_km if odo.avg_daily_km else math.inf
            cycle_days = min(interval_days, km_cycle_days)
            last_done = start - pd.Timedelta(days=int(rng.uniform(0, cycle_days)))
            last_km = odo.km_at(last_done)

            while True:
                due = min(last_done + pd.Timedelta(days=interval_days),
                          odo.day_reaching(last_km + interval_km))
                raised = max(due - random_days(exams["task_raised_days_before_due"], rng),
                             last_done + pd.Timedelta(days=1))
                if raised > as_of:
                    break

                exam_key = f"E{len(schedule_rows) + 1}"
                planned = plan_exam(due, raised, exams, rng)
                schedule_rows.append({
                    "set_id": set_id,
                    "exam_id": exam_key,
                    "task_raised_date": raised,
                    "due_date": due,
                    "planned_date": planned,
                    "campaign_category": str(rng.choice(categories, p=category_weights)),
                    "is_critical": bool(rng.random() < exams["critical_share"]),
                    "exam_type": exam_type,
                })

                outcome = rng.random()
                if outcome < exams["skipped_share"]:
                    # Never carried out; the next cycle counts from the due date.
                    last_done, last_km = due, odo.km_at(due)
                    continue

                booked = planned
                if outcome < exams["skipped_share"] + exams["cancelled_share"]:
                    # First attempt cancelled, rebooked a few days later.
                    cancelled_start = time_in_window(planned, night_window, rng)
                    if cancelled_start > end_of_as_of:
                        break
                    add_event(set_id, exam_key, cancelled_start, pd.NaT, "cancelled")
                    booked = planned + pd.Timedelta(days=int(rng.integers(1, 8)))

                start_ts = time_in_window(booked, night_window, rng)
                if start_ts > end_of_as_of:  # planned but not started yet
                    break
                end_ts = start_ts + duration
                if end_ts > end_of_as_of:
                    add_event(set_id, exam_key, start_ts, pd.NaT, "in progress")
                    break
                add_event(set_id, exam_key, start_ts, end_ts, "completed")
                last_done = end_ts.normalize()
                last_km = odo.km_at(last_done)

    return pd.DataFrame(schedule_rows), pd.DataFrame(event_rows)
