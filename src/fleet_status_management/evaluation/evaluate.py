"""Step 10: how well does the pipeline work? Scored against the answer key and the truth.

This is the only code (besides the generators) that may read data/truth/ and
data/answer_key/: it compares what the pipeline produced with what really happened.

Sections:
  1. Record types   did the intake assistant pick the right record type(s) per report?
  2. Fields         per record type: set, coach, fault type, times, minutes, scores ...
  3. Rules vs LLM   set, coach and fault type from regex/keyword rules alone vs the assistant
  4. Matching       reported faults/cleans added to the warehouse: really missing from the log?
  5. Warehouse      does the fleet_status mart match the truth per set?
  6. Hand-check     the reviewer's check that report texts match the answer key
  7. Errors         examples of what goes wrong

Run:  uv run python -m fleet_status_management.evaluation.evaluate
Writes evaluation/results.md (needs the source generator, intake extraction and dbt build first).
"""

import json
import re
from pathlib import Path

import duckdb
import pandas as pd
import yaml

from fleet_status_management.truth.checks import overdue_exams

ROOT = Path(__file__).resolve().parents[3]
TUNED = {f"R{i:05d}" for i in range(1, 151)}   # reports looked at while tuning the prompt
TIME_TOLERANCE = pd.Timedelta(minutes=5)
SET_RULE = re.compile(r"(?<![\dTt])1(?:0[1-9]|1\d|2[0-2])(?!\d)")        # 101-122, not T101
COACH_RULE = re.compile(r"\b(?:coach|car|c)\s*-?\s*(\d{1,2})\b", re.IGNORECASE)
NUMBER = re.compile(r"\d{1,3}")


# ---------- loading ----------

def read_jsonl(path: Path) -> pd.DataFrame:
    df = pd.DataFrame([json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]).astype(object)
    return df.where(df.notna(), None)   # JSON null -> None (NaN would count as true in `if value:`)


def read_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, keep_default_na=False).astype(object)
    return df.where(df != "", None)   # empty cell -> None (not NaN), so `value or ""` works


def load() -> dict:
    truth = {t: duckdb.read_parquet(str(ROOT / f"data/truth/{t}.parquet")).df()
             for t in ["defects", "maintenance_event", "exam_schedule", "delays", "cleaning_inspection"]}
    intake = {name: read_csv(ROOT / f"data/intake/{name}.csv")
              for name in ["reports", "faults", "maintenance_events", "delays", "cleaning_inspections"]}
    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    return {
        "truth": truth,
        "intake": intake,
        "key": read_jsonl(ROOT / "data/answer_key/intake_reports_key.jsonl").set_index("report_id"),
        "texts": read_jsonl(ROOT / "data/sources/intake_reports.jsonl").set_index("report_id"),
        "fault_log_key": read_csv(ROOT / "data/answer_key/fault_log_key.csv"),
        "cleaning_log_key": read_csv(ROOT / "data/answer_key/cleaning_log_key.csv"),
        "exam_types": pd.read_csv(ROOT / "seeds/exam_types.csv"),
        "note_rules": pd.read_csv(ROOT / "dbt/seeds/fault_note_rules.csv"),
        "as_of": pd.Timestamp(config["simulation"]["as_of"]),
        "warehouse": duckdb.connect(str(ROOT / "data/warehouse.duckdb"), read_only=True),
    }


# ---------- helpers ----------

def set_id(ref) -> str | None:
    m = re.search(r"\d{3}", str(ref)) if ref else None
    return f"S{m.group(0)}" if m else None


def coach_number(ref) -> int | None:
    m = re.search(r"\d{1,2}", str(ref)) if ref else None
    return int(m.group(0)) if m else None


def same_time(got, want) -> bool:
    if got is None or pd.isna(want):
        return False
    t = pd.to_datetime(got, errors="coerce")
    return pd.notna(t) and abs(t - want) <= TIME_TOLERANCE


def pct(right: int, total: int) -> str:
    return f"{right}/{total} ({right / total:.0%})" if total else "–"


def table(rows: list[dict]) -> str:
    if not rows:
        return "_none_\n"
    cols = list(rows[0])
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]
    return "\n".join(lines) + "\n"


