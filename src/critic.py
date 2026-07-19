"""
Critic agent — the "second agent reviews the first" pattern.

Two layers of checking, deliberately in this order:
1. Cheap, deterministic, free checks first (no LLM call) — catches the most
   common and most damaging failure mode (a number in the answer that
   doesn't trace back to any tool result) without spending any inference.
2. An LLM adversarial pass only after that, for the harder-to-automate
   judgment calls (causal overreach, unstated caveats).

This ordering matters: a portfolio project that runs an expensive LLM call
to catch a bug a regex could have caught for free is a worse design, not a
more impressive one.
"""

import json
import os
import re
import time

import requests

API_URL = os.environ.get("LLM_API_BASE", "https://api.groq.com/openai/v1/chat/completions")
API_KEY = os.environ.get("LLM_API_KEY", os.environ.get("GROQ_API_KEY", ""))
MODEL = os.environ.get("LLM_MODEL", "llama-3.1-8b-instant")

SAMPLE_SIZE_FIELDS = ("active_users", "cohort_size", "feature_users", "activated_users")
SAMPLE_SIZE_WARN_THRESHOLD = 30

CRITIC_SYSTEM_PROMPT = """You are a skeptical reviewer of a product-analytics AI agent's answer.
You will be given the original question, the raw tool results the agent retrieved
(ground truth), and the agent's final answer.

Check specifically for:
1. Causal overreach — does the answer claim WHY something happened (e.g. blames
   a specific cause) when the data only shows WHAT happened (a correlation or a
   drop), without evidence ruling out other explanations?
2. Unstated confounds — cohort size, seasonality, or other segments that could
   explain the pattern, which the answer doesn't mention.
3. Overgeneralization — does the answer describe a cohort-specific or
   time-bound finding as if it applies more broadly than the data supports?

Respond ONLY with valid JSON, no other text, in this exact shape:
{"pass": true or false, "reasons": ["short reason 1", "short reason 2"]}
If there are no issues, return {"pass": true, "reasons": []}.
"""


def _extract_numbers(text: str) -> set[str]:
    """Pulls out standalone numeric tokens (ints/floats), ignoring short
    integers like '7' (likely a day count / rule, not a data point) to
    reduce false positives.

    KNOWN LIMITATION (documented rather than silently ignored): this will
    also flag date components as if they were data values — e.g. "June 29"
    produces a false positive on '29'. A regex can't distinguish a date from
    a metric. A more robust version would extract structured claims (metric
    name + value + entity) instead of bare numbers. Kept simple here
    deliberately; worth calling out as a real limitation, not overselling
    this as bulletproof hallucination detection.
    """
    raw = re.findall(r"\d+\.\d+|\d{2,}", text)
    return set(raw)


def _flatten_trace_numbers(trace: list[dict]) -> set[str]:
    numbers = set()
    for step in trace:
        result = step.get("result")
        if isinstance(result, list):
            for row in result:
                if isinstance(row, dict):
                    for v in row.values():
                        if isinstance(v, (int, float)):
                            numbers.add(str(v))
                            numbers.add(str(round(v)))
    return numbers


def _deterministic_checks(answer: str, trace: list[dict]) -> list[str]:
    reasons = []

    answer_numbers = _extract_numbers(answer)
    trace_numbers = _flatten_trace_numbers(trace)
    ungrounded = [n for n in answer_numbers if n not in trace_numbers]
    if ungrounded:
        reasons.append(
            f"Answer contains number(s) not found in any tool result retrieved: {sorted(ungrounded)}"
        )

    for step in trace:
        result = step.get("result")
        if isinstance(result, list):
            for row in result:
                if isinstance(row, dict):
                    for field in SAMPLE_SIZE_FIELDS:
                        val = row.get(field)
                        if isinstance(val, (int, float)) and 0 < val < SAMPLE_SIZE_WARN_THRESHOLD:
                            reasons.append(
                                f"Small sample size warning: {field}={val} in a row from {step['tool']} "
                                f"(threshold {SAMPLE_SIZE_WARN_THRESHOLD}) — conclusions from this row may not be reliable"
                            )

    return reasons


def _llm_check(question: str, answer: str, trace: list[dict], max_retries: int = 2) -> list[str]:
    prompt = (
        f"QUESTION:\n{question}\n\n"
        f"TOOL RESULTS (ground truth):\n{json.dumps(trace, default=str)[:6000]}\n\n"
        f"AGENT'S ANSWER:\n{answer}"
    )
    headers = {"Content-Type": "application/json"}
    if API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"

    for attempt in range(max_retries + 1):
        try:
            resp = requests.post(
                API_URL,
                headers=headers,
                json={
                    "model": MODEL,
                    "messages": [
                        {"role": "system", "content": CRITIC_SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.0,
                },
                timeout=60,
            )
            if resp.status_code == 429 and attempt < max_retries:
                wait_seconds = int(resp.headers.get("Retry-After", 2 ** (attempt + 1)))
                print(f"  (critic rate limited — waiting {wait_seconds}s before retry)")
                time.sleep(wait_seconds)
                continue
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            if not parsed.get("pass", True):
                return parsed.get("reasons", [])
            return []
        except Exception as e:
            return [f"(critic LLM check failed to run: {e})"]
    return ["(critic LLM check failed: exhausted retries after repeated rate limiting)"]


def review(question: str, answer: str, trace: list[dict]) -> dict:
    reasons = _deterministic_checks(answer, trace)
    reasons += _llm_check(question, answer, trace)
    return {"pass": len(reasons) == 0, "reasons": reasons}
