-- Staging: delays the intake assistant found in reports.
-- service_id (e.g. 20260601-T012) when both the date and the train are known.
-- NOT USED by the mart (intake delays are out of scope for v1): only listed in int_intake_records.
-- Fleet delays in the mart come from the delay log (stg_delay_log -> int_delays).

select
    report_id,
    cast(record_no as integer)                              as record_no,
    case when regexp_matches(train_ref, 'T\d{3}') and try_cast(service_date as date) is not null
        then strftime(cast(service_date as date), '%Y%m%d') || '-' || regexp_extract(train_ref, '(T\d{3})', 1)
    end                                                     as service_id,
    try_cast(service_date as date)                          as service_date,
    regexp_extract(departure_time, '(\d{2}:\d{2})', 1)      as departure_time,   -- sometimes given with the date
    nullif(origin, '')                                      as origin,
    nullif(destination, '')                                 as destination,
    nullif(location, '')                                    as location,
    try_cast(minutes as integer)                            as delay_minutes,
    nullif(cause_category, '')                              as cause_category
from {{ source('intake', 'delays') }}
