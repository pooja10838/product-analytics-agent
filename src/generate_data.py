"""
Synthetic SaaS product-analytics event generator.

Simulates a realistic product lifecycle:
  signup -> onboarding funnel -> ongoing feature usage (with retention decay)
  -> optional plan upgrade -> optional churn

Crucially, it injects a KNOWN, CONFIGURABLE anomaly (a feature usage drop for a
specific cohort starting on a specific date). This is the ground truth used to
prove the agent actually catches real signals later, rather than just
producing plausible-sounding text.

Output: two CSVs in ./data/  ->  users.csv, events.csv
"""

import csv
import random
import uuid
from datetime import datetime, timedelta

from faker import Faker

fake = Faker()
random.seed(42)
Faker.seed(42)

# ---------------------------------------------------------------------------
# Config — tweak these to change the shape of the simulated product
# ---------------------------------------------------------------------------
NUM_USERS = 4000
SIM_START = datetime(2026, 1, 1)
SIM_END = datetime(2026, 7, 1)
PLANS = ["free", "pro", "team"]
PLAN_WEIGHTS = [0.7, 0.22, 0.08]
CHANNELS = ["organic", "paid_search", "referral", "content", "social"]
FEATURES = ["dashboard", "export", "collaborate", "automation", "integrations"]
FEATURE_BASE_WEIGHTS = {  # relative popularity when a user is active
    "dashboard": 0.35,
    "export": 0.20,
    "collaborate": 0.20,
    "automation": 0.15,
    "integrations": 0.10,
}
ONBOARDING_STEPS = ["connect_data", "invite_team", "first_report"]
ONBOARDING_DROPOFF = [0.85, 0.55, 0.35]  # cumulative completion prob per step

# --- THE INJECTED ANOMALY -------------------------------------------------
# Users who signed up on/after ANOMALY_COHORT_START see a collapse in
# "collaborate" feature usage starting on ANOMALY_TRIGGER_DATE onward.
# This mimics a real incident: a release broke a feature for a subset of
# cohorts, and it's not visible in the aggregate top-line numbers.
ANOMALY_COHORT_START = datetime(2026, 5, 1)
ANOMALY_TRIGGER_DATE = datetime(2026, 6, 15)
ANOMALY_FEATURE = "collaborate"
ANOMALY_MULTIPLIER = 0.15  # usage probability multiplied by this (an 85% drop)


def daterange_days(start, end):
    days = (end - start).days
    for i in range(days):
        yield start + timedelta(days=i)


def retention_prob(days_since_signup: int, plan: str) -> float:
    """Probability a user is active on a given day post-signup.
    Paid plans retain better; all plans decay roughly log-shaped."""
    base = 0.9 / (1 + days_since_signup * 0.12)
    plan_boost = {"free": 1.0, "pro": 1.35, "team": 1.5}[plan]
    return min(0.95, base * plan_boost)


def pick_feature(user_signup_date: datetime, event_date: datetime) -> str:
    weights = dict(FEATURE_BASE_WEIGHTS)
    if (
        user_signup_date >= ANOMALY_COHORT_START
        and event_date >= ANOMALY_TRIGGER_DATE
    ):
        weights[ANOMALY_FEATURE] *= ANOMALY_MULTIPLIER
    features, w = zip(*weights.items())
    return random.choices(features, weights=w, k=1)[0]


def main():
    users = []
    events = []

    for _ in range(NUM_USERS):
        user_id = str(uuid.uuid4())
        signup_offset = random.randint(0, (SIM_END - SIM_START).days - 1)
        signup_date = SIM_START + timedelta(days=signup_offset)
        plan = random.choices(PLANS, weights=PLAN_WEIGHTS, k=1)[0]
        channel = random.choice(CHANNELS)
        country = fake.country()

        users.append(
            {
                "user_id": user_id,
                "signup_date": signup_date.date().isoformat(),
                "plan": plan,
                "acquisition_channel": channel,
                "country": country,
            }
        )

        events.append(
            {
                "event_id": str(uuid.uuid4()),
                "user_id": user_id,
                "event_name": "signup",
                "event_timestamp": signup_date.isoformat(),
                "properties": f'{{"plan": "{plan}", "channel": "{channel}"}}',
            }
        )

        # onboarding funnel (each step gated on completing the previous one)
        step_time = signup_date
        for step, complete_prob in zip(ONBOARDING_STEPS, ONBOARDING_DROPOFF):
            if random.random() < complete_prob:
                step_time = step_time + timedelta(hours=random.randint(1, 48))
                events.append(
                    {
                        "event_id": str(uuid.uuid4()),
                        "user_id": user_id,
                        "event_name": "onboarding_step_completed",
                        "event_timestamp": step_time.isoformat(),
                        "properties": f'{{"step": "{step}"}}',
                    }
                )
            else:
                break

        # ongoing feature usage with retention decay, for up to 60 days
        # post-signup or until SIM_END, whichever is first
        max_day = min(60, (SIM_END - signup_date).days)
        for day_offset in range(max_day):
            event_date = signup_date + timedelta(days=day_offset)
            if random.random() < retention_prob(day_offset, plan):
                num_actions = random.randint(1, 4)
                for _ in range(num_actions):
                    feature = pick_feature(signup_date, event_date)
                    ts = event_date + timedelta(
                        hours=random.randint(8, 22), minutes=random.randint(0, 59)
                    )
                    events.append(
                        {
                            "event_id": str(uuid.uuid4()),
                            "user_id": user_id,
                            "event_name": "feature_used",
                            "event_timestamp": ts.isoformat(),
                            "properties": f'{{"feature": "{feature}"}}',
                        }
                    )

        # plan upgrade for a slice of free users
        if plan == "free" and random.random() < 0.08:
            upgrade_day = signup_date + timedelta(days=random.randint(5, 45))
            if upgrade_day < SIM_END:
                events.append(
                    {
                        "event_id": str(uuid.uuid4()),
                        "user_id": user_id,
                        "event_name": "subscription_started",
                        "event_timestamp": upgrade_day.isoformat(),
                        "properties": '{"plan": "pro"}',
                    }
                )

        # churn (cancellation) for a slice of paid users
        if plan in ("pro", "team") and random.random() < 0.05:
            churn_day = signup_date + timedelta(days=random.randint(20, 55))
            if churn_day < SIM_END:
                events.append(
                    {
                        "event_id": str(uuid.uuid4()),
                        "user_id": user_id,
                        "event_name": "subscription_cancelled",
                        "event_timestamp": churn_day.isoformat(),
                        "properties": "{}",
                    }
                )

    events.sort(key=lambda e: e["event_timestamp"])

    with open("data/users.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=users[0].keys())
        writer.writeheader()
        writer.writerows(users)

    with open("data/events.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=events[0].keys())
        writer.writeheader()
        writer.writerows(events)

    print(f"Generated {len(users)} users and {len(events)} events.")
    print(
        f"Injected anomaly: '{ANOMALY_FEATURE}' usage drops ~"
        f"{int((1 - ANOMALY_MULTIPLIER) * 100)}% for the "
        f"{ANOMALY_COHORT_START.date()}+ cohort, from {ANOMALY_TRIGGER_DATE.date()} onward."
    )


if __name__ == "__main__":
    main()
