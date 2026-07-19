"""
Tool layer for the analytics agent.

DESIGN RULE (do not violate this when extending): every function here reads
ONLY from the fct_* tables built by dbt (models/marts/metrics/). Never query
raw_events, raw_users, or stg_* directly. This is what stops the agent from
computing a metric a different, inconsistent way than its documented
definition in dbt_project/models/marts/metrics/schema.yml.
"""

import json
import os

import duckdb

# Resolve relative to this file's location, not the current working
# directory — this is what broke last time: running `python3 agent.py`
# from inside src/ made the old relative path look for src/data/... instead
# of the actual data/ folder at repo root.
_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(_SRC_DIR, "..", "data", "product_analytics.duckdb")


MAX_ROWS = 75  # payload-size guardrail — lowered from 200 after empirical
               # evidence that even a few results near the old cap,
               # accumulated across iterations, could still hit Groq's
               # request size limit. A single cohort's full weekly trend is
               # only ~26 rows, so 75 comfortably covers real single-query use.


def _query(sql: str, params: list | None = None) -> list[dict]:
    con = duckdb.connect(DB_PATH, read_only=True)
    try:
        df = con.execute(sql, params or []).fetchdf()
        total_rows = len(df)
        rows = json.loads(df.head(MAX_ROWS).to_json(orient="records", date_format="iso"))
        if total_rows > MAX_ROWS:
            rows.append(
                {
                    "_notice": (
                        f"Only showing {MAX_ROWS} of {total_rows} matching rows. "
                        "Narrow your filters (e.g. specify a feature or a signup_week_start) "
                        "for a complete view instead of assuming these rows are all of it."
                    )
                }
            )
        return rows
    finally:
        con.close()


def get_dataset_date_range() -> dict:
    """Returns the actual min/max signup and activity weeks in the dataset.
    Call this before answering any question involving a relative time
    reference (e.g. 'the May cohort', 'last month') — do not assume a year."""
    con = duckdb.connect(DB_PATH, read_only=True)
    try:
        row = con.execute(
            """
            select
                min(signup_week) as min_signup_week,
                max(signup_week) as max_signup_week,
                min(activity_week) as min_activity_week,
                max(activity_week) as max_activity_week
            from fct_feature_adoption
            """
        ).fetchdf()
        return json.loads(row.to_json(orient="records", date_format="iso"))[0]
    finally:
        con.close()


def list_available_metrics() -> list[dict]:
    """Returns what metrics exist and what each one means, so the agent
    knows its own vocabulary before querying anything."""
    return [
        {
            "table": "fct_onboarding_funnel",
            "grain": "one row per signup_week",
            "description": "Onboarding funnel conversion: connect_data -> invite_team -> first_report",
        },
        {
            "table": "fct_weekly_retention",
            "grain": "one row per (signup_week, weeks_since_signup)",
            "description": "Cohort retention curve — % of a signup cohort still active N weeks after signup",
        },
        {
            "table": "fct_feature_adoption",
            "grain": "one row per (signup_week, activity_week, feature)",
            "description": "Feature adoption rate, sliced by BOTH signup cohort and calendar week — the only view that can reveal a cohort-specific, time-bound regression",
        },
        {
            "table": "fct_activation",
            "grain": "one row per signup_week",
            "description": "Activation rate — % of a cohort completing 'first_report' onboarding step within 7 days of signup",
        },
    ]


def get_feature_adoption(feature: str | None = None, signup_week_start: str | None = None) -> list[dict]:
    """Feature adoption rate by cohort and activity week.
    feature: filter to one feature name (e.g. 'collaborate'), or omit for all.
    signup_week_start: only cohorts signing up on/after this date (YYYY-MM-DD).
    """
    sql = "select * from fct_feature_adoption where 1=1"
    params = []
    if feature:
        sql += " and feature = ?"
        params.append(feature)
    if signup_week_start:
        sql += " and signup_week >= ?"
        params.append(signup_week_start)
    sql += " order by signup_week, activity_week"
    return _query(sql, params)


