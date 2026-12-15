"""Page 2: one set's faults, exams and cleaning."""

import altair as alt
import pandas as pd
import streamlit as st

from fleet_status_management.dashboard.data import BLUE, DATE, DATE_TIME, bar_chart, dbt_vars, fleet_status, query

LEVELS = ["could stop the train", "severe", "medium", "minor"]   # most to least urgent
FAULT_COLUMNS = {
    "raised_at": st.column_config.DatetimeColumn("Raised", format=DATE_TIME, width=140),
    "coach_position": st.column_config.NumberColumn("Coach", width=60),
    "problem": st.column_config.TextColumn("Problem", width=250),
    "level": st.column_config.TextColumn("Severity", width=140),
    "is_possible_repeat": st.column_config.CheckboxColumn("Came back", width=85),
    "status": st.column_config.TextColumn("Status", width=70),
    "closed_at": st.column_config.DatetimeColumn("Fixed", format=DATE_TIME, width=140),
    "source": st.column_config.TextColumn("Source", width=85),
    "fault_text": st.column_config.TextColumn("Original note"),
}

fleet = fleet_status().set_index("set_id")
recent_days = dbt_vars()["recent_days"]


def severity_filter(df: pd.DataFrame, key: str) -> pd.DataFrame:
    """Buttons for one or more severities; with none picked, everything is shown."""
    picked = st.pills("Severity (pick one or more, or none for all)", LEVELS, selection_mode="multi",
                      format_func=str.capitalize, key=key)
    return df[df["level"].isin(picked)] if picked else df


st.title("Set detail")
sets = sorted(fleet.index)
chosen = st.session_state.get("set_id", fleet.index[0])   # from the priority list, else the most urgent set
set_id = st.selectbox("Set", sets, index=sets.index(chosen), width=200) or chosen
st.session_state["set_id"] = set_id
s = fleet.loc[set_id]
st.caption(f"{'Spare set' if s['is_spare'] else 'Regular service'} - {s['n_coaches']} coaches. "
           f"Status last updated on {s['as_of']:%d %B %Y}")

tiles = st.columns([1, 1, 1.4, 1, 1])   # the next service needs room for a date and a time


def tile(n: int, label: str, value: str, note: str, alert: bool = False) -> None:
    tiles[n].metric(label, value, note, delta_color="inverse" if alert else "off", delta_arrow="off", border=True)


def day(date: pd.Timestamp) -> str:
    return f"{date.day} {date:%b}"


tile(0, "Priority", f"{s['priority_rank']} of {len(fleet)}", f"score {s['priority_score']} of 100")
tile(1, "Open faults", str(s["open_faults"]), f"{s['faults_recent']} new in {recent_days} days")
if pd.isna(s["next_service_at"]):
    tile(2, "Next service", "None", "spare set" if s["is_spare"] else "nothing planned")
else:
    tile(2, "Next service", f"{day(s['next_service_at'])}, {s['next_service_at']:%H:%M}", f"train {s['next_service'].split()[0]}")
if pd.isna(s["next_exam_due"]):
    tile(3, "Next exam", "None", "not scheduled yet")
else:
    tile(3, "Next exam", day(s["next_exam_due"]), f"{s['next_exam_type']}{', overdue' if s['overdue_exams'] else ''}",
         alert=s["overdue_exams"] > 0)
tile(4, "Latest clean", f"{s['latest_cleaning_score']:.0f}/10", f"{s['latest_cleaning_type']}, {day(s['last_cleaned_at'])}")

st.markdown(f"**Rank explanation:** {s['priority_reason']}")
if pd.notna(s["next_service_at"]):
    st.markdown(f"**Next service:** {s['next_service']}")

