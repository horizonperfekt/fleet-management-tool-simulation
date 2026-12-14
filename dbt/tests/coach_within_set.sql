-- A fault's car number must exist on that set (car 1 .. number of cars).
-- Singular test: any rows returned are failures.
select f.fault_ref, f.set_id, f.coach_position, r.n_coaches
from {{ ref('stg_fault_log') }} f
join {{ ref('stg_fleet_register') }} r using (set_id)
where f.coach_position not between 1 and r.n_coaches