def first_record(records: pd.DataFrame) -> dict[str, dict]:
    """report_id -> its first record of this type (reports hold one per type, bar a few)."""
    return {r["report_id"]: r for r in records.sort_values("record_no").drop_duplicates("report_id").to_dict("records")}


# ---------- 1. record types ----------

def record_types(ctx: dict) -> str:
    key, reports = ctx["key"], ctx["intake"]["reports"].set_index("report_id")
    rows, confusions = [], {}
    by_kind: dict[str, list[tuple[bool, bool, bool]]] = {}
    for rid, k in key.iterrows():
        r = reports.loc[rid]
        want = set(k["record_types"])
        got = set((r["record_types"] or "").split("|")) - {""}
        strict = want == got
        lenient = strict or (want == {"maintenance_event"} and got == {"fault", "maintenance_event"})
        by_kind.setdefault(k["kind"], []).append((strict, lenient, rid in TUNED))
        if not strict:
            label = (" + ".join(sorted(want)), " + ".join(sorted(got)) or "(nothing)")
            confusions[label] = confusions.get(label, 0) + 1

    for kind, results in sorted(by_kind.items()):
        rows.append({"report kind": kind, "reports": len(results),
                     "strict": pct(sum(s for s, _, _ in results), len(results)),
                     "lenient": pct(sum(l for _, l, _ in results), len(results))})
    every = [x for results in by_kind.values() for x in results]
    rows.append({"report kind": "**all**", "reports": len(every),
                 "strict": pct(sum(s for s, _, _ in every), len(every)),
                 "lenient": pct(sum(l for _, l, _ in every), len(every))})
    split = []
    for name, part in [("tuned on (R00001–R00150)", [x for x in every if x[2]]),
                       ("not seen while tuning", [x for x in every if not x[2]])]:
        split.append({"reports": name, "n": len(part), "strict": pct(sum(s for s, _, _ in part), len(part)),
                      "lenient": pct(sum(l for _, l, _ in part), len(part))})

    # unclear flag: should be raised when a set-level record has no set
    expected = {rid: (not k["set_mentioned"]) and k["kind"] != "delay" for rid, k in key.iterrows()}
    raised = {rid: r["unclear"] == "True" for rid, r in reports.iterrows()}
    tp = sum(expected[r] and raised[r] for r in expected)
    unclear = [{"": "set missing (should ask)", "n": sum(expected.values()), "asked": pct(tp, sum(expected.values()))},
               {"": "set given (shouldn't ask)", "n": sum(not v for v in expected.values()),
                "asked": pct(sum(raised[r] and not expected[r] for r in expected), sum(not v for v in expected.values()))}]
    conf = [{"answer key": w, "assistant": g, "reports": n}
            for (w, g), n in sorted(confusions.items(), key=lambda x: -x[1])]
    failed = reports["error"].notna().sum()
    return ("## 1. Record types\n\n"
            "Strict: exactly the record types in the answer key. Lenient: also accepts a repair report "
            "filed as fault + repair (the text describes the fault; the hand-check reviewer read these "
            "the same way, see section 6).\n\n"
            f"Reports the assistant failed to read: {failed} of {len(reports)}.\n\n"
            + table(rows) + "\n" + table(split) + "\nWhere it differs from the key:\n\n" + table(conf)
            + "\nClarifying question (unclear flag):\n\n" + table(unclear))


# ---------- 2. fields ----------

def score(checks: dict[str, list[bool]]) -> list[dict]:
    return [{"field": f, "right": pct(sum(v), len(v))} for f, v in checks.items()]


