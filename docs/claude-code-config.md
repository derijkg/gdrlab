# Claude Code: what loads into context, and what it costs

Checked 2026-12-11 against Claude Code 2.1.345 and code.claude.com/docs (settings, settings-reference, memory, prompt-caching, costs).
These details change between versions; recheck before relying on one.

## Settings files and precedence

Highest first. A key at a higher level overrides the same key lower down; lists such as `permissions.allow` merge across levels.

| Level | File | Notes |
| - | - | - |
| Managed | `managed-settings.json`, MDM, claude.ai server-managed | Organization policy |
| Command line | `--settings <json-or-file>` | One session only |
| Project local | `.claude/settings.local.json` | Personal; kept out of git when Claude Code creates it |
| Shared project | `.claude/settings.json` | Committed. `permissions.allow`, `additionalDirectories`, `extraKnownMarketplaces` and most `env` wait for workspace trust |
| User | `~/.claude/settings.json` | Every project on the machine |

- Environment variables are not a level: each variable and key pair has its own rule (`CLAUDE_CODE_AUTO_COMPACT_WINDOW` beats `autoCompactWindow`).
- Some keys apply only from user or managed files (the Scope column of the settings reference), for example `syncClaudeAiSkills`.
- `~/.claude.json` is Claude Code's own state: account, MCP servers, per-project trust and last-session token totals, and the global-config keys `/config` writes.
- `/status` shows which sources loaded; `claude doctor` lists rejected entries.

## What enters the context, and when

| Source | Loads | Notes |
| - | - | - |
| System prompt and tool definitions | Every request | Most system and MCP tools are deferred: only their names until ToolSearch loads one. Some load in full regardless (see below) |
| `CLAUDE.md` in the working directory and its parents, `~/.claude/CLAUDE.md`, rules without `paths:` | At launch; reloaded after `/clear` and `/compact` | Docs advise keeping CLAUDE.md under 200 lines |
| Auto memory `MEMORY.md` | At launch: the first 200 lines or 25KB | Topic files are read on demand |
| `CLAUDE.md` in subdirectories, rules with `paths:` | When Claude reads or edits a file there | They become part of the conversation |
| Skill descriptions (plugins, user, project, claude.ai-synced) | At launch | The body is appended when the skill runs (cache-safe) |
| Subagent descriptions | At launch, in the Agent tool | A subagent runs in its own context and cache (5-minute TTL by default); only its result returns |
| Hook output | When a hook prints to Claude, for example at SessionStart | Silent hooks cost nothing |
| Local command output (`/context`, ...) | When you run the command | Stays in the conversation: `/context all` adds about 4.5 KB of text each time |

## Measured at session start

`/context all` on 2026-12-11: VS Code extension, Opus 5.5.
"Empty folder" means no git, no `CLAUDE.md` in the folder or its parents, and no gdr plugin: the plugin is enabled in gdr's `.claude/settings.json`.

| Category (tokens) | Empty folder | gdr, after `/clear` | gdr, resumed long session |
| - | - | - | - |
| System prompt | 3.3k | 3.3k | 3.3k |
| System tools | 7.0k | 6.5k | 6.9k |
| MCP tools | 6.9k | 6.9k | 6.9k |
| MCP server instructions | 1.7k | 1.7k | 1.7k |
| Custom agents | 0 | 0.2k | 0.2k |
| Memory files | 0.35k | 1.4k | 1.4k |
| Skills | 5.0k | 5.3k | 5.3k |
| Messages | 0 | 1.1k | 280.8k |
| **Total** | **24.2k** | **26.4k** | **306.5k** |
| Deferred system tools (not counted) | 12.6k | 12.6k | 12.4k |
| Deferred MCP tools (not counted) | 20.8k | 20.8k | 20.8k |
| Window shown | 400k | 400k | 1m |

- The total is the sum of the counted rows. Deferred tools are listed but not counted.
- The 6.9k of MCP tools are the 10 that load in full: 7 claude-artifacts tools (6.3k) and 3 claude.ai Docs tools (0.6k).
- Before any project loads, 11.4k of the 24.2k (47%) comes from claude.ai features: artifacts and Docs tools (6.9k), their server instructions (1.7k) and synced skills (2.8k). The built-in skills cost 2.1k and the user `CLAUDE.md` 0.35k.
- gdr in its own repo adds 2.2k: project `CLAUDE.md` 0.93k, `MEMORY.md` 0.1k, plugin skills 0.36k, plugin agents 0.2k and the handoff printed after `/clear` (Messages, about 1k). System tools are 0.5k lower than in the empty folder, for an unknown reason.
- `/clear` followed by the handoff took the context from 306.5k to 26.4k.
- Tools loaded through ToolSearch probably stay loaded until `/clear`: system tools were 6.9k in the resumed session and 6.5k after `/clear`.
- What the three claude.ai settings would remove, going by the rows above:
  - `syncClaudeAiSkills: false`: the 12 synced skills, 2.8k. Confirmed with `claude -p` below.
  - `enableArtifact: false`: probably the claude-artifacts tools (6.3k) and their instructions (about 1.0k).
  - `disableClaudeAiConnectors: true`: the Docs connector's tools (0.6k) and its instructions (about 0.7k).

  The split of the instructions is estimated from text length. The last two are not yet confirmed in an interactive session.
