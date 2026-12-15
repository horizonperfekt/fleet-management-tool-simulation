-- Mart: one row per set, the status as of the as_of day.
-- Everything here is counted from the unified tables, so each number can be
-- traced back to source rows.
-- The daily priority list is the last part: a score out of 100 (points per problem in
-- dbt_project.yml), a rank, and the reason in words. Order by priority_rank.

{% set as_of = "cast('" ~ var('as_of') ~ "' as date)" %}
{% set points = var('priority_points') %}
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

open_levels as (

    -- for the priority score: each open fault counts once, at its most urgent level
    select
        set_id,
        count(*) filter (where level = 'critical')                    as critical_open,
        count(*) filter (where level = 'critical' and is_possible_repeat)  as critical_repeating,
        count(*) filter (where level = 'severe')                    as severe_open,
        count(*) filter (where level = 'severe' and is_possible_repeat)  as severe_repeating,
        count(*) filter (where level = 'medium')                    as medium_open,
        count(*) filter (where level = 'medium' and is_possible_repeat)  as medium_repeating,
        count(*) filter (where level = 'minor')                    as minor_open,
        count(*) filter (where level = 'minor' and is_possible_repeat)  as minor_repeating
    from (
        select
            set_id,
            is_possible_repeat,
            case
                when breakdown_critical then 'critical'
                when severity = 3 then 'severe'
                when severity = 2 then 'medium'
                else 'minor'
            end                                                             as level
        from {{ ref('int_faults') }}
        where status in ('open', 'in_repair')
    )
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

),

next_services as (

    -- first planned train after the as_of day; spares have none until they cover for a set
    select
        set_id,
        min(sched_departure)                                                as next_service_at,
        arg_min(train_service || ' ' || origin || ' to ' || destination, sched_departure)
                                                                            as next_service
    from {{ ref('stg_unit_allocation') }}
    where is_planned and sched_departure >= {{ as_of }} + interval 1 day
    group by set_id

),

status as (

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
        next_services.next_service_at,
        next_services.next_service,
        {{ as_of }}                                         as as_of,
        coalesce(open_levels.critical_open, 0) as critical_open,
        coalesce(open_levels.critical_repeating, 0) as critical_repeating,
        coalesce(open_levels.severe_open, 0) as severe_open,
        coalesce(open_levels.severe_repeating, 0) as severe_repeating,
        coalesce(open_levels.medium_open, 0) as medium_open,
        coalesce(open_levels.medium_repeating, 0) as medium_repeating,
        coalesce(open_levels.minor_open, 0) as minor_open,
        coalesce(open_levels.minor_repeating, 0) as minor_repeating,
        coalesce(cleaning.latest_cleaning_score <= {{ var('low_cleaning_score') }}, false)
                                                            as is_low_cleaning
    from fleet
    left join faults using (set_id)
    left join open_levels using (set_id)
    left join exams using (set_id)
    left join cleaning using (set_id)
    left join next_services using (set_id)

),

scored as (

    select
        *,
        -- each kind of problem adds points up to its maximum
        cast(round(
            least((critical_open + critical_repeating * {{ points.repeat_extra }}) * {{ points.critical_fault.each }}, {{ points.critical_fault.max }})
            + least(overdue_exams * {{ points.overdue_exam.each }}, {{ points.overdue_exam.max }})
            + least((severe_open + severe_repeating * {{ points.repeat_extra }}) * {{ points.severe_fault.each }}, {{ points.severe_fault.max }})
            + least((medium_open + medium_repeating * {{ points.repeat_extra }}) * {{ points.medium_fault.each }}
                    + (minor_open + minor_repeating * {{ points.repeat_extra }}) * {{ points.minor_fault.each }}, {{ points.medium_and_minor_max }})
            + is_low_cleaning::integer * {{ points.low_cleaning }}
        ) as integer)                                                       as priority_score,
        coalesce(nullif(concat_ws(', ',
            {{ count_text('critical_open', 'open breakdown-critical fault', 'critical_repeating') }},
            {{ count_text('overdue_exams', 'overdue exam') }},
            {{ count_text('severe_open', 'open severe fault', 'severe_repeating') }},
            {{ count_text('medium_open', 'open medium fault', 'medium_repeating') }},
            {{ count_text('minor_open', 'open minor fault', 'minor_repeating') }},
            case when is_low_cleaning then 'low cleaning score (' || latest_cleaning_score || '/10)' end
        ), ''), 'nothing outstanding')                                      as priority_reason
    from status

)

select
    * exclude (critical_open, critical_repeating, severe_open, severe_repeating, medium_open, medium_repeating, minor_open, minor_repeating,
               is_low_cleaning, as_of),
    rank() over (order by priority_score desc)          as priority_rank,   -- equal scores share a rank
    as_of
from scored
order by set_id
