"""What happens to the records the assistant makes on page 3: check them, and save them.

Check: is this fault, repair, exam or clean already known? Simple rules, no LLM; the same ideas
as int_faults and int_cleaning in dbt.
Save: to data/new_reports.duckdb, one table per record type, with the same columns as the
stg_intake_* models plus `matched_ref` (the known record it belongs to), `visit` and `saved_at`.
The warehouse itself never changes, so nothing saved here affects the status or the ranking.
"""

import re
from datetime import datetime, timedelta

import duckdb
import pandas as pd

from fleet_status_management.dashboard.data import PROJECT_ROOT, dbt_vars, query
from fleet_status_management.intake.schemas import IntakeResult

NEW_REPORTS = PROJECT_ROOT / "data" / "new_reports.duckdb"
# the assistant's record types -> the warehouse table with the same columns
MODELS = {"faults": "stg_intake_faults", "maintenance_events": "stg_intake_maintenance",
          "delays": "stg_intake_delays", "cleaning_inspections": "stg_intake_cleaning"}
CLEAN_MATCH = timedelta(hours=2)   # as in int_cleaning
EXAM_MATCH = timedelta(days=1)


def number(text: str | None, digits: str) -> str | None:
    found = re.search(rf"\d{{{digits}}}", text or "")
    return found.group(0) if found else None


def moment(text: str | None) -> datetime | None:
    time = pd.to_datetime(text, errors="coerce") if text else pd.NaT
    return None if pd.isna(time) else time.to_pydatetime()


def to_rows(result: IntakeResult, report_id: str) -> dict[str, list[dict]]:
    """Set, coach and times as written -> ids and times, like the stg_intake_* models do."""
    rows: dict[str, list[dict]] = {}
    for table in MODELS:
        rows[table] = []
        for n, record in enumerate(getattr(result, table), start=1):
            r = record.model_dump()
            set_number, coach = number(r.get("set_ref"), "3"), number(r.get("coach_ref"), "1,2")
            train, date = re.search(r"T\d{3}", r.get("train_ref") or ""), moment(r.get("service_date"))
            departure = re.search(r"\d{2}:\d{2}", r.get("departure_time") or "")   # sometimes given with the date
            r |= {"report_id": report_id, "record_no": n,
                  "set_id": f"S{set_number}" if set_number else None,
                  "coach_position": int(coach) if coach else None,
                  "coach_id": f"S{set_number}-C{int(coach):02d}" if set_number and coach else None,
                  "noticed_at": moment(r.get("noticed_at")), "event_at": moment(r.get("at")),
                  "service_date": date, "departure_time": departure.group(0) if departure else None,
                  "delay_minutes": r.get("minutes"),
                  "service_id": f"{date:%Y%m%d}-{train.group(0)}" if train and date else None}
            rows[table].append(r)
    return rows


# ---------- check ----------

def records(df: pd.DataFrame) -> list[dict]:
    """Rows as dicts, with None for every empty value."""
    return [{str(k): None if pd.isna(v) else v for k, v in row.items()} for row in df.to_dict("records")]


def near(a: datetime | None, b: datetime | None, limit: timedelta) -> bool:
    return a is not None and b is not None and abs(a - b) <= limit


def find_fault(row: dict, at: datetime, known: list[dict]) -> dict | None:
    """The known fault this is about: same set, coach and type, and around the same time or still open."""
    systems = dict(query("select fault_type, system from fault_types").itertuples(index=False))
    limit = timedelta(hours=dbt_vars()["fault_match_hours"])

    def same(f: dict) -> bool:
        coach = row["coach_position"] is None or f["coach_position"] is None or row["coach_position"] == f["coach_position"]
        if row["fault_type"] and f["fault_type"]:
            kind = row["fault_type"] == f["fault_type"]
        else:   # one side has no exact type: compare the system (doors, toilets ...)
            kind = f["system"] is not None and systems.get(row["fault_type"]) == f["system"]
        # dbt only looks at the time; here a fault that is still open also counts, however long ago it was raised
        still_open = f["status"] in ("open", "in_repair") and f["raised_at"] <= at
        return coach and kind and (still_open or near(f["raised_at"], at, limit) or near(f["closed_at"], at, limit))

    matches = [f for f in known if same(f)]
    return min(matches, key=lambda f: abs(f["raised_at"] - at), default=None)


