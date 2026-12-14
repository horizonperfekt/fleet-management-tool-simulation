"""
Run the source generator: read the truth, write the messy sources and the answer key.

    uv run python -m fleet_status_management.sources.generate            # everything
    uv run python -m fleet_status_management.sources.generate --limit 20  # first 20 reports only (try-out)
    uv run python -m fleet_status_management.sources.generate --no-llm    # templates, no API calls

Outputs (data/sources/ is all the pipeline may read):
    data/sources/fault_log.csv, fault_codes.csv, exam_schedule.csv, delay_log.csv
    data/sources/intake_reports.jsonl     free-text reports from staff
    data/sources/complaints.jsonl         free-text passenger complaints (NOT USED by the pipeline, out of scope for v1)
    data/answer_key/*                     links from every source row back to the truth
"""

import argparse
import json

import numpy as np
import pandas as pd

from fleet_status_management.sources import exports
from fleet_status_management.sources.common import (
    PROJECT_ROOT, add_typos, load_fault_types, load_settings, load_truth,
)
from fleet_status_management.sources.reports import ReportBuilder
from fleet_status_management.sources.writer import Writer, build_prompt


def write_jsonl(rows: list[dict], path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="only write this many reports (spread over the kinds)")
    parser.add_argument("--no-llm", action="store_true", help="use templates instead of the LLM")
    args = parser.parse_args()

    settings = load_settings()
    if args.no_llm:
        settings["llm"]["enabled"] = False
    rng = np.random.default_rng(settings["seed"])
    truth = load_truth(settings)
    fault_types = load_fault_types()
    exam_types = pd.read_csv(PROJECT_ROOT / "seeds" / "exam_types.csv").set_index("exam_type")
    out_dir = PROJECT_ROOT / settings["paths"]["output_dir"]
    key_dir = PROJECT_ROOT / settings["paths"]["answer_key_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    key_dir.mkdir(parents=True, exist_ok=True)

    # 1. Structured exports
    note_rng = np.random.default_rng([settings["seed"], 1])  # own stream: see exports.fault_log
    fault_log, fault_key = exports.fault_log(truth, settings, rng, note_rng)
    exam_export, exam_key = exports.exam_schedule(truth, settings, rng)
    delay_export, delay_key = exports.delay_log(truth, settings, rng)
    cleaning_rng = np.random.default_rng([settings["seed"], 2])  # own stream: adding it changed nothing else
    cleaning_export, cleaning_key = exports.cleaning_log(truth, settings, cleaning_rng)
    for name, df in [("fleet_register", exports.fleet_register(truth, settings)),
                     ("unit_allocation", exports.unit_allocation(truth, settings)),
                     ("fault_log", fault_log), ("fault_codes", exports.fault_codes(settings)),
                     ("exam_schedule", exam_export), ("delay_log", delay_export),
                     ("cleaning_log", cleaning_export)]:
        df.to_csv(out_dir / f"{name}.csv", index=False)
        print(f"{name}: {len(df)} rows")
    for name, df in [("fault_log", fault_key), ("exam_schedule", exam_key), ("delay_log", delay_key),
                     ("cleaning_log", cleaning_key)]:
        df.to_csv(key_dir / f"{name}_key.csv", index=False)

    # 2. Free-text reports and complaints: choose, render facts, write
    builder = ReportBuilder(truth, fault_types, exam_types, settings, rng)
    specs = sorted(builder.build(), key=lambda s: s["submitted_at"])
    if args.limit:  # a spread of kinds, for trying out prompts cheaply
        by_kind = {}
        for spec in specs:
            by_kind.setdefault(spec["kind"], []).append(spec)
        per_kind = max(1, args.limit // len(by_kind))
        specs = sorted((s for group in by_kind.values() for s in group[:per_kind]),
                       key=lambda s: s["submitted_at"])
    roles = settings["reports"]["roles"]
    facts = [builder.facts(s) for s in specs]
    prompts = [build_prompt(roles[s["role"]], f, s["kind"] == "complaint", s["submitted_at"]) for s, f in zip(specs, facts)]
    print(f"writing {len(specs)} texts ({'LLM' if settings['llm']['enabled'] else 'templates'})")
    texts = Writer(settings).write_all(prompts, facts)

    report_id_of = {}
    reports, complaints, report_key, complaint_key = [], [], [], []
    typo_cfg = settings["reports"]
    n_report = n_complaint = 0
    for spec, text in zip(specs, texts):
        if spec["role"] in typo_cfg["typo_roles"]:
            text = add_typos(text, typo_cfg["typo_rate"], rng)
        key = builder.answer_key(spec)
        if spec["kind"] == "complaint":
            n_complaint += 1
            ref = f"C{n_complaint:05d}"
            complaints.append({"complaint_ref": ref, "received_at": spec["submitted_at"], "text": text})
            complaint_key.append({"complaint_ref": ref, **key})
        else:
            n_report += 1
            ref = f"R{n_report:05d}"
            report_id_of[spec["uid"]] = ref
            reports.append({"report_id": ref, "submitted_at": spec["submitted_at"],
                            "reporter_role": spec["role"], "text": text})
            report_key.append({"report_id": ref, "kind": spec["kind"],
                               "duplicate_of": spec["duplicate_of"], **key})
    for row in report_key:  # duplicate_of: the original's report id (if it was kept by --limit)
        row["duplicate_of"] = report_id_of.get(row["duplicate_of"])

    write_jsonl(reports, out_dir / "intake_reports.jsonl")
    write_jsonl(complaints, out_dir / "complaints.jsonl")
    write_jsonl(report_key, key_dir / "intake_reports_key.jsonl")
    write_jsonl(complaint_key, key_dir / "complaints_key.jsonl")
    kinds = pd.Series([s["kind"] for s in specs]).value_counts().to_dict()
    print(f"intake_reports: {len(reports)}, complaints: {len(complaints)}; by kind: {kinds}")


if __name__ == "__main__":
    main()
