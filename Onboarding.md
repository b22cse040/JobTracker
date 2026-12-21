# Onboarding

How to get JobTracker running from a clean checkout.

Mail is read over **IMAP with a Gmail app password**. There is no OAuth client,
no `token.json`, and no weekly re-authentication — one password, generated once,
keeps working until you revoke it or change your Google account password.

Target platform: Windows / PowerShell. The commands below assume your shell is
already in the repository root (the directory containing `main.py`).

---

## 1. Create the virtualenv and install dependencies

```powershell
python -m venv venv
venv\Scripts\pip.exe install -r requirements.txt
```

Key dependencies: `slowburn` (routes every model call, caps concurrency, tracks
spend), `litellm`, `keyring` (secrets in the OS keychain), `pydantic`, and
`beautifulsoup4` (HTML → text). IMAP itself uses only the standard library
(`imaplib`, `email`).

`slowburn` must come from a local checkout, not PyPI — the published release
predates the Decisions API this project depends on:

```powershell
venv\Scripts\pip.exe install -e D:\Slowburn
```

## 2. Register your credentials

Configuration lives in a user-level registry, not in `.env`:

- `%USERPROFILE%\.jobtracker\registry.json` — non-secret settings (mail address,
  model ids, key names, the default model).
- the **OS keychain** — your API keys and the Gmail app password. They are never
  written to the JSON file.

If the `jobt` command is not on PATH yet, install the entry point once:

```powershell
venv\Scripts\pip.exe install -e .
```

Then register the mailbox, a provider key and a model:

```powershell
venv\Scripts\jobt.exe add mail you@gmail.com
venv\Scripts\jobt.exe add api-key openai=sk-...
venv\Scripts\jobt.exe add model gpt=openai/gpt-6-luna
```

- `add mail` — your full Gmail address.
- `add api-key` — one key per provider. Get an OpenAI key from
  <https://platform.openai.com/api-keys>, or a TypeSafe key from
  <https://typesafe.ai>. Omitting `=<key>` (`jobt add api-key openai`) prompts
  with `getpass`, which keeps the key out of shell history.
- `add model` — the model to ask. It must support the Decisions API:
  `openai/gpt-6-luna` for an OpenAI key, `typesafe/jev-latest` for a TypeSafe
  key. The key name defaults to the provider prefix; pass `--key NAME` to point
  at a differently named key, or `--api-base URL` for a gateway.

The first model you add becomes the default. Add alternatives and switch later:

```powershell
venv\Scripts\jobt.exe add api-key typesafe=apikey-...
venv\Scripts\jobt.exe add model jev=typesafe/jev-latest
venv\Scripts\jobt.exe use model jev
venv\Scripts\jobt.exe list
```

`jobt list` shows names and storage status only. See `docs/registry.md` for the
security model, rotation and why `NAME=value` is discouraged on the command
line.

These values are passed straight to `litellm.adecisions()`, and the model name is
what selects the provider — so nothing is configured per vendor. Set the model
and key to the *same* provider: a mismatch is reported at startup with a message
naming the fix, rather than failing mid-run with an opaque auth error. The
optional `JOBTRACKER_*` limits are still plain environment variables.

Verify the model pipeline works before touching mail — this needs no mail access
at all:

```powershell
venv\Scripts\python.exe expt\run_mail.py --demo
```

## 3. Create a Gmail app password

One-time, and the only credential the mail side needs.

1. Turn on **2-Step Verification** for your Google account — app passwords
   cannot be created without it: <https://myaccount.google.com/security>
2. Open <https://myaccount.google.com/apppasswords>.
3. Enter a name such as `JobTracker` and click **Create**.
4. Copy the 16-character password shown and register it:

   ```powershell
   venv\Scripts\jobt.exe add mail-token "abcd efgh ijkl mnop"
   ```

   Spaces are ignored, so you can paste it exactly as Google shows it.
   Google shows it only once; if you lose it, delete the entry and create a new
   one.

Notes:

- **IMAP must be enabled** in Gmail: **Settings → Forwarding and POP/IMAP** →
  **Enable IMAP**. It is on for most accounts by default.
- **Google Workspace accounts** may have app passwords disabled by an admin.
  Personal `@gmail.com` accounts can always use them.
- JobTracker only issues IMAP `SEARCH` and `FETCH`, and opens the mailbox
  read-only — it never sends, deletes, or marks mail.

### Why an app password

| | App password (IMAP) |
|---|---|
| Setup | One page, one password |
| Expires | No — until revoked or the account password changes |
| Unattended use | Works |
| Google's stance | Discouraged ("use Sign in with Google") |

We accept Google's discouragement in exchange for never re-authenticating. The
alternative (OAuth with the Gmail API) needs a Cloud project, a browser consent
flow, and a refresh token that expires weekly unless the project is in Personal
mode — which is why this repo only implements IMAP.