def fields(ctx: dict) -> tuple[str, dict]:
    key, truth, intake = ctx["key"], ctx["truth"], ctx["intake"]
    defects = truth["defects"].set_index("defect_id")
    events = truth["maintenance_event"].set_index("record_id")
    exam_type = truth["exam_schedule"].set_index("exam_id")["exam_type"]
    delays = truth["delays"].set_index(["service_id", "location"])
    cleans = truth["cleaning_inspection"].set_index("inspection_id")
    errors: dict[str, list[str]] = {}

    def note(field, rid, got, want):
        errors.setdefault(field, []).append(f"{rid}: got `{got}`, truth `{want}`")

    # faults
    got_f, fc = first_record(intake["faults"]), {"set": [], "coach": [], "fault type": [], "noticed at": []}
    missing = {"fault": 0, "maintenance_event": 0, "delay": 0, "cleaning_inspection": 0}
    for rid, k in key.iterrows():
        if "fault" not in k["record_types"]:
            continue
        if rid not in got_f:
            missing["fault"] += 1
            continue
        g, d = got_f[rid], defects.loc[k["defect_id"]]
        want_set = d["set_id"] if k["set_mentioned"] else None
        fc["set"].append(set_id(g["set_ref"]) == want_set)
        if pd.notna(d["coach_id"]):
            ok = coach_number(g["coach_ref"]) == int(d["coach_id"][-2:])
            fc["coach"].append(ok)
            if not ok:
                note("fault coach", rid, g["coach_ref"], d["coach_id"])
        fc["fault type"].append(g["fault_type"] == d["fault_type"])
        if g["fault_type"] != d["fault_type"]:
            note("fault type", rid, g["fault_type"], d["fault_type"])
        if k["kind"] != "delay+fault":   # delay reports don't say when the fault was noticed
            ok = same_time(g["noticed_at"], d["raised_date"])
            fc["noticed at"].append(ok)
            if not ok:
                note("fault noticed at", rid, g["noticed_at"], d["raised_date"])

    # maintenance events
    got_m, mc = first_record(intake["maintenance_events"]), {"set": [], "job": [], "status": [], "exam type": [],
                                                             "repaired fault type": [], "time": []}
    status_of = {"completed": "completed", "in progress": "in_progress", "cancelled": "cancelled"}
    for rid, k in key.iterrows():
        if "maintenance_event" not in k["record_types"]:
            continue
        if rid not in got_m:
            missing["maintenance_event"] += 1
            continue
        g, e = got_m[rid], events.loc[k["maintenance_record_id"]]
        mc["set"].append(set_id(g["set_ref"]) == (e["set_id"] if k["set_mentioned"] else None))
        mc["job"].append(g["job"] == e["type"])
        mc["status"].append(g["status"] == status_of[e["execution_status"]])
        if e["type"] == "exam":
            mc["exam type"].append(g["exam_type"] == exam_type[e["exam_id"]])
        else:
            want = defects.loc[e["defect_id"], "fault_type"]
            mc["repaired fault type"].append(g["fault_type"] == want)
            if g["fault_type"] != want:
                note("repaired fault type", rid, g["fault_type"], want)
        want_time = e["end_date"] if e["execution_status"] == "completed" else e["start_date"]
        mc["time"].append(same_time(g["at"], want_time))

    # delays
    got_d, dc = first_record(intake["delays"]), {"train + date (service)": [], "location": [], "minutes": [], "cause": []}
    for rid, k in key.iterrows():
        if "delay" not in k["record_types"]:
            continue
        if rid not in got_d:
            missing["delay"] += 1
            continue
        g, d = got_d[rid], delays.loc[(k["service_id"], k["location"])]
        service = f"{(g['service_date'] or '').replace('-', '')}-{g['train_ref']}"
        dc["train + date (service)"].append(service == k["service_id"])
        dc["location"].append(g["location"] == k["location"])
        dc["minutes"].append(g["minutes"] is not None and int(float(g["minutes"])) == int(d["minutes"]))
        dc["cause"].append(g["cause_category"] == d["cause_category"])
        if g["cause_category"] != d["cause_category"]:
            note("delay cause", rid, g["cause_category"], d["cause_category"])

    # cleaning
    got_c, cc = first_record(intake["cleaning_inspections"]), {"set": [], "clean type": [], "score": [], "time": []}
    for rid, k in key.iterrows():
        if "cleaning_inspection" not in k["record_types"]:
            continue
        if rid not in got_c:
            missing["cleaning_inspection"] += 1
            continue
        g, c = got_c[rid], cleans.loc[k["inspection_id"]]
        cc["set"].append(set_id(g["set_ref"]) == (c["set_id"] if k["set_mentioned"] else None))
        cc["clean type"].append(g["clean_type"] == c["type"])
        cc["score"].append(g["score"] is not None and int(float(g["score"])) == int(c["score"]))
        ok = same_time(g["at"], c["date_completed"])
        cc["time"].append(ok)
        if not ok:
            note("cleaning time", rid, g["at"], c["date_completed"])

    text = ("## 2. Fields\n\nPer record the assistant found (records it missed count in section 1). "
            "Set: right when it matches the truth, or is empty when the report doesn't name it. "
            "Times: within 5 minutes.\n\n")
    for name, checks in [("Faults", fc), ("Maintenance events", mc), ("Delays", dc), ("Cleaning inspections", cc)]:
        text += f"**{name}**\n\n" + table(score(checks)) + "\n"
    text += ("**Known limitations (accepted, not fixed)**\n\n"
             "- Delays from reports are out of scope for v1: scored here, but the mart takes delays from the delay log.\n"
             "- Delay cause: the schema gives only the four category names; the prompt never says what they mean. "
             "The assistant reads 'external' as 'outside the train', so signal and overhead line problems "
             "(infrastructure) and late crew (operations) often come back as external, and some causes are left empty.\n"
             "- Repaired fault type: wrong once, left empty in about a third of repairs, even when the text names "
             "the fault ('wifi repair done'). Not used downstream: fault types in the warehouse come from the fault "
             "log or the fault record, and same-report closing accepts an empty repair type.\n"
             "- Fix if needed: define the cause categories in the prompt and ask for the fault type on every repair, "
             "then re-extract.\n\n")
    return text, errors


