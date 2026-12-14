TABLE: service
COLUMN: (key: service_id + set_id)
- service_id
- service_date
- train_service
- set_id (FK -> trainset; the set that actually ran)
- planned_set_id (FK -> trainset; the set the timetable assigned, differs when a spare covers)
- origin
- destination
- sched_departure
- sched_arrival
- actual_departure
- actual_arrival
- cancelled
- cancel_reason (operational/ maintenance)
- distance_km

TABLE: trainset
COLUMN:
- set_id (PK)
- reliability_factor (hidden)
- n_coaches
- start_mileage_km (odometer at simulation start)
- is_spare (not in the timetable; covers sets in planned maintenance)

TABLE: coaches
COLUMN: 
- coach_id (PK)
- set_id (FK -> trainset)
- position
- type

TABLE: maintenance_event
COLUMN:
- set_id (FK -> trainset)
- record_id (PK)
- exam_id (FK -> exam_schedule)
- defect_id (FK -> defects)
- start_date
- end_date (empty unless completed)
- execution_status (in progress/ cancelled/ completed)
- type (exam/ repair)

TABLE: exam_schedule
COLUMN:
- set_id (FK -> trainset)
- exam_id (PK)
- task_raised_date
- due_date
- planned_date
- campaign_category (routine/ comfort/ security)
- is_critical
- exam_type (FK -> exam_types)

TABLE: defects
- set_id (FK -> trainset)
- coach_id (FK -> coaches; empty for whole-set faults)
- defect_id (PK)
- raised_date
- previous_maintenance_id (FK -> maintenance_event)
- severity_score
- breakdown_critical
- fault_type (FK -> fault_types)

TABLE: cleaning_inspection
COLUMN:
- inspection_id (PK)
- last_service_id (FK -> service)
- next_service_id (FK -> service)
- date_started
- date_completed (empty if not finished at as_of)
- set_id (FK -> trainset)
- type (routine/ deep)
- score

TABLE: delays
COLUMN: (key = service_id + location)
- service_id (FK -> service)
- location
- minutes
- cause_category (operations/ infrastructure/ fleet faults/ external)
- caused_by_defect_id (FK -> defects; filled for fleet faults only)

TABLE: complaints
COLUMN:
- complaint_id (PK)
- service_id (FK -> service)
- coach_id (FK -> coaches; empty if the passenger didn't name one)
- submitted_at
- topic
- caused_by_defect_id (FK -> defects)

REFERENCE TABLES (seeds/*.csv)

TABLE: fault_types
COLUMN:
- fault_type (PK)
- system
- description
- category (comfort/ mechanical/ safety)
- default_severity (1-3, 3 = most severe)
- breakdown_critical
- coach_level (true = in a coach, false = whole set, defects.coach_id empty)
- passenger_visible (generator: can cause complaints)
- delay_risk (generator: chance a fault causes a delay, 0-1)
- frequency_weight (generator: how common, relative)
- allowed_coach_types (generator: e.g. cafe or driving only; empty = any coach)

TABLE: exam_types
COLUMN:
- exam_type (PK)
- description
- interval_days
- interval_km (due at whichever of days/km comes first)
- tolerance_days (grace period before overdue)
- duration_hours