with funnel_events as (
    select user_id, onboarding_step
    from {{ ref('stg_events') }}
    where event_name = 'onboarding_step_completed'
),

users as (
    select user_id, signup_week from {{ ref('stg_users') }}
),

step_flags as (
    select
        u.user_id,
        u.signup_week,
        max(case when f.onboarding_step = 'connect_data' then 1 else 0 end) as completed_connect_data,
        max(case when f.onboarding_step = 'invite_team' then 1 else 0 end) as completed_invite_team,
        max(case when f.onboarding_step = 'first_report' then 1 else 0 end) as completed_first_report
    from users u
    left join funnel_events f on u.user_id = f.user_id
    group by 1, 2
)

select
    signup_week,
    count(*) as cohort_size,
    sum(completed_connect_data) as step1_connect_data,
    sum(completed_invite_team) as step2_invite_team,
    sum(completed_first_report) as step3_first_report,
    round(sum(completed_connect_data) * 100.0 / count(*), 1) as step1_conversion_pct,
    round(sum(completed_invite_team) * 100.0 / nullif(sum(completed_connect_data), 0), 1) as step2_conversion_pct,
    round(sum(completed_first_report) * 100.0 / nullif(sum(completed_invite_team), 0), 1) as step3_conversion_pct
from step_flags
group by 1
order by 1
