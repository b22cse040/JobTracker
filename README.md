# JobTracker

Zero-shot job-application mail tracking: fetch Gmail messages, run relevance
gating + named-entity recognition (person / organization / role), and append one
JSONL record per mail.

## Pipeline

```
IMAP (app password) → parse to plain text → lifecycle gate + NER → JSONL (relevant only)
```

## Setup

```powershell
python -m venv venv
venv\Scripts\pip.exe install -r requirements.txt
venv\Scripts\pip.exe install -e .
```

The editable install provides the `jobt` entry point; everything else runs from
source in the venv.

Register your credentials once. Secrets go to the OS keychain (Windows
Credential Manager); the registry file only holds non-secret settings:

```powershell
venv\Scripts\jobt.exe add mail you@gmail.com
venv\Scripts\jobt.exe add mail-token "abcd efgh ijkl mnop"
venv\Scripts\jobt.exe add api-key openai=sk-...
venv\Scripts\jobt.exe add model gpt=openai/gpt-6-luna
```

`add mail-token` accepts the app password exactly as Google shows it (spaces are
ignored) and requires **16 characters**. `add model` defaults the key name to the
model's provider prefix, and the first registered model becomes the default. Add
more providers or a gateway with:

```powershell
venv\Scripts\jobt.exe add api-key typesafe=apikey-...
venv\Scripts\jobt.exe add model jev=typesafe/jev-latest
venv\Scripts\jobt.exe add model local=openai/gpt-6-luna --api-base https://gateway.example.com/v1
venv\Scripts\jobt.exe list
```

`list` shows names, model ids, and whether a secret is stored — never the secret
itself. See `docs/registry.md` for the security model and rotation.

**One key per provider, selected by the model id.** These values go straight to
`litellm.adecisions()`; the model name is what selects the provider, so nothing is
configured per vendor. Set the model to match the key: `openai/gpt-6-luna` for an
OpenAI key, `typesafe/jev-latest` for a TypeSafe key. A mismatch is reported up
front rather than as an opaque auth error.

