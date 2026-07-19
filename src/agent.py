"""
Product analytics agent — a hand-rolled tool-calling loop, no framework.

Talks to any OpenAI-compatible chat-completions endpoint (Groq's free tier
by default; a local Ollama model if you set the env vars below). Deliberately
not using LangChain/LangGraph: this is a single loop with a handful of tools,
which is exactly the shape PostHog's own team found outperforms
graph-orchestrated multi-agent setups for this kind of free-form investigation.

Default setup (Groq free tier, no local hardware needed):
    export GROQ_API_KEY="your-key-here"

Alternative setup (local Ollama, if your hardware can run it well):
    export LLM_API_BASE="http://localhost:11434/v1/chat/completions"
    export LLM_API_KEY=""
    export LLM_MODEL="qwen3:4b"

Then:
    python src/agent.py "why did collaborate feature adoption drop for the May cohort?"
or with no argument for an interactive prompt.
"""

import json
import os
import sys
import time

import requests

import critic
import tools

# Defaults to Groq's free tier (no local hardware needed). If you ever run
# this on a machine that can handle local inference, set:
#   export LLM_API_BASE="http://localhost:11434/v1/chat/completions"
#   export LLM_API_KEY=""
#   export LLM_MODEL="qwen3:4b"
# and it works unchanged — the two APIs speak the same schema.
API_URL = os.environ.get("LLM_API_BASE", "https://api.groq.com/openai/v1/chat/completions")
API_KEY = os.environ.get("LLM_API_KEY", os.environ.get("GROQ_API_KEY", ""))
MODEL = os.environ.get("LLM_MODEL", "llama-3.1-8b-instant")
MAX_TOOL_ITERATIONS = 8


def _build_system_prompt() -> str:
    date_range = tools.get_dataset_date_range()
    return f"""You are a product analytics agent. You investigate questions about
product metrics by calling the tools available to you — you do not have any
knowledge of this product's actual numbers except through those tools.

FACT: this dataset's signup and activity weeks range from
{date_range['min_signup_week'][:10]} to {date_range['max_signup_week'][:10]}.
If a question references a month without a year (e.g. "the May cohort"),
use the year that actually falls in this range — do not guess a different
year, and do not call a tool to look this range up again, you already have it.

Rules you must follow:
1. Never state a specific number (a rate, a count, a percentage) unless it came
   directly from a tool result in this conversation. If you don't have the
   number, call a tool to get it.
2. When investigating an anomaly or a drop, narrow down systematically: check
   if it's specific to a cohort, a feature, or a time window, rather than
   describing it only in aggregate. Call list_available_metrics first if
   you're unsure what's available.
3. When a tool returns multiple rows for the same cohort across different
   activity weeks, review the FULL chronological sequence for that cohort
   before concluding where a change happened. Do not pick two rows that look
   dramatic — trace the whole trend, and state the specific week the pattern
   actually shifts, not just that it shifted somewhere.
4. Do not call the same tool multiple times with only a slightly different
   date filter to "scan" for data (e.g. calling get_feature_adoption with
   signup_week_start of Jan 1, then Feb 1, then Mar 1, etc.) — a broader date
   range's results already include everything a narrower one would return.
   Make ONE well-chosen call, then reason over its full result, before
   deciding you need another.
5. Always state which table/metric backed each claim you make (e.g. "per
   fct_feature_adoption...").
6. If the tools don't support answering part of the question, say so
   explicitly rather than guessing.
7. If a tool call returns a result containing an "error" key, do not invent
   an unrelated explanation (e.g. do not claim "the database doesn't exist"
   or similar) — state the actual error message you received, or try a
   different, valid set of arguments based on the tool's description.
"""


SYSTEM_PROMPT = _build_system_prompt()


MAX_TOTAL_PAYLOAD_CHARS = 12_000  # cumulative cap across the WHOLE message
                                   # history — per-message caps alone don't
                                   # prevent this: 2-3 medium tool results
                                   # accumulating across iterations can still
                                   # exceed Groq's total request size limit.


def _compact_messages(messages: list[dict]) -> list[dict]:
    """If the full conversation is getting large, replace older tool-result
    messages with a short placeholder — keeps the most recent tool result(s)
    intact (the model needs those to answer), summarizes away older ones
    (already 'seen' and reasoned about in earlier turns)."""
    total_size = sum(len(json.dumps(m, default=str)) for m in messages)
    if total_size <= MAX_TOTAL_PAYLOAD_CHARS:
        return messages

    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    # Keep the most recent tool result intact; summarize everything older
    for i in tool_indices[:-1]:
        if len(messages[i]["content"]) > 200:
            messages[i] = {
                **messages[i],
                "content": json.dumps(
                    {"note": "Earlier result summarized to save space — already reasoned about in a prior step."}
                ),
            }
    return messages


