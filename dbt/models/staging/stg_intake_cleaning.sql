-- Staging: cleaning inspections the intake assistant extracted from reports.
-- The set is still as the reporter wrote it ('set 107', 'unit 107'); the same
-- macro as for the exports turns it into 'S107'.

select
    report_id,
    cast(record_no as integer)                              as record_no,
    {{ normalize_set_id('set_ref') }}                       as set_id,
    clean_type,
    status,
    try_strptime(nullif("at", ''), '%Y-%m-%d %H:%M')        as event_at,
    try_cast(score as integer)                              as score
from {{ source('intake', 'cleaning_inspections') }}
