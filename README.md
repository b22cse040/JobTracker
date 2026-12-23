# JobTracker

**Turn your Gmail into a job-application status report in one sentence.**

`jobt` + an Agent Skill (`docs/SKILL.md`) let your coding agent read your job
mail, understand what each message actually means, and hand you a clean table of
where every application stands — applied, assessment, interview, rejection,
offer, and what needs your attention — without you opening a single email.

## Why use this skill

- **Ask in plain English.** Say *"check the status of all my applications for
  the last week"* and the agent handles collection, classification, and the
  summary. No dashboard to open, no filters to write.
- **Zero-shot — nothing to configure per company.** No rules, regexes,
  spreadsheets, or labeled training data. A decision model reads each mail and
  returns a structured status.
- **Every outcome in one table.** `Applied`, `Assessment`, `Interview`,
  `Communication`, `Rejection`, `Offer` — plus an `action_required` flag so
  invites and take-homes don't get buried.
- **Only signal, no noise.** Newsletters, receipts, pay reports, Terms-of-Service
  reminders and CI alerts are gated out and skipped.
- **Cheap enough to run every day.** A whole month of mail costs a fraction of
  a cent — see below.
- **Your mailbox stays yours.** Reads Gmail over IMAP with an app password — no
  OAuth client, no token refresh. Secrets live in the OS keychain, results are
  local JSONL, and you choose which model provider sees the message text.
- **Spend stays under control.** Preview with `--dry-run` before spending a
  cent, cap with `--budget`, and throttle with `--concurrency`.
- **Works with your agent.** A single portable `SKILL.md` for Command Code,
  Claude Code, and other Agent-Skills tools.
- **Structured, append-only output.** Every relevant mail becomes one JSONL
  record with company, role, status, action flag, and usage/cost — easy to
  script, chart, or audit.

### Cost: a fraction of a cent per scan

![Cost to classify 40 mails](plots/comparison.png)

Forty real mails classified through a decision model cost about **$0.002–0.003**
(roughly a quarter of a cent). Asking through the Decisions API returns a
calibrated probability per option, so there is no generated text to parse and no
retry-prone JSON to repair.

![Prediction quality against hand labels](plots/metrics.png)

And it stays accurate: ~0.95 relevance accuracy and ~0.79–0.82 status macro F1
against hand labels.

## Install the skill

Copy `docs/SKILL.md` into the folder your agent reads. The target directory must
be `jobtracker` to match the frontmatter.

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

Then just ask your agent something like *"find the status of my applications for
the last week from my inbox and sent."* It will check `jobt list`, ask for any
missing mail address, app password, API key and model, register them, and run
the scan.

## Setup

Python 3.11+:

```powershell
pip install -r requirements.txt
pip install -e .
```

The editable install provides the `jobt` entry point.

