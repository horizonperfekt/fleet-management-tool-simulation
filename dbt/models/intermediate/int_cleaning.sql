-- Unified: finished cleans per set, from two channels.
--   1. the contractor's cleaning log (structured, most cleans)
--   2. cleaning reports the intake assistant read, for cleans missing from the log
-- A report matches a log row when it's the same set and finished within 2 hours of it;
-- matched reports add nothing new, so only unmatched ones are kept from channel 2.

with log as (

    select cleaning_ref as ref, set_id, clean_type, finished_at, score, 'cleaning_log' as channel
    from {{ ref('stg_cleaning_log') }}
    where finished_at is not null

),

reports as (

    select report_id as ref, set_id, clean_type, event_at as finished_at, score, 'intake_report' as channel
    from {{ ref('stg_intake_cleaning') }}
    where status = 'completed' and set_id is not null

),

reports_not_in_log as (

    select r.*
    from reports r
    where not exists (
        select 1 from log l
        where l.set_id = r.set_id
          and abs(epoch(l.finished_at) - epoch(r.finished_at)) <= 2 * 3600
    )
    -- a report sent twice: keep one
    qualify row_number() over (partition by set_id, finished_at order by ref) = 1

)

select * from log
union all
select * from reports_not_in_log