def check(rows: dict[str, list[dict]], sent_at: datetime, visit: str) -> None:
    """Adds to every row: `matched_ref` (the known record it belongs to, or None) and `outcome` (a sentence)."""
    sets = set(query("select set_id from fleet_status")["set_id"])
    mine = saved(visit)
    faults_here: list[dict] = []   # faults in this same report, for "found it, fixed it"
    systems = dict(query("select fault_type, system from fault_types").itertuples(index=False))

    def as_known(f: dict, ref: str) -> dict:
        return {**f, "fault_ref": ref, "system": systems.get(f["fault_type"]), "fault_text": f["problem"], "status": "saved",
                "raised_at": f["noticed_at"] or sent_at, "closed_at": None, "channel": "saved"}

    for table, items in rows.items():
        for row in items:
            row["matched_ref"] = None
            if table == "delays":
                row["outcome"] = "Not checked: delays aren't used in the fleet status yet."
                continue
            if row["set_id"] not in sets:
                row["outcome"] = "Can't be checked: " + (f"there is no set {row['set_id'][1:]}." if row["set_id"] else "the set is missing.")
                continue
            at = row["noticed_at"] or row["event_at"] or sent_at
            if table == "faults" or row.get("job") == "repair":
                known = records(query("""select fault_ref, coach_position, fault_type, system, fault_text, status,
                                         raised_at, closed_at, channel from int_faults where set_id = ?""", row["set_id"]))
                known += [as_known(f, f["report_id"]) for f in mine["faults"] if f["set_id"] == row["set_id"]]
                if table == "faults":
                    faults_here.append(as_known(row, "this report"))
                else:
                    known += [f for f in faults_here if f["set_id"] == row["set_id"]]
                match = find_fault(row, at, known)
                new = ("New: this fault isn't in the fault log yet." if table == "faults"
                       else "No matching fault found for this repair.")
                if match:
                    row["matched_ref"] = match["fault_ref"]
                    where = {"fault_log": "in the fault log", "intake_report": "from an earlier report", "saved": "in your saved reports"}
                    row["outcome"] = (
                        f"This is the repair of the fault in the same message: “{match['fault_text']}”." if match["fault_ref"] == "this report" else
                        f"{'Already known' if table == 'faults' else 'Repairs a known fault'}, {where[match['channel']]}: "
                        f"{match['fault_ref']}, “{match['fault_text']}”, raised {match['raised_at']:%d %b %Y}"
                        + ("" if match["status"] == "saved" else f", {match['status'].replace('_', ' ')}") + ".")
                else:
                    row["outcome"] = new
            elif table == "maintenance_events":
                exams = records(query("""select exam_task_ref, due_date, status, completed_date, is_latest from int_exams
                                         where set_id = ? and exam_type = ? order by due_date desc""", row["set_id"], row["exam_type"] or ""))
                match = (next((e for e in exams if near(e["completed_date"], at, EXAM_MATCH)), None)
                         or next((e for e in exams if e["is_latest"] and e["status"] != "completed"), None))
                if match:
                    row["matched_ref"] = match["exam_task_ref"]
                    row["outcome"] = (f"Belongs to a known exam: {match['exam_task_ref']}, due {match['due_date']:%d %b %Y}, "
                                      f"{match['status'].replace('_', ' ')}.")
                else:
                    row["outcome"] = "No matching exam found in the exam schedule."
            else:
                cleans = records(query("select ref, finished_at from int_cleaning where set_id = ?", row["set_id"]))
                cleans += [{"ref": c["report_id"], "finished_at": c["event_at"]} for c in mine[table] if c["set_id"] == row["set_id"]]
                match = next((c for c in cleans if near(c["finished_at"], at, CLEAN_MATCH)), None)
                if match:
                    row["matched_ref"] = match["ref"]
                    row["outcome"] = f"Already known: {match['ref']}, finished {match['finished_at']:%d %b %Y, %H:%M}."
                else:
                    row["outcome"] = "New: this clean isn't in the cleaning log yet."


# ---------- save ----------

def columns(table: str) -> dict[str, str]:
    """Column name -> type: those of the warehouse table, plus three of our own."""
    model = query("""select column_name, data_type from information_schema.columns
                     where table_name = ? order by ordinal_position""", MODELS[table])
    return {**dict(model.itertuples(index=False)), "matched_ref": "VARCHAR", "visit": "VARCHAR", "saved_at": "TIMESTAMP"}


def save(rows: dict[str, list[dict]], visit: str) -> None:
    with duckdb.connect(str(NEW_REPORTS)) as con:
        for table, items in rows.items():
            cols = columns(table)
            con.execute(f"create table if not exists {table} ({', '.join(f'{c} {t}' for c, t in cols.items())})")
            for row in items:
                values = {**row, "visit": visit, "saved_at": datetime.now().replace(microsecond=0)}
                con.execute(f"insert into {table} ({', '.join(cols)}) values ({', '.join('?' * len(cols))})", [values[c] for c in cols])


def saved(visit: str) -> dict[str, list[dict]]:
    """Everything saved in this visit, per table."""
    if not NEW_REPORTS.exists():
        return {table: [] for table in MODELS}
    with duckdb.connect(str(NEW_REPORTS)) as con:
        existing = {name for (name,) in con.execute("select table_name from information_schema.tables").fetchall()}
        return {table: records(con.execute(f"select * from {table} where visit = ? order by saved_at", [visit]).df())
                if table in existing else [] for table in MODELS}