Model calls go through [SlowBurn](https://github.com/adivekar-utexas/slowburn),
which owns concurrency limiting, retries, dollar budgeting and per-call cost
accounting. Every provider is asked through its **Decisions API** — a decision
model returns a calibrated probability per option, so no generated text has to be
parsed. (`compare.py` times and prices the generate-and-parse approach against it,
writing a chart to `plots/`.)

SlowBurn must be installed **from a local checkout** — the published release
predates the Decisions support this project relies on:

```powershell
venv\Scripts\pip.exe install -e D:\Slowburn
```

`src/test_samples.py` is a local sample corpus and is gitignored.

Mail is read over **IMAP using a Gmail app password**
(<https://myaccount.google.com/apppasswords>), so there is no OAuth client and no
token to refresh. See `Onboarding.md` for the full walkthrough.

## Use it from an agent

`docs/SKILL.md` is a portable Agent Skill for this repo. It explains setup,
scanning and reporting without exposing internals. Copy it to the location your
agent reads; the target directory must be `jobtracker` to match the
frontmatter.

| Agent | Destination |
|---|---|
| Command Code | `.commandcode/skills/jobtracker/SKILL.md` |
| Claude Code | `.claude/skills/jobtracker/SKILL.md` |
| Other Agent-Skills tools | `.agents/skills/jobtracker/SKILL.md` |
| Cursor | `.cursor/rules/jobtracker.mdc` (or a rule pointing at `docs/SKILL.md`) |

```powershell
New-Item -ItemType Directory -Force .commandcode/skills/jobtracker | Out-Null
Copy-Item docs/SKILL.md .commandcode/skills/jobtracker/SKILL.md
```

These local agent folders are gitignored; `docs/SKILL.md` is the shared source.

After installing, ask the agent something like "find the status of my
applications for the last week from my inbox and sent." It will check
`jobt list`, ask for any missing mail address, app password, API key and model,
register them, then run the scan.

## Run

The `jobt` entry point comes from the editable install in Setup.

```powershell
# Newest 50 messages from inbox + sent over the last 8 days 7 hours
jobt --mail inbox sent --time 8d:7h --limit 50 --result-path results.jsonl

# Everything from one sender in the last 30 days
jobt --mail inbox sent --time 30d --from recruiter@example.com

# Preview what would be processed, without calling the model
jobt --mail inbox sent --time 8d:7h --limit 5 --dry-run
```

`--time` takes `s`/`m`/`h`/`d`/`w` units, colon-separated: `8d:7h`, `30d`,
`12h`. `--limit` caps the newest N across *all* folders, not per folder.
`--mail` accepts `inbox`, `sent`, `drafts`, `spam`, `trash`, `starred`, `all`,
`important`, or an exact IMAP path.

Throughput and spend are set per run:

```powershell
# At most 4 model calls in flight, and stop spending past $0.50/day
jobt --mail inbox sent --time 30d --concurrency 4 --budget 0.50 --budget-window daily
```

`--concurrency` caps in-flight requests across *every* message, since a single
message fans out to many calls on its own. `--budget` is a SlowBurn `CostLimit`:
when the window's budget is exhausted the run **pauses** until it refills rather
than failing. `--model` selects a registered model by name for one run (or takes
a raw litellm id).

### Configuration

Credentials, API keys and models live in the user-level registry; `JOBTRACKER_*`
sets the run limits, and flags override them per run. Anything set in neither
keeps the documented default.

| Registry command | Meaning |
|---|---|
| `jobt add mail <address>` | mailbox to read |
| `jobt add mail-token <token>` | 16-character app password (keychain) |
| `jobt add api-key <NAME>=<key>` | provider key stored under `NAME` (keychain) |
| `jobt add model <NAME>=<model_id>` | model id + the key name it uses |
| `jobt use model <NAME>` | change the default model |

| Variable | Default | Meaning |
|---|---|---|
| `JOBTRACKER_CONCURRENCY` | `10` | max calls in flight per run |
| `JOBTRACKER_BUDGET` | none | dollars per window; blank means no cap |
| `JOBTRACKER_BUDGET_WINDOW` | `daily` | budget reset window |
| `JOBTRACKER_TIMEOUT` | `60` | per-request timeout (seconds) |
| `JOBTRACKER_HOME` | `~/.jobtracker` | registry directory (not a secret) |

A blank value counts as unset, so a setting can be disabled by emptying it.

The original single-query runner lives in `expt/` alongside the benchmark
scripts (only `main.py` stays in the repo root):

```powershell
venv\Scripts\python.exe expt\run_mail.py --query "in:inbox newer_than:30d" --limit 25 --out results.jsonl
venv\Scripts\python.exe expt\run_mail.py --demo
```

Each line of `results.jsonl` is:

```json
{"email_id":"18c...","name":"Avery Chen","organizations":["Northwind Systems"],"roles":["Data Analyst"],"status":"Applied","action_required":false,"processed_at":1762771200.42,"text":"Dear Avery, ...","usage":{"requests":34,"input_tokens":18234,"output_tokens":0,"total_tokens":18234}}
```

`status` is one of `Applied`, `Assessment`, `Interview`, `Communication`,
`Rejection`, `Offer` or `Not-Relevant`; `action_required` flags a mail that needs
you to do something. Only relevant mail is written — `Not-Relevant` messages are
skipped.

The runner prints aggregate token usage and estimated USD cost when it finishes.
Costs are the figures SlowBurn recorded per call, so they reflect what was
actually billed rather than a local re-estimate.

## Benchmarking and metrics

`expt/compare.py` asks each target the same two questions per mail (relevant?
then which status?) and records wall-clock time, cost and — importantly — a
per-mail prediction for every target. `expt/metrics.py` then joins those
predictions to your local hand labels in `data/ground_truth.csv` and reports
`is_relevant` accuracy and `status` macro F1, writing `plots/metrics.png`.

```powershell
# record predictions + timings (writes plots/comparison.json)
venv\Scripts\python.exe expt\compare.py --mail inbox --time 30d --limit 40 --with-generative

# score them against the ground truth (writes plots/metrics.png)
venv\Scripts\python.exe expt\metrics.py
```

`data/ground_truth.csv` holds one row per mail (`mail_id`, `subject`,
`is_relevant`, `status`) — the hand labels the metrics are scored against. It is
gitignored, so bring your own.

## Layout

- `src/cli/` — `jobt`: parsing, collection and orchestration
- `src/registry.py` — the user-level registry + keychain-backed secrets
- `src/mail/` — `MailService` (auth + fetch + parse) and the IMAP `IMAPService`
- `src/ner/` — `NERModel`, schema, and `models/` (the SlowBurn backend + prompts)
- `src/dump/` — `ResultDump` and the JSONL `JSONResultDump`
- `src/pipeline.py` — relevance gate + NER entry point, limit pool, key selection
- `src/extract.py` — maps NER output onto the dump record
- `src/usage.py` — per-request token/cost accounting and `price_for`
- `main.py` — the only script in the repo root
- `expt/` — the baseline: `run_mail.py` (single-query runner), `compare.py`
  (time/cost benchmark), `metrics.py` (scores the predictions against your local
  `data/ground_truth.csv`, which is gitignored), and the single-call `raw.py` /
  `generative.py` backends those scripts compare

See `docs/SKILL.md` for the agent workflow and `docs/registry.md` for the
registry and secret handling.