Model calls go through [SlowBurn](https://github.com/adivekar-utexas/slowburn),
which owns concurrency limiting, retries, dollar budgeting and per-call cost
accounting. SlowBurn must be installed **from a local checkout** — the published
release predates the Decisions support this project relies on:

```powershell
pip install -e <path-to-slowburn>
```

Register your credentials once. Secrets go to the OS keychain (Windows
Credential Manager); the registry file only holds non-secret settings:

```powershell
jobt add mail you@gmail.com
jobt add mail-token "abcd efgh ijkl mnop"
jobt add api-key openai=sk-...
jobt add model gpt=openai/gpt-6-luna
```

- `add mail-token` accepts the Gmail app password exactly as Google shows it
  (spaces are ignored) and requires **16 characters**. Create one at
  <https://myaccount.google.com/apppasswords> (requires 2-Step Verification).
- `add model` defaults the key name to the model's provider prefix, and the first
  registered model becomes the default.

Add more providers or a gateway with:

```powershell
jobt add api-key typesafe=apikey-...
jobt add model jev=typesafe/jev-latest
jobt add model local=openai/gpt-6-luna --api-base https://gateway.example.com/v1
jobt list
```

`list` shows names, model ids, and whether a secret is stored — never the secret
itself. See `docs/registry.md` for the security model and rotation.

**One key per provider, selected by the model id.** A model alias is bound to a
key name when you register it (`--key NAME`), so `--model jev` resolves to
`typesafe/jev-latest` and uses the stored `typesafe` key. A mismatch is reported
up front rather than as an opaque auth error.

## Run

```powershell
# Newest 50 messages from inbox + sent over the last 8 days 7 hours
jobt --mail inbox sent --time 8d:7h --limit 50 --result-path results.jsonl

# Everything from one sender in the last 30 days
jobt --mail inbox sent --time 30d --from recruiter@example.com

# Preview what would be processed, without calling the model
jobt --mail inbox sent --time 8d:7h --limit 5 --dry-run

# A named model from the registry (or a raw litellm id)
jobt --mail inbox sent --time 7d --limit 0 --model jev --result-path out.jsonl

# At most 4 model calls in flight, and pause past $0.50/day
jobt --mail inbox sent --time 30d --concurrency 4 --budget 0.50 --budget-window daily
```

`--time` takes `s`/`m`/`h`/`d`/`w` units, colon-separated: `8d:7h`, `30d`,
`12h`. `--limit` caps the newest N across *all* folders, not per folder; `0`
means no cap. `--mail` accepts `inbox`, `sent`, `drafts`, `spam`, `trash`,
`starred`, `all`, `important`, or an exact IMAP path. `--budget` pauses the run
until the window refills rather than failing. Always use a fresh `--result-path`
if you don't want results appended to an earlier run.

### Statuses

| Status | Meaning |
|---|---|
| `Applied` | application acknowledged |
| `Assessment` | test / take-home |
| `Interview` | interview invite or scheduling |
| `Communication` | other employer message; check `action_required` |
| `Rejection` | rejected / not moving forward |
| `Offer` | offer, contract, or background check |

### Pipeline

```
IMAP (app password) → parse to plain text → lifecycle gate + NER → JSONL (relevant only)
```

Each line of the result file is:

```json
{"email_id":"18c...","name":"Avery Chen","organizations":["Northwind Systems"],"roles":["Data Analyst"],"status":"Applied","action_required":false,"processed_at":1762771200.42,"text":"Dear Avery, ...","usage":{"requests":34,"input_tokens":18234,"output_tokens":0,"total_tokens":18234}}
```

Only relevant mail is written — `Not-Relevant` messages are skipped. The runner
prints aggregate token usage and estimated USD cost when it finishes. Costs are
the figures SlowBurn recorded per call, so they reflect what was actually
billed rather than a local re-estimate.

### Configuration

Credentials, API keys and models live in the user-level registry; `JOBTRACKER_*`
sets the run limits, and flags override them per run. Anything set in neither
keeps the documented default.

| Registry command | Meaning |
|---|---|
| `jobt add mail <address>` | mailbox to read |
| `jobt add mail-token <token>` | 16-character app password (keychain) |
| `jobt add api-key <NAME>=<key>` | provider key stored under `NAME` (keychain) |
| `jobt add model <NAME>=<model_id> [--key NAME] [--api-base URL] [--default]` | model id + the key name it uses |
| `jobt use model <NAME>` | change the default model |

| Variable | Default | Meaning |
|---|---|---|
| `JOBTRACKER_CONCURRENCY` | `10` | max calls in flight per run |
| `JOBTRACKER_BUDGET` | none | dollars per window; blank means no cap |
| `JOBTRACKER_BUDGET_WINDOW` | `daily` | budget reset window |
| `JOBTRACKER_TIMEOUT` | `60` | per-request timeout (seconds) |
| `JOBTRACKER_HOME` | `~/.jobtracker` | registry directory (not a secret) |

A blank value counts as unset, so a setting can be disabled by emptying it.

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
- `expt/` — baseline runners and the scripts that produced the plots in `plots/`
- `plots/` — cost and quality charts referenced above

## Docs

- `docs/SKILL.md` — the agent workflow: install, configure, scan, report
- `docs/registry.md` — registry and secret handling
- `Onboarding.md` — full walkthrough