- New sessions showed a 400k window because `auto` is 400K on Opus 5.5. The resumed session showed 1m. The docs list two cases that keep 1M: resuming a conversation already past 400K, and Claude Code before v2.1.334. Which one applied here is not known.

### With `claude -p`

One request ("Reply with OK."), Opus 5.5, effort low, in an empty folder, with `--no-session-persistence`. Context is input plus cache-write plus cache-read tokens from `--output-format json`.

| Run | Context (tokens) |
| - | - |
| Default | 21,065 |
| `--settings` with `enableArtifact: false` | 21,064 |
| `--settings` with `disableClaudeAiConnectors: true` | 21,065 |
| `--settings` with `syncClaudeAiSkills: false` | 18,234 |
| `--settings` with all three | 18,233 |
| `--bare` | Fails with "Not logged in": it needs an API key |

- `syncClaudeAiSkills: false` removes 2.8k, the same amount as the synced skills in `/context`.
- Neither the artifacts tools nor the Docs connector reached the first request, so the other two settings changed nothing. The runs inherited `MCP_CONNECTION_NONBLOCKING` from the VS Code session, which may have kept the connector from loading in time.
- `claude -p` starts from a different baseline than an interactive session (21.1k against 24.2k), so measure in the same mode you compare.
- Separate runs share the prompt cache. The first run wrote 9.8k and read 11.3k; later runs read 13.9k. A benchmark needs a warm-up run or random order, and must count cache writes and reads separately.

## Token-relevant settings

| Key (environment override) | Effect | Default |
| - | - | - |
| `autoCompactWindow`, also per model in `modelSettings` (where `/autocompact` saves) and in agent frontmatter (`--autocompact`, `CLAUDE_CODE_AUTO_COMPACT_WINDOW`) | Context size at which auto-compaction runs: at least 100000, or `"auto"`. A per-model value beats the top-level key in the same file | `auto`: 400K on 1M models (compacts near 367K). 1M in some cases, such as resuming a conversation already past 400K, or Claude Code before v2.1.334 |
| `autoCompactEnabled` (`DISABLE_AUTO_COMPACT`) | Auto-compaction on or off | `true` |
| `idleCompaction` | Compact a long conversation while idle, or a resumed one whose cache expired, from a summary prepared in the background | `true` |
| `promptCacheTtl`, `subagentPromptCacheTtl` (`CLAUDE_CODE_PROMPT_CACHE_TTL`, `CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL`, `FORCE_PROMPT_CACHING_5M=1`) | Cache lifetime, `5m` or `1h`. `1h` survives longer breaks, but cache writes cost more | Subscription: `1h` main conversation, `5m` the rest. API key: `5m` |
| `awaySummaryEnabled` (`CLAUDE_CODE_ENABLE_AWAY_SUMMARY`) | Session recap when you return; uses tokens while idle | on |
| `promptSuggestionEnabled` (`CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION`) | Suggested next prompt after each reply: one extra, mostly cached request | `true` |
| `syncClaudeAiSkills`, `syncClaudeAiPlugins` | `false` stops downloading and loading the skills or plugins enabled on claude.ai. In user or managed settings it also moves the synced ones to `.trash/` under `~/.claude/skills/` or `~/.claude/plugins/`. Only `false` counts, from user, local or managed settings or `--settings`; it is ignored in `.claude/settings.json` | sync on |
| `disableClaudeAiConnectors` (`ENABLE_CLAUDEAI_MCP_SERVERS=false`) | `true` turns off the claude.ai connectors that Claude Code fetches, such as Claude Docs. A `true` in any file wins. `/mcp` turns one connector off for one project | `false` |
| `enableArtifact` (`CLAUDE_CODE_DISABLE_ARTIFACT=1`, or `Artifact` in `permissions.deny`) | `false` turns off the Artifact tool, which publishes pages to claude.ai. Any file can turn it off; none can turn it back on. The **Artifacts** row in `/config` writes it | follows your plan and login |
| `skillOverrides`, `disableBundledSkills` | Per skill: `"off"`, `"name-only"` (listed without its description) or `"user-invocable-only"`. The `/skills` menu writes it; plugin skills are not affected. `disableBundledSkills` turns off the built-in skills | all on |
| `autoMemoryEnabled`, `autoMemoryDirectory` | Auto memory on or off, and its location | on |
| `effortLevel`, `modelSettings.<model>.effortLevel` | Thinking effort; thinking tokens bill as output | per model |

## Prompt cache and compaction

