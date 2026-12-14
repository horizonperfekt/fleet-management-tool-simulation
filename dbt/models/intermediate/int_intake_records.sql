-- Unified: everything the intake assistant filed, one row per record, all types together.
-- Only the columns all types share; the type-specific fields stay in the stg_intake_* models.

with records as (

    select report_id, record_no, 'fault' as record_type, set_id, null as service_id,
           noticed_at as event_at, problem as summary
    from {{ ref('stg_intake_faults') }}

    union all

    select report_id, record_no, 'maintenance_event', set_id, null,
           event_at, job || coalesce(' ' || exam_type, '') || coalesce(' ' || fault_type, '') || ', ' || status
    from {{ ref('stg_intake_maintenance') }}

    union all

    select report_id, record_no, 'delay', null, service_id,
           null, coalesce(cast(delay_minutes as varchar) || ' min', '?') || ' at ' || coalesce(location, '?')
                 || coalesce(' (' || cause_category || ')', '')
    from {{ ref('stg_intake_delays') }}

    union all

    select report_id, record_no, 'cleaning_inspection', set_id, null,
           event_at, clean_type || ' clean, ' || status || coalesce(', ' || score || '/10', '')
    from {{ ref('stg_intake_cleaning') }}

)

select
    records.*,
    reports.submitted_at,
    reports.reporter_role,
    reports.is_unclear,
    reports.clarifying_question
from records
join {{ ref('stg_intake_reports') }} reports using (report_id)