## 4. Test the connection

```powershell
venv\Scripts\python.exe expt\run_mail.py --query "in:inbox newer_than:7d" --limit 3
```

That should print one line per message. If it fails, see
[Troubleshooting](#6-troubleshooting).

### Query syntax

`--query` takes Gmail-style syntax, translated to IMAP `SEARCH` criteria:

| Term | Example | IMAP |
|---|---|---|
| `in:inbox` | `in:inbox` | mailbox is selected separately; term is inert |
| `newer_than:` / `older_than:` | `newer_than:7d`, `older_than:2m`, `newer_than:1y` | `SINCE` / `BEFORE` |
| `from:` | `from:recruiter@example.com` | `FROM` |
| `to:` / `cc:` | `to:me@example.com` | `TO` / `CC` |
| `subject:` | `subject:"your application"` | `SUBJECT` |
| `is:read` / `is:unread` | `is:unread` | `SEEN` / `UNSEEN` |
| bare words | `hello` | `TEXT` |
| `"quoted phrase"` | `"exact phrase"` | one `TEXT` term |

Anything else — `label:important`, `has:attachment`, `after:` — **raises an
error** rather than being silently ignored, so a typo can never quietly fetch the
wrong mail. Extend `to_imap_criteria` in `src/mail/imap.py` if you need more.

`--mailbox` selects the IMAP folder to read (default `INBOX`). Other Gmail
folders, as shown by `LIST`:

| Folder | `--mailbox` value |
|---|---|
| Inbox | `INBOX` |
| Sent | `"[Gmail]/Sent Mail"` |
| All Mail | `"[Gmail]/All Mail"` |
| Drafts | `"[Gmail]/Drafts"` |
| Spam | `"[Gmail]/Spam"` |
| Trash | `"[Gmail]/Trash"` |

Quote any name containing spaces. For example, to scan what you sent:

```powershell
venv\Scripts\python.exe expt\run_mail.py --query "newer_than:90d" --limit 15 --mailbox "[Gmail]/Sent Mail"
```

## 5. Running

```powershell
# Real inbox
venv\Scripts\python.exe expt\run_mail.py --query "in:inbox newer_than:7d" --limit 15 --out results.jsonl

# Bundled sample, no mail access
venv\Scripts\python.exe expt\run_mail.py --demo

# Cost comparison: Jev pipeline vs GPT pipeline
venv\Scripts\python.exe expt\compare.py

# Score those predictions (is_relevant accuracy, status macro F1)
venv\Scripts\python.exe expt\metrics.py
```

Each relevant mail appends one JSON line to `results.jsonl`; `Not-Relevant` mail
is skipped. The runner prints token counts and estimated USD cost at the end.
Only `Applied`, `Assessment`, `Interview`, `Communication`, `Rejection` and
`Offer` are written.

## 6. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `can't open file 'run_main.py'` | The runner is `expt/run_mail.py`. |
| `no mail address or token configured` | Run `jobt add mail <address>` and `jobt add mail-token <16-char token>`. |
| `IMAP login failed ... AUTHENTICATIONFAILED` | You used the account password instead of an app password, 2-Step Verification is off, or the app password was revoked. Create a new one and re-run `jobt add mail-token`. |
| `unsupported query term 'label:important'` | That Gmail term has no IMAP equivalent here. Use a supported term. |
| `could not select mailbox 'X'` | Wrong `--mailbox` name. Gmail uses `INBOX` and quoted names such as `"[Gmail]/Sent Mail"`. |
| `no default model` | Register one with `jobt add model <NAME>=<model_id>`. |
| `no API key named '...'` | Register it with `jobt add api-key <NAME>=<key>`. |
| `the registered API key does not look like a ... key` | The key and model are from different providers. Make them match (e.g. an `sk-` key with `openai/...`). |
| `APIConnectionError ... /null/` | A model was registered with a placeholder `--api-base`. Remove it or point it at the real host. |
| `no module named litellm` | Dependencies not installed into `venv` — re-run step 1. |
| `no module named slowburn` | Install it from the local checkout: `venv\Scripts\pip.exe install -e D:\Slowburn`. |
| `no module named keyring` | Re-run step 1 (`pip install -r requirements.txt`). |

### Rotating or revoking the app password

Delete the `JobTracker` entry at <https://myaccount.google.com/apppasswords>,
generate a new one, and register it:

```powershell
venv\Scripts\jobt.exe add mail-token "new1 new2 new3 new4"
```

No code change needed. Changing your **Google account password** revokes app
passwords too, so re-run that command after any password change.

## 7. Tests

```powershell
venv\Scripts\python.exe -m unittest discover -s tests
```

All tests run offline: model backends are replaced with fakes, so no API key or
network is needed.
