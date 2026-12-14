{#
  Macros: reusable bits of SQL. Each source writes set ids its own way
  ('101', 'TS-101', 'Set 101', 'unit 101'); the warehouse uses one form: 'S101'.
  Anything without a 3-digit set number becomes null, so it shows up in the
  unmatched-record checks instead of silently joining to nothing.
#}

{% macro normalize_set_id(column) -%}
    case
        when regexp_matches({{ column }}, '\d{3}')
        then 'S' || regexp_extract({{ column }}, '(\d{3})', 1)
    end
{%- endmacro %}


{% macro coach_id(set_id, position) -%}
    {#- 'S101' + 3 -> 'S101-C03' -#}
    case when {{ position }} is not null
        then {{ set_id }} || '-C' || lpad(cast({{ position }} as varchar), 2, '0')
    end
{%- endmacro %}


{% macro coach_position_from_text(column) -%}
    {#- 'coach 7', 'C7', 'car 07' -> 7; 'the cafe' -> null (no number to read) -#}
    try_cast(regexp_extract({{ column }}, '(\d{1,2})', 1) as integer)
{%- endmacro %}
