# The credential registry

`jobt` keeps configuration in a user-level registry instead of `.env`. The design
goal is that a secret is never written to a file the project — or a backup of the
project — can see.

## What is stored where

| Item | Location | Secret? |
|---|---|---|
| Mail address | `~/.jobtracker/registry.json` | no |
| Model ids, key names, default model | `~/.jobtracker/registry.json` | no |
| Gmail app password | OS keychain, `jobtracker` / `mail-token` | **yes** |
| Provider API keys | OS keychain, `jobtracker` / `api-key:<NAME>` | **yes** |

`JOBTRACKER_HOME` overrides the directory (useful to keep it off a synced folder).
On Windows the keychain is Credential Manager, encrypted per user with DPAPI; on
macOS it is the Keychain; on Linux it is Secret Service.

The JSON looks like this and contains no credentials:

```json
{
  "mail": "you@example.com",
  "default_model": "gpt",
  "models": {
    "gpt": { "model": "openai/gpt-6-luna", "key": "openai", "api_base": null }
  },
  "api_key_names": ["openai"]
}
```

## Commands

```powershell
jobt add mail you@example.com
jobt add mail-token "abcd efgh ijkl mnop"   # exactly 16 characters, spaces ignored
jobt add api-key openai=sk-...              # or omit =... to be prompted
jobt add api-key openai                     # secure prompt via getpass
jobt add model gpt=openai/gpt-6-luna
jobt add model local=openai/gpt-6-luna --api-base https://gateway.example.com/v1
jobt use model gpt
jobt list                                   # shows names, never values
jobt remove api-key openai
jobt remove mail-token
```

A model's key name defaults to its provider prefix (`openai/gpt-6-luna` →
`openai`); `--key NAME` points it at a different entry. The first model added
becomes the default; `--default` or `jobt use model NAME` changes it.

`--model` on a run accepts either a registry name or a raw litellm id:

```powershell
jobt --mail inbox --time 7d --model gpt
jobt --mail inbox --time 7d --model typesafe/jev-latest
```

## How it is secured

No single control covers every threat, so this is layered:

1. **Secrets are not in the JSON.** API keys and the app password go through the
   OS keychain. The registry file holds names only, so committing or copying it
   leaks nothing.
2. **Owner-only file permissions.** The directory is created `0700` and the file
   `0600` on POSIX (best effort; Windows relies on the user-profile ACL, and the
   file has no secrets anyway). Writes are atomic — a temporary file is renamed
   into place, so a crash cannot leave half a registry.
3. **No shell-history leak by default.** `jobt add api-key openai` and
   `jobt add mail-token` prompt with `getpass` when the value is omitted. The
   `NAME=value` form is convenient for scripts, but it lands in shell history and
   in the process list, so prefer the prompt on a shared machine.
4. **No ambient fallback.** The resolved key is passed explicitly into SlowBurn
   and LiteLLM. A stray `OPENAI_API_KEY` in the environment cannot silently
   override the registry.
5. **Nothing is printed.** `jobt list` shows `stored (16 chars)` for the token and
   only key names; errors name the command to run, never the value.
6. **Rotation and revocation.** Re-running an `add` overwrites the keychain entry;
   `jobt remove` deletes it. The Gmail app password stays independently revocable
   at <https://myaccount.google.com/apppasswords>, and the IMAP session is
   read-only.

## Threat model and residual risk

This protects against:

- secrets committed to git or copied with the project directory;
- backups and screenshots of `registry.json`;
- other users on the same machine reading the registry file;
- a stale `.env` or environment variable being used by accident.

It does **not** protect against malware running as your user, an unlocked
session, or a compromised keychain backend. Those are equivalent to having your
account; no local design can defend against them.

## Verifying it yourself

```powershell
# The file exists and has no key or token values in it
Get-Content $env:USERPROFILE\.jobtracker\registry.json

# Windows: Credential Manager holds the entries
cmdkey /list | Select-String jobtracker

# The CLI only reports names and storage status
jobt list
```

## Migrating from `.env`

`.env` is no longer read. Register the same values once, then delete it:

```powershell
jobt add mail <GMAIL_ADDRESS>
jobt add mail-token <GMAIL_APP_PASSWORD>
jobt add api-key openai=<DEFAULT_API_KEY>
jobt add model default=<DEFAULT_MODEL_NAME>

# Only if DEFAULT_API_BASE was set:
jobt add model default=<DEFAULT_MODEL_NAME> --api-base <DEFAULT_API_BASE>

Remove-Item .env
```
