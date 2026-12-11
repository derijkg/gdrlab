# Per-call measurements

What Claude gets back from one call, with and without gdr, in characters (about 3.5 per token). Measured per call, not per session: whether a whole session gets cheaper is not claimed yet. Regenerate: `python scripts/measure_calls.py --write`.

| Method | Input | Without gdr | With gdr | Saved |
|---|---|---|---|---|
| docs page by section | settings | 35,387 chars (whole page as markdown) | 3,421 chars (gdr fetch outline + median section (32 sections)) | 90% |
| docs page by section | costs | 37,911 chars (whole page as markdown) | 3,099 chars (gdr fetch outline + median section (34 sections)) | 92% |
| docs page by section | prompt-caching | 34,926 chars (whole page as markdown) | 3,025 chars (gdr fetch outline + median section (37 sections)) | 91% |
| docs page by section | plugins-reference | 38,836 chars (whole page as markdown) | 2,858 chars (gdr fetch outline + median section (36 sections)) | 93% |
| check run | 6 modules, 2 failing tests, 1 lint and 1 type error | 2,412 chars (raw ruff + pytest + pyright output) | 1,170 chars (gdr check) | 51% |
| data preview | csv, 2.5 MB | 110,034 chars (Read (first 2000 lines)) | 436 chars (gdr peek) | 99.6% |
| data preview | jsonl, 2.8 MB | 236,421 chars (Read (first 2000 lines)) | 446 chars (gdr peek) | 99.8% |
| code outline | claude/lib/gdr/tools/library (4 modules) | 60,078 chars (Read every module whole) | 9,598 chars (gdr map + 2 reads of 40 lines) | 84% |

"Without gdr" is what the usual tool returns: WebFetch returns these docs pages whole (44-48k chars each in our own sessions), Read returns up to 2000 numbered lines, the test tools print their full output. Docs pages change, so their numbers drift between runs.
