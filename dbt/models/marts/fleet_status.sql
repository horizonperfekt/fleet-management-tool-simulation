-- Mart: one row per set, the status as of the as_of day.
-- Everything here is counted from the unified tables, so each number can be
-- traced back to source rows.

{% set as_of = "cast('" ~ var('as_of') ~ "' as date)" %}
{% set recent_start = as_of ~ " - interval (" ~ var('recent_days') ~ ") day" %}

with fleet as (

    select * from {{ ref('stg_fleet_register') }}

),

faults as (

    select
        set_id,
        count(*) filter (where status in ('open', 'in_repair'))                          as open_faults,
        count(*) filter (where status in ('open', 'in_repair') and severity = 3)         as open_severe_faults,
        count(*) filter (where status in ('open', 'in_repair') and breakdown_critical)   as open_breakdown_critical_faults,
        count(*) filter (where status in ('open', 'in_repair') and fault_type is null)   as open_faults_untyped,
        count(*) filter (where raised_at >= {{ recent_start }})             as faults_recent,
        count(*) filter (where raised_at >= {{ recent_start }} and is_possible_repeat)
                                                                            as possible_repeats_recent,
        max(raised_at)                                                      as last_fault_at
    from {{ ref('int_faults') }}
    group by set_id

),

exams as (

    select
        set_id,
        count(*) filter (where is_overdue)                                  as overdue_exams,
        -- next exam: earliest due among the latest task of each type not yet completed.
        -- Null when every type's latest task is done and the next one isn't raised yet.
        min(due_date) filter (where is_latest and status != 'completed')    as next_exam_due,
        arg_min(exam_type, due_date) filter (where is_latest and status != 'completed')
                                                                            as next_exam_type
    from {{ ref('int_exams') }}
    group by set_id

),

delays as (

    select
        set_id,
        count(*) filter (where sched_departure >= {{ recent_start }})               as fault_delays_recent,
        cast(coalesce(sum(delay_minutes) filter (where sched_departure >= {{ recent_start }}), 0) as integer)
                                                                                    as fault_delay_minutes_recent
    from {{ ref('int_delays') }}
    where is_fleet_fault and set_id is not null
    group by set_id

),

cleaning as (

    -- latest finished clean per set, up to the end of the as_of day
    select
        set_id,
        arg_max(score, finished_at)                                         as latest_cleaning_score,
        arg_max(clean_type, finished_at)                                    as latest_cleaning_type,
        max(finished_at)                                                    as last_cleaned_at
    from {{ ref('int_cleaning') }}
    where set_id is not null
      and finished_at < {{ as_of }} + interval 1 day
    group by set_id

)

select
    fleet.set_id,
    fleet.n_coaches,
    fleet.is_spare,
    coalesce(faults.open_faults, 0)                     as open_faults,
    coalesce(faults.open_severe_faults, 0)              as open_severe_faults,
    coalesce(faults.open_breakdown_critical_faults, 0)  as open_breakdown_critical_faults,
    coalesce(faults.open_faults_untyped, 0)             as open_faults_untyped,
    coalesce(faults.faults_recent, 0)                   as faults_recent,
    coalesce(faults.possible_repeats_recent, 0)         as possible_repeats_recent,
    faults.last_fault_at,
    coalesce(exams.overdue_exams, 0)                    as overdue_exams,
    exams.next_exam_type,
    exams.next_exam_due,
    cleaning.latest_cleaning_score,
    cleaning.latest_cleaning_type,
    cleaning.last_cleaned_at,
    coalesce(delays.fault_delays_recent, 0)             as fault_delays_recent,
    coalesce(delays.fault_delay_minutes_recent, 0)      as fault_delay_minutes_recent,
    {{ as_of }}                                         as as_of
from fleet
left join faults using (set_id)
left join exams using (set_id)
left join delays using (set_id)
left join cleaning using (set_id)
order by fleet.set_id
