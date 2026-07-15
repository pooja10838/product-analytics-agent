with users as (
    select user_id, signup_date, signup_week from {{ ref('stg_users') }}
),

first_report as (
    select user_id, min(event_timestamp) as first_report_ts
    from {{ ref('stg_events') }}
    where event_name = 'onboarding_step_completed'
      and onboarding_step = 'first_report'
    group by 1
),

activation as (
    select
        u.user_id,
        u.signup_week,
        case
            when fr.first_report_ts is not null
                and date_diff('day', u.signup_date, fr.first_report_ts) <= 7
            then 1 else 0
        end as is_activated
    from users u
    left join first_report fr on u.user_id = fr.user_id
)

select
    signup_week,
    count(*) as cohort_size,
    sum(is_activated) as activated_users,
    round(sum(is_activated) * 100.0 / count(*), 1) as activation_rate_pct
from activation
group by 1
order by 1