def _post(messages: list[dict], max_retries: int = 3) -> dict:
    headers = {"Content-Type": "application/json"}
    if API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"

    for attempt in range(max_retries + 1):
        resp = requests.post(
            API_URL,
            headers=headers,
            json={
                "model": MODEL,
                "messages": messages,
                "tools": tools.TOOL_SCHEMAS,
                "tool_choice": "auto",
                "temperature": 0.1,
            },
            timeout=60,
        )
        if resp.status_code == 429 and attempt < max_retries:
            wait_seconds = int(resp.headers.get("Retry-After", 2 ** (attempt + 1)))
            print(f"  (rate limited — waiting {wait_seconds}s before retry {attempt + 1}/{max_retries})")
            time.sleep(wait_seconds)
            continue
        resp.raise_for_status()
        return resp.json()


ROW_BUDGET = 400  # cumulative cap across an entire investigation — protects
                  # against exactly what we just saw: 6 overlapping queries
                  # in one turn (each a near-superset of the last) totaling
                  # 670+ rows, which per-call caps alone don't prevent.


def run_agent(question: str, verbose: bool = True) -> tuple[str, list[dict]]:
    """Returns (final_answer, trace) where trace is a list of
    {"tool": name, "arguments": {...}, "result": [...]} — the evidence
    the critic will check the final answer against."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    trace: list[dict] = []
    rows_retrieved_so_far = 0

    for iteration in range(MAX_TOOL_ITERATIONS):
        messages = _compact_messages(messages)
        response = _post(messages)
        message = response["choices"][0]["message"]

        tool_calls = message.get("tool_calls")
        if not tool_calls:
            # No more tool calls -> this is the final answer
            return message.get("content", ""), trace

        # The assistant's tool-call request must go into history before
        # the tool results, per the OpenAI-compatible message format.
        messages.append(message)

        for call in tool_calls:
            fn_name = call["function"]["name"]

            try:
                fn_args = json.loads(call["function"]["arguments"] or "{}")
                if not isinstance(fn_args, dict):
                    fn_args = {}
            except json.JSONDecodeError:
                fn_args = {}

            if rows_retrieved_so_far >= ROW_BUDGET:
                if verbose:
                    print(f"  [iteration {iteration + 1}] skipped: {fn_name}({fn_args}) — row budget exhausted")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(
                            {
                                "note": (
                                    f"Row budget for this investigation ({ROW_BUDGET} rows) is "
                                    "exhausted — you have already retrieved enough data. Stop "
                                    "querying and answer the question using the data already "
                                    "gathered above, or state clearly what you weren't able to "
                                    "determine."
                                )
                            }
                        ),
                    }
                )
                continue

            if verbose:
                print(f"  [iteration {iteration + 1}] tool call: {fn_name}({fn_args})")

            try:
                result = tools.call_tool(fn_name, fn_args)
            except Exception as e:
                result = {"error": str(e)}

            if isinstance(result, list):
                rows_retrieved_so_far += len(result)

            if verbose:
                if isinstance(result, dict) and "error" in result:
                    print(f"    -> ERROR: {result['error']}")
                else:
                    n = len(result) if isinstance(result, list) else 1
                    print(f"    -> got {n} row(s)")

            trace.append({"tool": fn_name, "arguments": fn_args, "result": result})

            tool_content = json.dumps(result, default=str)
            if len(tool_content) > 10_000:
                tool_content = tool_content[:10_000] + '... [truncated: result too large, narrow your query]"}'

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": tool_content,
                }
            )

    return (
        "Stopped after max tool iterations without a final answer — "
        "this usually means the question needs a tool that doesn't exist yet, "
        "or the model is stuck in a loop. Check the trace above.",
        trace,
    )


def _ask_and_check(question: str):
    print(f"Q: {question}\n")
    answer, trace = run_agent(question)
    print(f"\nA: {answer}\n")
    verdict = critic.review(question, answer, trace)
    label = "PASS" if verdict.get("pass") else "FLAGGED"
    print(f"--- critic verdict: {label} ---")
    if verdict.get("reasons"):
        for reason in verdict["reasons"]:
            print(f"  - {reason}")


def main():
    if len(sys.argv) > 1:
        question = " ".join(sys.argv[1:])
        _ask_and_check(question)
    else:
        print("Product analytics agent — interactive mode. Ctrl+C to exit.\n")
        while True:
            try:
                question = input("Q: ")
            except (KeyboardInterrupt, EOFError):
                print("\nbye")
                break
            if not question.strip():
                continue
            _ask_and_check(question)
            print()


if __name__ == "__main__":
    main()
