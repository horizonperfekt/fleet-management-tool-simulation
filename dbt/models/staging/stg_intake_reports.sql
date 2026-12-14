-- Staging: one row per free-text report, with what the intake assistant made of it.

select
    r.report_id,
    cast(r.submitted_at as timestamp)                   as submitted_at,
    r.reporter_role,
    r.text,
    nullif(a.record_types, '')                          as record_types,
    a.unclear = 'True'                                  as is_unclear,
    nullif(a.clarifying_question, '')                   as clarifying_question,
    nullif(a.error, '')                                 as extraction_error
from {{ source('raw', 'intake_reports') }} r
left join {{ source('intake', 'reports') }} a using (report_id)