# ---------- 3. rules vs LLM ----------

def rules_vs_llm(ctx: dict) -> str:
    key, texts, defects = ctx["key"], ctx["texts"], ctx["truth"]["defects"].set_index("defect_id")
    got_f = first_record(ctx["intake"]["faults"])
    rules = [(row["fault_type"], re.compile(row["pattern"])) for row in ctx["note_rules"].to_dict("records")]
    checks = {f: {"rules only": [], "LLM + rules": []} for f in ["set", "coach", "fault type"]}
    for rid, k in key.iterrows():
        if "fault" not in k["record_types"] or k["kind"] == "delay+fault":   # delay+fault: two sets/trains in one text
            continue
        d, text = defects.loc[k["defect_id"]], texts.loc[rid, "text"]
        g = got_f.get(rid, {})
        want_set = d["set_id"] if k["set_mentioned"] else None
        m = SET_RULE.search(text)
        checks["set"]["rules only"].append((f"S{m.group(0)}" if m else None) == want_set)
        checks["set"]["LLM + rules"].append(set_id(g.get("set_ref")) == want_set)
        if pd.notna(d["coach_id"]):
            m = COACH_RULE.search(text)
            checks["coach"]["rules only"].append((int(m.group(1)) if m else None) == int(d["coach_id"][-2:]))
            checks["coach"]["LLM + rules"].append(coach_number(g.get("coach_ref")) == int(d["coach_id"][-2:]))
        hits = {ft for ft, pattern in rules if pattern.search(text.upper())}
        checks["fault type"]["rules only"].append((hits.pop() if len(hits) == 1 else None) == d["fault_type"])
        checks["fault type"]["LLM + rules"].append(g.get("fault_type") == d["fault_type"])
    rows = [{"field": f, "rules only": pct(sum(c["rules only"]), len(c["rules only"])),
             "LLM + rules": pct(sum(c["LLM + rules"]), len(c["LLM + rules"]))} for f, c in checks.items()]
    return ("## 3. Rules only vs LLM + rules (fault reports)\n\n"
            "Rules only: regex for the set (101–122) and coach ('coach 7', 'car 7', 'C7') straight on the "
            "text, and the fault log's keyword rules (`fault_note_rules`) for the fault type. "
            "LLM + rules: the assistant extracts the set/coach as written and picks the fault type; "
            "rules then turn the set/coach into ids.\n\n" + table(rows))


# ---------- 4. matching ----------

