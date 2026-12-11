---
name: handoff
description: Use when the user runs /handoff, asks to save state / write a handoff before /clear, or a "[gdr] The context is ..." note or the status line ("-> /handoff") says one is due. Also use when resuming - a "[gdr] Handoff ..." line or a "# Handoff:" block is in context. Writes .claude/handoff/HANDOFF.md through `gdr handoff write`, which validates and stamps it.
---

# Handoff: save judgment, not facts

A fresh session loses *why*, not *what*. Git state, diffs and code are recomputed live by
`gdr handoff show` / `working-set`. Write only what cannot be recomputed.

If `gdr` is not on PATH, use `python -m gdr` with the project env's interpreter.

## Writing (/handoff)

1. Pipe the whole handoff to the CLI. It rewrites the file (never append), stamps time / branch / HEAD,
   and writes nothing if validation fails:

```bash
gdr handoff write - <<'EOF'
# Handoff: <task in a few words>
## Goal
What the user wants and why, 1-2 sentences.
## Next step
The exact first action: a command, or `path/to/file.py::symbol` to edit and how.
## Dead ends
- Tried X: failed because Y. (Only what a fresh session would plausibly retry.)
## Pending
- [user] actions waiting on the user.
- [claude] unfinished work, in order.
## Decisions
- X, not Y: <reason in one clause>. Include user preferences and corrections from this session.
## State
- done / in progress / blocked. Mark unverified claims "unverified".
## Files
- `path/to/file.py::symbol`: why it matters.
## Open questions
- Questions for the user that are still open.
EOF
```

2. Rules:
   - Required: the title, Goal, Next step. Omit empty sections. Aim for 60 lines or fewer (100 is the hard limit).
   - Anchors: write `path.py::symbol` (repo-relative, in backticks; `Class.method` is fine), never line numbers.
     `show` resolves them to current lines and flags any that disappear or change.
   - Write claims, not narrative: "Guard fails open (`claude/hooks/guard.py::main`)", not "then we looked at...".
   - Do not paste code, diffs, git status or tool output.
3. Fix every problem `write` reports. For each WARN about an anchor, fix the anchor or remove it.
4. Commit nothing unless asked. End your reply with: "Handoff saved. Run /clear; it reloads automatically."

## Resuming

- After /clear, a hook has already put the core (Goal, Next step, Dead ends, Pending) in context.
  WARN lines name the files changed since the handoff: re-verify claims about those before acting on them.
- More detail: `gdr handoff show --section decisions` (prefix match), or `--full`.
- Code: `gdr handoff working-set` outlines only the files changed on this branch. Then Read with offset/limit
  at the lines it gives. Do not re-explore the repo.
- A one-line "[gdr] Handoff ..." pointer at startup: run `gdr handoff show` only if the user's request continues
  that work. Otherwise ignore it. After compaction the summary already carries the state: read single sections
  (`--section`) only when it lacks one.
- Do not redo anything listed under Dead ends without new information.