def get_retention(signup_week: str | None = None) -> list[dict]:
    """Weekly cohort retention curve.
    signup_week: filter to one cohort (YYYY-MM-DD), or omit for all cohorts.
    """
    sql = "select * from fct_weekly_retention where 1=1"
    params = []
    if signup_week:
        sql += " and signup_week = ?"
        params.append(signup_week)
    sql += " order by signup_week, weeks_since_signup"
    return _query(sql, params)


def get_onboarding_funnel(signup_week: str | None = None) -> list[dict]:
    """Onboarding funnel conversion by cohort.
    signup_week: filter to one cohort (YYYY-MM-DD), or omit for all cohorts.
    """
    sql = "select * from fct_onboarding_funnel where 1=1"
    params = []
    if signup_week:
        sql += " and signup_week = ?"
        params.append(signup_week)
    sql += " order by signup_week"
    return _query(sql, params)


def get_activation(signup_week: str | None = None) -> list[dict]:
    """Activation rate by cohort.
    signup_week: filter to one cohort (YYYY-MM-DD), or omit for all cohorts.
    """
    sql = "select * from fct_activation where 1=1"
    params = []
    if signup_week:
        sql += " and signup_week = ?"
        params.append(signup_week)
    sql += " order by signup_week"
    return _query(sql, params)


# ---------------------------------------------------------------------------
# Tool schemas — OpenAI-compatible function-calling format (Ollama supports
# this same schema for tool-calling-capable models like Qwen3).
# ---------------------------------------------------------------------------
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_available_metrics",
            "description": "List every metric table available to query, with its grain and definition. Call this first if unsure what data exists.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_feature_adoption",
            "description": "Get feature adoption rate by signup cohort and activity week. Use this to investigate feature-usage regressions or trends.",
            "parameters": {
                "type": "object",
                "properties": {
                    "feature": {"type": "string", "description": "e.g. 'collaborate', 'dashboard', 'export', 'automation', 'integrations'"},
                    "signup_week_start": {"type": "string", "description": "YYYY-MM-DD, only cohorts from this date onward"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_retention",
            "description": "Get weekly cohort retention curve (% of a cohort still active N weeks after signup).",
            "parameters": {
                "type": "object",
                "properties": {
                    "signup_week": {"type": "string", "description": "YYYY-MM-DD, filter to one cohort"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_onboarding_funnel",
            "description": "Get onboarding funnel conversion rates (connect_data -> invite_team -> first_report) by cohort.",
            "parameters": {
                "type": "object",
                "properties": {
                    "signup_week": {"type": "string", "description": "YYYY-MM-DD, filter to one cohort"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_activation",
            "description": "Get activation rate (completed first_report within 7 days of signup) by cohort.",
            "parameters": {
                "type": "object",
                "properties": {
                    "signup_week": {"type": "string", "description": "YYYY-MM-DD, filter to one cohort"},
                },
                "required": [],
            },
        },
    },
]

_DISPATCH = {
    "list_available_metrics": lambda **kwargs: list_available_metrics(),
    "get_feature_adoption": lambda **kwargs: get_feature_adoption(**kwargs),
    "get_retention": lambda **kwargs: get_retention(**kwargs),
    "get_onboarding_funnel": lambda **kwargs: get_onboarding_funnel(**kwargs),
    "get_activation": lambda **kwargs: get_activation(**kwargs),
}


def call_tool(name: str, arguments: dict) -> list[dict]:
    """Executes a tool by name with the given arguments (already-parsed dict).
    Raises KeyError if the model hallucinates a tool name that doesn't exist —
    intentionally not silently swallowed, the agent loop should see the error."""
    if name not in _DISPATCH:
        raise KeyError(f"Unknown tool: {name}")
    return _DISPATCH[name](**arguments)
