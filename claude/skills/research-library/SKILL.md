---
name: research-library
description: Use when the user asks about a paper or research topic, mentions an arXiv id or URL, wants to add or read a paper, or asks what the literature says. Uses the gdr paper library (`gdr lib`) to search notes and abstracts first, read bounded sections second, and hand whole-paper reading to the paper-reader agent, so full papers never enter the main context.
---

# Research library: cheapest source first

Papers live in `~/gdr-library` (or `$GDR_LIBRARY`): one folder per paper with `source.md` (the paper as markdown),
`notes.md` and `meta.json`, plus a search index. A guard blocks a full Read of `source.md`; use the commands.
If `gdr` is not on PATH, use `python -m gdr` with the project env's interpreter.

## Order of operations

1. **Search what is already known:** `gdr lib search "terms"`. It searches notes and abstracts first, then paper
   text, and prints `id | where | snippet` with line ranges. `gdr lib list` shows every paper with its TL;DR.
2. **Notes before text:** `gdr lib read ID --notes`. Notes cite § and line ranges; follow those, not the whole paper.
3. **Targeted reading:** `gdr lib toc ID` for the outline, then `gdr lib read ID --section 3.2` (number or title
   prefix) or `--lines a-b`. Read one section at a time, and stop when the question is answered.
4. **Whole-paper work goes to the `paper-reader` agent.** If a paper has no notes and the question needs more than
   one or two sections (summary, critique, "is this relevant"), delegate: give it the paper id and the question. It
   writes notes and returns only the TL;DR and the answer. Several papers: one agent per paper, in parallel.

## Adding papers

- `gdr lib add 2401.12345 [--tags rl agents]`: arXiv id or URL; it fetches the HTML version (the PDF if there is
  none). `gdr lib add path/to/paper.pdf` needs `pymupdf4llm` (`gdr[pdf]`).
- Read the WARN lines it prints: they list content the conversion dropped (images, conversion errors). Never assume
  the markdown is complete when there are warnings.
- `--refresh` re-fetches and keeps notes and tags. `gdr lib doctor [--rebuild]` checks or repairs the index.

## Answering

- Cite what you used: `paper id §3.2 (L120-135)`. Mark anything you did not read as unverified.
- Say so when the library has nothing relevant. Do not answer from memory as if from the papers.
- Flags are long-form: `--n 5`, not `-n 5`.
