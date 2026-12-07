# HANDOFF: gdr toolbench (written 2026-12-07)

To resume: read this file, then `MEMORY.md`. Do not re-explore the repo; use `gdr map` and `gdr scripts`.

## State
- `main`: phase 1 (peek, check, plugin) + refactor (v0.2.0, `gdr.core` / `gdr.tools`, lazy CLI) + README.
- `feat/phase2` (commit `86bf3a7`, **not merged yet**): `gdr map`, `gdr scripts`, `gdr init --claude`, an export import-graph fix, module docstrings. 71 tests pass; ruff and pyright are clean.
- Dev env: conda env `gdr`. Call `C:/Users/User/miniconda3/envs/gdr/python.exe` directly; `conda activate` does not work in Claude's bash. No uv.
- `claude` CLI: `~/.local/bin/claude.exe`. It is on PATH in new shells.

## Pending (user actions)
1. Merge `feat/phase2` into `main`: `git checkout main && git merge --no-ff feat/phase2`.
2. Install the plugin, once per machine, inside Claude Code:
   `/plugin marketplace add "e:/code/central command/gdr"` then `/plugin install gdr@gdr` (choose project scope for opt-in).
3. Delete `~/.claude/agents/stat-methodologist.md`, because the plugin now ships it.
4. Global `~/.claude/CLAUDE.md`: replace the "Reuse saved scripts in `scripts/`" line with:
   `- Before writing a helper or verification script, run gdr scripts; reuse or extend. Save reusable ones to scripts/ with a one-line docstring.`
5. Per project: `python -m pip install -e "e:/code/central command/gdr[tabular]"`, then `python -m gdr init --claude`. Fill in the TODOs in CLAUDE.md, and trust the folder so the marketplace entry applies.

## Next build: paper library (`gdr lib`)
Decisions already made: storage in `~/gdr-library` (`GDR_LIBRARY` overrides); v1 handles arXiv and local PDFs; a subagent writes the notes.

- Layout: `<id>/{source.md, notes.md, meta.json}` + `index.sqlite` (FTS5, stdlib) + generated `index.md`.
  IDs look like `arxiv-2401.12345v2` or `pdf-<sha8>`.
- Commands, as a `gdr lib` group registered in `GROUPS` in `main.py`:
  - `add <arxiv-id|pdf> [--tags] [--refresh]`: tries arXiv HTML first, then LaTeX via pandoc (if installed), then PDF. It writes markdown and stores the heading outline with line ranges in `meta.json`. Every dropped section or failed conversion goes into `meta.json["warnings"]` and is printed; nothing is skipped silently.
  - `search "q" [--full] [-n]`: searches notes first, then full text. Results show id, section, line range and a snippet.
  - `toc ID` and `read ID --section 3.2 | --lines a-b`: read within a size limit; never the whole paper.
  - `note ID --from FILE|-`: checks the notes template, writes notes.md and rebuilds the index. Writing through the CLI avoids `blockWritesOutsideWorkingDirectories`.
  - `list [--tag] [--no-notes]` and `doctor`.
- Notes template: TL;DR (one sentence, which becomes the index line), claims (each cites §/lines), method, evidence, caveats, relevance, verdict, open questions.
- Dependencies: the core uses only the standard library. Extras: `[lib]` = beautifulsoup4 (arXiv HTML), `[pdf]` = pymupdf4llm. All imports are lazy.
- Plugin additions:
  - `agents/paper-reader.md`: reads one paper in its own context and writes notes with `gdr lib note`. It returns only the TL;DR and the path.
  - `skills/research-library`: check `search` and the notes first, then `toc`/`read`, and give the paper to `paper-reader` only if the notes are missing.
  - Guard: redirect a full Read of `~/gdr-library/**/source.md` to `gdr lib toc`/`read`.
- Tests: an offline fixture (a saved arXiv HTML page and a small PDF) plus 2-3 live papers marked `network`.
- Success metric: billed cost per task (`/cost`), with and without the library, on the same question. The arXiv cost papers cited in the original notes (2607.12161, 2611.22238) are unverified.

## Deferred (build only if needed)
- `gdr candidates`: a ledger of scripts to promote into gdr. Build it after the first manual promotion.
- Stop-hook test run (only for changed files, with a `stop_hook_active` guard).
- auditkit, export and tabular need more tests. Remove the deprecated `gdr-table`, `gdr-audit` and `gdr-export` aliases in 0.3.
- Run tests on Python 3.10 (only pyright has checked 3.10 so far).

## Using tokens well next session
- Start a fresh session with this file. Don't replay history; ask for specific files.
- Orient: `gdr map PATH` or `gdr map --symbol X`, then Read with offset/limit at the line numbers it gives.
- Data, notebooks and logs: `gdr peek` (`--stats`, `--tail`). Never Read or `cat` them whole; the guard enforces this.
- Verify with one `gdr check` (add `--paths ... --no-pytest` for fast loops), not separate ruff, pyright and pytest calls.
- Large docs or web pages: download to the scratchpad, Grep for headings, Read only those lines.
- Delegate heavy reading (papers, big docs) to a subagent so only the summary reaches the main context.
- Keep CLAUDE.md and skills stable (prompt caching) and short; put details in path-scoped rules.
- Batch edits with one Python script for mechanical multi-file changes; avoid many small Edit calls.
- Run `/compact` at milestones (after a commit) rather than waiting for auto-compaction.