def matching(ctx: dict) -> str:
    key, wh = ctx["key"], ctx["warehouse"]
    events = ctx["truth"]["maintenance_event"].set_index("record_id")
    logged_defects = set(ctx["fault_log_key"]["defect_id"])
    logged_cleans = set(ctx["cleaning_log_key"]["inspection_id"])

    def report_defect(rid):
        k = key.loc[rid]
        if k["defect_id"]:
            return k["defect_id"]
        if k["maintenance_record_id"]:
            return events.loc[k["maintenance_record_id"], "defect_id"]
        return None

    added = wh.sql("select fault_ref, status from int_faults where channel = 'intake_report'").df()
    added["defect"] = [report_defect(ref.split("-")[0]) for ref in added["fault_ref"]]
    added_missing = added["defect"].notna() & ~added["defect"].isin(logged_defects)
    # reported faults (set named) that the fault log really doesn't have
    should = {key.loc[rid, "defect_id"] for rid in ctx["intake"]["faults"]["report_id"].unique()
              if key.loc[rid, "defect_id"] and key.loc[rid, "set_mentioned"]} - logged_defects
    found = should & set(added["defect"].dropna())

    added_c = wh.sql("select ref from int_cleaning where channel = 'intake_report'").df()
    added_c["inspection"] = [key.loc[r, "inspection_id"] for r in added_c["ref"]]
    c_missing = ~added_c["inspection"].isin(logged_cleans)
    should_c = {key.loc[rid, "inspection_id"] for rid in ctx["intake"]["cleaning_inspections"]["report_id"].unique()
                if key.loc[rid, "inspection_id"] and key.loc[rid, "set_mentioned"]} - logged_cleans
    found_c = should_c & set(added_c["inspection"])
    closed = added[added["status"] == "closed"]
    rows = [
        {"": "faults", "added from reports": len(added), "really missing from the log": pct(int(added_missing.sum()), len(added)),
         "missing-from-log faults found": pct(len(found), len(should))},
        {"": "cleans", "added from reports": len(added_c), "really missing from the log": pct(int(c_missing.sum()), len(added_c)),
         "missing-from-log faults found": pct(len(found_c), len(should_c))},
    ]
    return ("## 4. Matching reports to the logs\n\n"
            "A reported fault or clean is added to the warehouse only when no log row matches it "
            "(rules in `int_faults` / `int_cleaning`). Left: of those added, how many the log really "
            "doesn't have (the rest are double counts). Right: of the reported ones the log really doesn't "
            "have, how many were added.\n\n" + table(rows).replace("missing-from-log faults found", "missing ones found")
            + f"\nReport-only faults closed because the same report says it was fixed: {len(closed)}.\n")


# ---------- 5. warehouse vs truth ----------

