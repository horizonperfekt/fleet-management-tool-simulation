-- Staging: exam and repair events the intake assistant found in reports.

select
    report_id,
    cast(record_no as integer)                              as record_no,
    {{ normalize_set_id('set_ref') }}                       as set_id,
    job,
    nullif(exam_type, '')                                   as exam_type,
    nullif(fault_type, '')                                  as fault_type,
    {{ coach_position_from_text('coach_ref') }}             as coach_position,
    status,
    try_strptime(nullif("at", ''), '%Y-%m-%d %H:%M')        as event_at
from {{ source('intake', 'maintenance_events') }}
