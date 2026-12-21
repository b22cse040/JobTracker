---
name: jobtracker
description: Set up and use the repo's `jobt` CLI to find and summarize job-application statuses from the user's mailbox. Use when the user asks for application status, job-application mail, recruiter/interview/rejection updates, or asks to install/configure the skill and scan inbox/sent over a time window.
---

# Job application status with `jobt`

`jobt` is the only interface. Do not read or describe the repository internals.

## 1. Install this skill (only if asked)

If the user asks to install the skill from the repo, copy `docs/SKILL.md` into the
skill folder their agent reads. The target directory must be `jobtracker`
to match the frontmatter.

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

## 2. Install the CLI (once)

Python 3.11+:

```powershell
python -m venv venv
venv\Scripts\pip.exe install -r requirements.txt
venv\Scripts\pip.exe install -e <path-to-slowburn>
venv\Scripts\pip.exe install -e .
```

On POSIX, use `venv/bin/pip` and `venv/bin/jobt`. If `jobt` is not on PATH, use
`venv\Scripts\jobt.exe` (Windows) or `venv/bin/jobt` (POSIX).

## 3. Ask for the four values and register them

Run `jobt list`. It must show a mail address, `mail token: stored (...)`, at
least one API key, and a default model. For each missing item, ask the user for
the value, then register it. Ask one at a time.

1. **Mail address**

   ```powershell
   jobt add mail <address>
   ```

2. **Gmail app password** — 16 characters, not your account password. Create one
   at <https://myaccount.google.com/apppasswords> (requires 2-Step Verification).

   ```powershell
   jobt add mail-token "<16-char app password>"
   ```

3. **Provider API key** — ask which provider/key name they use (`openai`,
   `typesafe`, ...). A key for OpenAI is at
   <https://platform.openai.com/api-keys>; TypeSafe keys come from
   <https://typesafe.ai>.

   ```powershell
   jobt add api-key <KEY_NAME>=<key>
   ```

4. **Model** — ask for a short registry name and the litellm id. If they have no
   preference, suggest `jev=typesafe/jev-latest` for a TypeSafe key or
   `gpt=openai/gpt-6-luna` for an OpenAI key.

   ```powershell
   jobt add model <NAME>=<model_id> --key <KEY_NAME>
   ```

Then make the model the default if needed and confirm all four are present:

```powershell
jobt use model <NAME>
jobt list
```

Do not continue until `jobt list` shows all four. A value passed to `jobt add`
can appear in tool logs: never repeat a secret in your reply, and offer the user
the option to run the `jobt add` command themselves.

## 4. Run the scan

Translate the request:

| Request | Flag |
|---|---|
| inbox | `--mail inbox` |
| inbox + sent | `--mail inbox sent` |
| last week / last 7 days | `--time 7d` |
| last N days | `--time Nd` |
| all matches | `--limit 0` |
| a model the user names | `--model <NAME>` (e.g. `jev`) |

Preview first (no model calls, no output file):

```powershell
jobt --mail inbox sent --time 7d --limit 0 --model <NAME> --dry-run
```

Then run it for real, using a fresh result file so appends from other runs do
not mix:

```powershell
jobt --mail inbox sent --time 7d --limit 0 --model <NAME> --result-path "<fresh path>/jobt-status.jsonl"
```

Omit `--model` to use the registry default. `--from <address>` narrows by sender.
`--budget <USD>` caps spend when the user asks. The final summary line reports
`wrote`, `skipped`, and `failed`.

## 5. Read and summarize

Each line of the result file is one relevant mail:

`email_id`, `name`, `organizations`, `roles`, `status`, `action_required`,
`processed_at`, `text`, `usage`.

Statuses:

| Status | Meaning |
|---|---|
| `Applied` | application acknowledged |
| `Assessment` | test / take-home |
| `Interview` | interview invite or scheduling |
| `Communication` | other employer message; check `action_required` |
| `Rejection` | rejected / not moving forward |
| `Offer` | offer, contract, or background check |

`Not-Relevant` mail is skipped and not written. Summarize from `organizations`,
`roles`, `name`, `status`, and `action_required`. If company or role is empty,
use a short phrase from `text`. Do not dump full bodies.

Report a compact table grouped by status:

| Company | Role | Status | Action |
|---|---|---|---|
| … | … | Applied | — |
| … | … | Interview | schedule |

End with `N applications, M need action`, plus the run's `skipped` / `failed`
counts.

## Command map

| Command | Use |
|---|---|
| `jobt list` | registry state, no secrets |
| `jobt add mail <address>` | mailbox |
| `jobt add mail-token "<token>"` | 16-char app password |
| `jobt add api-key <NAME>=<key>` | provider key |
| `jobt add model <NAME>=<model_id> [--key NAME] [--api-base URL] [--default]` | register a model |
| `jobt use model <NAME>` | set the default model |
| `jobt remove mail\|mail-token\|api-key NAME\|model NAME` | remove entries |
| `jobt --mail … --time … --limit … --model … --result-path … [--from …] [--dry-run]` | scan and classify |

`--mail` accepts `inbox`, `sent`, `drafts`, `spam`, `trash`, `starred`, `all`,
`important`, or an exact IMAP path. `--time` accepts `s/m/h/d/w` (e.g. `8d:7h`).
`--limit 0` means no cap. The default result path appends, so always use a fresh
path.

## Guardrails

- Never repeat, echo, or write a secret.
- Report only what the result records contain; do not invent statuses or companies.
- Zero records? Report `skipped` / `failed` and suggest a wider `--time` or a
  `--dry-run` preview.