- The cache matches the request prefix exactly. These cause one uncached, expensive turn: switching models, changing effort (not on Fable 5.1+ or the 5.5 models with a subscription or API key), toggling fast mode, MCP server changes when tools are not deferred, compaction, many images, and an upgrade.
- Cache-safe: editing files or CLAUDE.md, changing permission mode or output style, invoking skills, `/recap`, `/rewind`, subagents.
- `/compact` sends one request with the whole history. It is cheap while the cache is warm and full price after the cache expired, so compacting a resumed old session costs the most. Steer it with `/compact <focus>` or a `# Compact instructions` section in CLAUDE.md.
- `/clear` costs nothing. `/rewind` returns to a prefix that is already cached.
- The cache is per machine and directory, because the system prompt embeds the auto memory path and the startup git snapshot.

## Native session state under `~/.claude`

| Path | Holds |
| - | - |
| `projects/<slug>/<session>.jsonl` | The full transcript: messages, per-request usage, compaction summaries, titles. `/resume` re-sends it |
| `projects/<slug>/<session>/tool-results/` | Large tool outputs saved to disk |
| `projects/<slug>/memory/` | Auto memory |
| `file-history/` | Checkpoints for `/rewind` |
| `history.jsonl` | Prompt history |
| `skills/synced/` | Skills synced from claude.ai |
| `plugins/` | Marketplaces and installed plugins |

Transcripts are deleted after `cleanupPeriodDays` (30 by default).

Transcript entries besides messages (checked on gdr's own transcripts):
- `ai-title`: the generated session title (`aiTitle`); the last one is current.
- `cost-state`: cumulative per-session `modelUsage` per model (input, output, cache read, 5-minute and 1-hour cache
  writes, web searches) and `costUSD`, plus `totalCostUSD`. A least-squares fit reproduces the costs exactly
  (`scripts/fit_prices.py`). Opus 5.5: input $4/M, output $20/M (5x), cache read $0.20/M (0.05x), cache write $5/M
  for 5 minutes (1.25x) or $8/M for 1 hour (2x), web search $0.01 each. Haiku 5.5: input $0.10/M, output $0.50/M.
- `attachment` and `api-request-blob`: internal records (hook output, prompt snapshots, copies of request content).
  Some are sent to the model and some are not, so `gdr tokens` counts only user and assistant messages as history.

## Plugin options, prompt hooks and the status line (used by the handoff automation)

- Plugin `userConfig` options appear as rows in `/config` (v2.1.269+); `options` makes a picker (v2.1.271+; older
  versions can't load such a plugin). Values are saved under `pluginConfigs["<plugin>@<marketplace>"].options` in
  user settings (project and local entries are ignored) and reach hook processes as `CLAUDE_PLUGIN_OPTION_<KEY>`.
  Hooks also get `CLAUDE_PROJECT_DIR`, `CLAUDE_PLUGIN_ROOT` and `CLAUDE_PLUGIN_DATA` (persistent plugin state).
- `UserPromptSubmit` gets `transcript_path`, `session_id`, `cwd` and `prompt` (a slash command as typed). Plain
  stdout or `hookSpecificOutput.additionalContext` reaches Claude as a system reminder; `systemMessage` is shown to
  the user. It also fires for scheduled tasks, `/loop` runs and background subagents reporting back. Default timeout
  30 s; a timed-out hook's output is dropped.
- The status line JSON has `context_window.total_input_tokens` (input including cache reads and writes, from the last
  response), `context_window_size` and `used_percentage` (may be null early in a session). Status line commands are
  not hooks: they don't get `CLAUDE_PLUGIN_OPTION_*`.
- Nothing can run `/clear` for the user, and Claude doesn't see the status line.

## Measuring

- `/context all`: the current context broken down by source.
- `/usage`: session tokens; a `Prompt cache (main)` line; plan-usage attribution by skill, subagent, plugin and MCP server, with recommendations.
- `claude -p "..." --output-format json`: usage and cost, including `cache_creation.ephemeral_1h_input_tokens` and `ephemeral_5m_input_tokens`.
- Transcripts: `usage` on every assistant entry.
- `InstructionsLoaded` hook: logs which CLAUDE.md and rules files load, and why.
- OpenTelemetry export: per-session token and cost metrics.
- `scripts/claude_inventory.py`: a keys-only inventory of your config and native state (no secret values, no transcript text).

## A clean setup for benchmarks (partly verified)

- Control what loads: `--setting-sources` (which of user, project and local), `--settings` (per-run keys; verified), `CLAUDE_CONFIG_DIR` (a separate home for settings, history and plugins), `--plugin-dir` (load a plugin for one session), `--strict-mcp-config` (only the MCP servers passed with `--mcp-config`).
- `--bare` skips hooks, skills, MCP servers, auto memory and CLAUDE.md, but needs an API key: with a claude.ai login it fails.
- `--no-session-persistence` keeps runs out of the transcripts.
- A run started from inside a Claude Code session inherits its `CLAUDE*` variables (session id, messaging socket) and `MCP_CONNECTION_NONBLOCKING`. Unset them.
- Pin the model, effort, Claude Code version (`DISABLE_AUTOUPDATER=1`) and cache TTL.
- Turn off background requests: prompt suggestions, session recap, idle compaction.
- The docs page "Debug your configuration" describes a clean-configuration test.
