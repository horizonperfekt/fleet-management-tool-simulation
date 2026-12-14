-- Staging: faults the intake assistant found in reports. Set and coach as written -> ids.

select
    report_id,
    cast(record_no as integer)                              as record_no,
    {{ normalize_set_id('set_ref') }}                       as set_id,
    {{ coach_position_from_text('coach_ref') }}             as coach_position,
    {{ coach_id(normalize_set_id('set_ref'), coach_position_from_text('coach_ref')) }}
                                                            as coach_id,
    coach_ref,
    nullif(fault_type, '')                                  as fault_type,
    problem,
    try_strptime(nullif(noticed_at, ''), '%Y-%m-%d %H:%M')  as noticed_at
from {{ source('intake', 'faults') }}