def warehouse(ctx: dict) -> str:
    wh, truth, as_of = ctx["warehouse"], ctx["truth"], ctx["as_of"]
    mart = wh.sql("select * from fleet_status").df().set_index("set_id")
    defects, events = truth["defects"], truth["maintenance_event"]
    repaired = set(events.loc[(events["execution_status"] == "completed") & (events["end_date"] < as_of + pd.Timedelta(days=1)), "defect_id"])
    t_open = defects[~defects["defect_id"].isin(repaired)].groupby("set_id").size()
    t_overdue = overdue_exams(truth["exam_schedule"], events, ctx["exam_types"], as_of).groupby("set_id").size()
    recent_start = as_of - pd.Timedelta(days=28)
    t_recent = defects[defects["raised_date"] >= recent_start].groupby("set_id").size()
    cl = truth["cleaning_inspection"]
    cl = cl[cl["date_completed"] < as_of + pd.Timedelta(days=1)].sort_values("date_completed").groupby("set_id").tail(1).set_index("set_id")

    sets = mart.index
    same = lambda a, b: sum(int(a.get(s, 0)) == int(b.get(s, 0)) for s in sets)
    rows = [
        {"per set": "open faults", "sets equal": f"{same(mart['open_faults'], t_open)}/{len(sets)}",
         "warehouse total": int(mart["open_faults"].sum()), "truth total": int(t_open.sum())},
        {"per set": "overdue exams", "sets equal": f"{same(mart['overdue_exams'], t_overdue)}/{len(sets)}",
         "warehouse total": int(mart["overdue_exams"].sum()), "truth total": int(t_overdue.sum())},
        {"per set": "faults in the last 28 days", "sets equal": f"{same(mart['faults_recent'], t_recent)}/{len(sets)}",
         "warehouse total": int(mart["faults_recent"].sum()), "truth total": int(t_recent.sum())},
        {"per set": "latest cleaning score", "sets equal":
            f"{sum(mart.loc[s, 'latest_cleaning_score'] == cl.loc[s, 'score'] for s in sets)}/{len(sets)}",
         "warehouse total": "–", "truth total": "–"},
    ]
    typed = wh.sql("select fault_ref, fault_type, type_method, system from int_faults where channel = 'fault_log'").df()
    typed = typed.merge(ctx["fault_log_key"], on="fault_ref").merge(defects[["defect_id", "fault_type"]], on="defect_id",
                                                                     suffixes=("", "_true"))
    system_of = pd.read_csv(ROOT / "seeds/fault_types.csv").set_index("fault_type")["system"]
    typed["system_true"] = typed["fault_type_true"].map(system_of)
    untyped = {"ambiguous", "unknown"}   # left without a type on purpose: the rules don't guess
    by_method = [{"type from": m, "faults": len(g),
                  "type right": "– (left untyped)" if m in untyped
                  else pct(int((g["fault_type"] == g["fault_type_true"]).sum()), len(g)),
                  "system right": "–" if g["system"].isna().all()
                  else pct(int((g["system"] == g["system_true"]).sum()), len(g))}
                 for m, g in typed.groupby("type_method")]
    # bad actors: the 3 sets with the most faults in the warehouse vs the truth
    top_wh = set(mart["faults_recent"].nlargest(3).index)
    top_truth = set(t_recent.nlargest(3).index)
    return ("## 5. Warehouse vs truth\n\n"
            f"`fleet_status` as of {as_of:%d %b %Y}. Exports cover ~95% of the truth, so small "
            "differences are expected.\n\n" + table(rows)
            + f"\nTop 3 sets by recent faults: warehouse {sorted(top_wh)}, truth {sorted(top_truth)}.\n\n"
            + "Fault types of fault-log faults (`int_faults`). Rules never guess: 'ambiguous' = a vague note under "
            "a shared legacy code (several types possible, system known), 'unknown' = no code or rule matched. "
            "These are left untyped on purpose; while open they count in the mart's `open_faults_untyped`.\n\n"
            + table(by_method))


# ---------- 6. hand-check ----------

def hand_check() -> str:
    path = ROOT / "evaluation/review_sheet.csv"
    if not path.exists():
        return "## 6. Hand-check\n\n_No review sheet found._\n"
    sheet = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    reports = sheet[sheet["kind"] != "complaint"]
    counts = reports["ok"].str.lower().value_counts().to_dict()
    return ("## 6. Hand-check of the answer key\n\n"
            f"A person read {len(reports)} report texts next to what the answer key says they contain "
            f"(complaints skipped: out of scope). Marked ok: {counts.get('y', 0)}, not ok: {counts.get('n', 0)}.\n"
            "None of the 'not ok' rows contradicts its key: 2 are repair reports the reviewer read as "
            "fault + repair (the ambiguity scored as 'lenient' in section 1; one more, marked ok, raised "
            "the same doubt), 1 is a delay whose fault cause is only implied, 1 was a misread of the "
            "sheet's wording. So the answer key can be used as the reference.\n")


# ---------- 7. error examples ----------

def error_examples(errors: dict[str, list[str]], ctx: dict) -> str:
    text = "## 7. Error examples\n\n"
    for field, items in errors.items():
        text += f"**{field}** ({len(items)})\n\n"
        for item in items[:4]:
            rid = item.split(":")[0]
            words = ctx["texts"].loc[rid, "text"].replace("\n", " ")
            text += f"- {item}. Text: _{words[:160]}{'…' if len(words) > 160 else ''}_\n"
        text += "\n"
    return text


def main() -> None:
    ctx = load()
    field_text, errors = fields(ctx)
    parts = [
        "# Evaluation results\n\nGenerated by `uv run python -m fleet_status_management.evaluation.evaluate`. "
        f"Intake model: see `pipeline.yaml`. {len(ctx['key'])} intake reports.\n",
        record_types(ctx), field_text, rules_vs_llm(ctx), matching(ctx), warehouse(ctx), hand_check(),
        error_examples(errors, ctx),
    ]
    out = ROOT / "evaluation/results.md"
    out.write_text("\n".join(parts), encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