faults = query("""
    select raised_at, coach_position, coalesce(fault_description, 'not identified (' || coalesce(system, 'system unknown') || ')') as problem,
        case when breakdown_critical then 'could stop the train' when severity = 3 then 'severe'
             when severity = 2 then 'medium' else 'minor' end as level,
        is_possible_repeat, replace(status, '_', ' ') as status, closed_at, fault_text,
        case channel when 'fault_log' then 'fault log' else 'staff report' end as source
    from int_faults where set_id = ? order by raised_at desc""", set_id)

st.subheader("Open faults")
is_open = faults["status"].isin(["open", "in repair"])
if is_open.any():
    st.dataframe(faults[is_open], column_config=FAULT_COLUMNS, hide_index=True, placeholder="–",
                 column_order=[c for c in FAULT_COLUMNS if c != "closed_at"])
else:
    st.write("No open faults.")

st.subheader("Exams")
exams = query("""
    select exam_type || ' (' || exam_description || ')' as exam, due_date, planned_date,
        case when is_overdue then 'overdue' else replace(status, '_', ' ') end as status, completed_date
    from int_exams where set_id = ? and is_latest order by exam_type""", set_id)
st.dataframe(exams, hide_index=True, placeholder="–", column_config={
    "exam": "Exam", "status": "Status",
    "due_date": st.column_config.DateColumn("Due", format=DATE),
    "planned_date": st.column_config.DateColumn("Planned", format=DATE),
    "completed_date": st.column_config.DateColumn("Done", format=DATE)})

left, right = st.columns(2)
with left:
    st.subheader("Faults raised per month")
    shown = severity_filter(faults, key="chart_severity")
    month_of = lambda df: df["raised_at"].dt.to_period("M")
    months = pd.period_range(month_of(faults).min(), month_of(faults).max(), freq="M")   # keeps months with no faults
    monthly = month_of(shown).value_counts().reindex(months, fill_value=0).rename("faults")
    monthly = monthly.rename_axis("month").reset_index()
    monthly["month"] = monthly["month"].dt.to_timestamp()
    monthly["name"] = monthly["month"].dt.strftime("%b")
    st.altair_chart(bar_chart(
        monthly, vertical=True, label="faults:Q",
        x=alt.X("name:N", title=None, sort=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("faults:Q", axis=None),
        tooltip=[alt.Tooltip("month:T", title="Month", format="%B %Y"), alt.Tooltip("faults:Q", title="Faults raised")],
    ).properties(height=260))
with right:
    st.subheader("Cleaning scores")
    cleans = query("""
        select finished_at, score, clean_type from int_cleaning
        where set_id = ? and finished_at is not null and score is not null order by finished_at""", set_id)
    clean_type = st.segmented_control("Type of clean", ["all", "routine", "deep"], default="all", format_func=str.capitalize)
    period = [cleans["finished_at"].min().replace(day=1).normalize(), s["as_of"] + pd.Timedelta(days=1)]   # same for every filter
    if clean_type in ("routine", "deep"):
        cleans = cleans[cleans["clean_type"] == clean_type]
    st.altair_chart(
        alt.Chart(cleans).mark_line(color=BLUE, strokeWidth=2, point=alt.OverlayMarkDef(color=BLUE, size=50)).encode(
            x=alt.X("finished_at:T", title=None, scale=alt.Scale(domain=period), axis=alt.Axis(format="%b", tickCount="month")),
            y=alt.Y("score:Q", title="Score out of 10", scale=alt.Scale(domain=[0, 10])),
            tooltip=[alt.Tooltip("finished_at:T", title="Cleaned", format="%d %b %Y"),
                     alt.Tooltip("score:Q", title="Score"), alt.Tooltip("clean_type:N", title="Type")],
        ).properties(height=260))

st.subheader(f"All faults raised in the last {recent_days} days")
recent = faults[faults["raised_at"] >= s["as_of"] - pd.Timedelta(days=recent_days)]
st.dataframe(severity_filter(recent, key="table_severity"), column_config=FAULT_COLUMNS, hide_index=True, placeholder="–",
             height="content", column_order=list(FAULT_COLUMNS))
