# Setup Guide — Product Analytics Agent

Step-by-step instructions to get this project running on your laptop and
tracked in a GitHub repo, from zero.

---

## 1. Install prerequisites (one-time)

| Tool | Check if installed | Install if missing |
|---|---|---|
| Python 3.12.x | `python3 --version` | https://www.python.org/downloads/ |
| Git | `git --version` | https://git-scm.com/downloads |
| GitHub account | — | https://github.com/join |
| Ollama (for the local LLM, needed from Phase 3 onward) | `ollama --version` | https://ollama.com/download |

---

## 2. Create the GitHub repo

1. Go to https://github.com/new
2. Repository name: `product-analytics-agent` (or your preferred name — keep it CV/LinkedIn friendly)
3. Set to **Public** (so it's visible on your profile)
4. Check **Add a README file**
5. Click **Create repository**

---

## 3. Clone it to your laptop

Open a terminal (Terminal on Mac, PowerShell/Git Bash on Windows) and run:

```bash
cd ~/Desktop          # or wherever you want the project to live
git clone https://github.com/<your-username>/product-analytics-agent.git
cd product-analytics-agent
```

---

## 4. Create the project structure

```bash
mkdir -p src data dbt_project docs
```

Place the files you've been given into these folders:
- `src/generate_data.py`
- `src/load_duckdb.py`
- `requirements.txt` (repo root)
- `.gitignore` (repo root)
- `docs/SETUP.md` (this file)

---

## 5. Set up a Python virtual environment

A virtual environment keeps this project's dependencies isolated from the
rest of your system — standard practice, and something interviewers expect
to see evidence of (the `requirements.txt` + `venv` pattern).

**Mac/Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

**Windows (PowerShell):**
```powershell
python -m venv venv
venv\Scripts\Activate.ps1
```

You'll know it worked because your terminal prompt will show `(venv)` at
the start of the line. You need to run the activate command every time you
open a new terminal to work on this project.

---

## 6. Install dependencies

```bash
pip install -r requirements.txt
```

---

## 7. Run Phase 1 (data generation)

```bash
python src/generate_data.py
python src/load_duckdb.py
```

You should see output confirming ~4,000 users and ~170K events generated,
and a table showing the weekly collaboration-feature usage rate — watch
for the visible drop starting the week of 2026-06-15. That's your
ground-truth anomaly, confirmed working end to end.

---

## 8. Commit your progress to GitHub

This is the part that actually matters for your CV/LinkedIn story — a clean,
incremental commit history *is* your build log. Don't do one giant commit
at the end; commit per phase, with a message that explains the decision,
not just the action.

```bash
git add .
git commit -m "Phase 1: synthetic event generator + DuckDB load, with injected ground-truth anomaly"
git push
```

**Going forward, repeat this pattern for every phase:**
```bash
git add .
git commit -m "Phase 2: dbt semantic layer — activation, retention, funnel, feature-adoption metrics"
git push
```

A few tips on commit messages, since these become part of your public
portfolio:
- Explain *why*, not just *what* (e.g. "Switch storage to DuckDB over ClickHouse — single-file, zero-ops, right-sized for demo scale" is a much stronger commit than "add db")
- Small, frequent commits > one huge commit — it shows real iterative work
- Tag major checkpoints, e.g. `git tag phase-1-data-foundation && git push --tags`

---

## 9. (From Phase 3 onward) Pull the local LLM

```bash
ollama pull qwen3:4b
ollama pull qwen3:8b
ollama serve   # starts the local API the agent talks to, leave this running
```

---

## Quick reference: the daily workflow once set up

```bash
cd product-analytics-agent
source venv/bin/activate        # (Windows: venv\Scripts\Activate.ps1)
ollama serve                    # in a separate terminal tab, once you're on Phase 3+
# ... do your work ...
git add .
git commit -m "..."
git push
```
