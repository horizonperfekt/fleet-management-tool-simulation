{# "2 overdue exams" / "1 overdue exam", or null when there are none (concat_ws skips nulls).
   With a repeats column: "2 open minor faults (1 repeating)". #}
{% macro count_text(column, singular, repeats=none) -%}
    case when {{ column }} > 0
        then {{ column }} || ' {{ singular }}' || case when {{ column }} > 1 then 's' else '' end
        {%- if repeats %} || case when {{ repeats }} > 0 then ' (' || {{ repeats }} || ' repeating)' else '' end {%- endif %}
    end
{%- endmacro %}
