# Rules
- `SPEC.md` is the source of truth. Re-read the relevant section before implementing it.
- Stack is fixed: Python, FastAPI, SQLite, one vanilla HTML/JS/CSS page, pytest. No frameworks, no extra services.
- Do not add anything listed under "Leave out" (SPEC §3) or optional extensions (§19).
- Tests first for core logic (SPEC §15). Run `pytest` after every change and report pass/fail counts.
- Workers never write to the DB directly; every write goes through the action gateway.
- Dashboard polling must never trigger worker actions.
- Where the spec is ambiguous, choose the simplest option and log it in `NOTES.md`. Do not ask unless blocked.
- Replies: terse. No long explanations, no recaps of the spec.
- Commit after each milestone with a clear message.
