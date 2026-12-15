"""Page 3: type a report, see which records the intake assistant makes of it, and save them.

Same code, model and prompt as the batch run (intake/extract.py). Each record is checked against
what is already known. Saved records go to their own tables (new_records.py), not to the fleet data.
"""

from datetime import datetime, time
from uuid import uuid4

import pandas as pd
import streamlit as st

from fleet_status_management.dashboard.data import DATE_TIME, fleet_status, query
from fleet_status_management.dashboard.new_records import check, save, saved, to_rows
from fleet_status_management.intake.extract import Extractor, load_settings
from fleet_status_management.intake.schemas import IntakeResult

REPORTS_PER_VISIT = 10   # every report is a paid LLM call; refreshing the page starts a new visit
EXAMPLES = {
    "Two problems, one fixed": "Set 109, door in C3 wouldn't shut at about 0820 this morning, reset it and it's fine "
                               "now, done by 0835. Also the wifi's been down in coach 7 since we left the depot.",
    "Already known": "sink in coach 2 on set 119 has got no water again, passengers can't wash their hands",
    "No set given": "aircon blowing warm in coach 5 again, passengers complaining",
    "A clean": "unit 114 routine clean finished 0540 today, 6/10, toilets in car 4 still grubby",
    "A delay with a cause": "T012 1300 Harbourside to Northgate, 15 late at Kingsmere today. Set 118 wipers packed in.",
}
TITLES = {"faults": "Fault", "maintenance_events": "Maintenance", "delays": "Delay", "cleaning_inspections": "Cleaning"}
LABELS = {"set_ref": "Set", "coach_ref": "Coach", "fault_type": "Fault type", "problem": "Problem", "noticed_at": "Noticed",
          "job": "Job", "exam_type": "Exam", "status": "Status", "at": "Time", "train_ref": "Train", "service_date": "Date",
          "departure_time": "Departure", "origin": "From", "destination": "To", "location": "Delayed at",
          "minutes": "Minutes late", "cause_category": "Cause", "clean_type": "Clean", "score": "Score out of 10"}


@st.cache_resource
def extractor() -> Extractor:
    return Extractor(load_settings())


def read_report(text: str) -> None:
    """Send the report to the assistant and keep its answer for the next page run."""
    if st.session_state.get("reports_read", 0) >= REPORTS_PER_VISIT:
        st.warning(f"That's the limit of {REPORTS_PER_VISIT} reports per visit. Thanks for trying it out!")
        st.stop()
    st.session_state["reports_read"] = st.session_state.get("reports_read", 0) + 1
    report = {"report_id": "try-it", "text": text, "reporter_role": st.session_state["role"],
              "submitted_at": st.session_state["sent_at"]}
    with st.spinner("Reading the report…"):
        answer = {"text": text, **extractor().extract_all([report])[0]}
    if "result" in answer:
        answer["rows"] = to_rows(IntakeResult.model_validate(answer["result"]), f"NEW-{st.session_state['reports_read']}")
        check(answer["rows"], st.session_state["sent_at"], visit)
    st.session_state["answer"] = answer


def show_records(result: IntakeResult, rows: dict[str, list[dict]], descriptions: dict[str, str]) -> None:
    records = [(title, record, row) for field, title in TITLES.items() for record, row in zip(getattr(result, field), rows[field])]
    if not records:
        st.write("The assistant found nothing to file in this report.")
        return
    for column, (title, record, row) in zip(st.columns(max(len(records), 2)), records):
        with column.container(border=True):
            lines = [f"**{title}**"]
            for name, value in record.model_dump().items():
                if value is None:
                    continue
                if name == "fault_type":
                    value = f"{value} ({descriptions[value]})"
                lines.append(f"{LABELS[name]}: {str(value).replace('_', ' ')}")
            st.markdown("  \n".join(lines))   # two spaces = a line break without a paragraph gap
            (st.success if row["outcome"].startswith("New") else st.info)(row["outcome"])


st.title("Try the assistant")
st.caption("The assistant turns free-text written notes into structured reports, and asks if important details are missing. "
           "Each record is checked against what is already known. Saved records are kept apart from the fleet data  \n"
           "Try writing a report the way staff would! (can be messy, unclear, has typos, ...). "
           "Inputs are sent to and processed by an LLM to generate the reports")

try:
    extractor()
except SystemExit as e:   # no API key
    st.error(f"The assistant needs an API key. {e}")
    st.stop()

visit: str = st.session_state.setdefault("visit", uuid4().hex)   # visitors only see their own records
as_of: datetime = pd.Timestamp(fleet_status()["as_of"].iloc[0]).to_pydatetime()
roles = query("select distinct reporter_role from stg_intake_reports order by 1")["reporter_role"].tolist()

st.pills("Examples", list(EXAMPLES), key="example",
         on_change=lambda: st.session_state.update(report_text=EXAMPLES.get(st.session_state["example"], "")))
st.text_area("Report", key="report_text", height=120, max_chars=1000,
             placeholder="For example: set 106, wifi down in coach 7 since 8 this morning")
role_column, sent_column, _ = st.columns([1, 1, 2])
role_column.selectbox("Who is writing", roles, index=roles.index("crew"), key="role")
sent_column.datetime_input("Sent at", datetime.combine(as_of, time(9)), key="sent_at",
                           help="“Today” and “last night” in the report are read relative to this.")
if st.button("Read report", type="primary"):
    if st.session_state["report_text"].strip():
        read_report(st.session_state["report_text"].strip())
    else:
        st.warning("Write a report first, or pick an example.")

if answer := st.session_state.get("answer"):
    st.divider()
    st.markdown("> " + answer["text"].replace("\n", "\n> "))
    if "error" in answer:
        st.error(f"The assistant couldn't read this report. Try again in a moment. ({answer['error']})")
        st.stop()
    result = IntakeResult.model_validate(answer["result"])
    types = query("select fault_type, description from fault_types")
    show_records(result, answer["rows"], dict(zip(types["fault_type"], types["description"])))
    if result.unclear and result.clarifying_question:
        st.warning(f"**The assistant asks:** {result.clarifying_question}")
        with st.form("reply", clear_on_submit=True, border=False):
            reply = st.text_input("Your answer", max_chars=200)
            if st.form_submit_button("Send answer") and reply.strip():
                read_report(f"{answer['text']}\n\n(Asked: {result.clarifying_question})\n{reply.strip()}")
                st.rerun()
    elif answer.get("saved"):
        st.success("Saved. You can find it under “Your saved records” below.")
    elif any(answer["rows"].values()) and st.button("Save"):
        save(answer["rows"], visit)
        answer["saved"] = True
        st.rerun()

mine = saved(visit)
if any(mine.values()):
    st.divider()
    st.subheader("Your saved records")
    st.caption("Stored in the same format as the reports in the fleet data, but in separate tables. "
               "They don't change the status or the ranking  \n"
               "Only you can see this list, and it's cleared when you refresh the page")
    for field, rows in mine.items():
        if rows:
            st.markdown(f"**{TITLES[field]}**")
            st.dataframe(pd.DataFrame(rows).drop(columns=["visit"]).dropna(axis=1, how="all"), hide_index=True, placeholder="–",
                         column_config={c: st.column_config.DatetimeColumn(format=DATE_TIME) for c in ("noticed_at", "event_at", "saved_at")})
