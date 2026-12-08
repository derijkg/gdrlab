"""Session handoff: save working state before /clear or compaction and restore it after. Stdlib only.

This file is vendored verbatim into the plugin as claude/hooks/gdr_handoff.py (the hooks run under a
bare `python` that may not have gdr installed); tests/test_handoff.py fails if the two copies differ.
Only `working_set` needs the gdr package, and imports it lazily.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

HANDOFF_DIR = Path('.claude') / 'handoff'
HANDOFF_FILE = 'HANDOFF.md'
AUTO_FILE = 'auto.md'
SUMMARY_FILE = 'compact-summary.md'

SECTIONS: tuple[str, ...] = ('Goal', 'Next step', 'Dead ends', 'Pending', 'Decisions', 'State', 'Files', 'Open questions')
CORE: tuple[str, ...] = SECTIONS[:4]
REQUIRED: tuple[str, ...] = ('Goal', 'Next step')
MAX_LINES = 100
MAX_CHARS = 8000
SHOW_CHARS = 6000
STALE_DAYS = 7
PROMPT_CHARS = 300
ASSISTANT_CHARS = 1500

STAMP_RE = re.compile(r'^<!-- gdr-handoff: (.*?) -->[ \t]*\r?\n?', re.MULTILINE)
ANCHOR_RE = re.compile(r'`([\w./\\-]+\.py)::([\w.]+)`')
TAG_RE = re.compile(
    r'<(ide_opened_file|ide_selection|system-reminder|local-command-caveat|local-command-stdout|command-name|command-message|command-args)>.*?</\1>',
    re.DOTALL,
)
COMPACT_INSTRUCTIONS = (
    'When summarizing, preserve verbatim: (1) decisions with their reasons, including rejected options; '
    '(2) approaches that failed and why (dead ends); (3) the exact next step; (4) code anchors as path.py::symbol; '
    '(5) preferences and corrections the user stated this session. Drop tool output, file contents and '
    'exploration history: they can be re-read.'
)


class HandoffError(ValueError):
    """The handoff text failed validation; nothing was written."""


# --------------------------------------------------------------------------- git + paths


def _git(root: Path, *args: str, timeout: float = 3, strip: bool = True) -> str | None:
    try:
        proc = subprocess.run(
            ['git', *args], cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() if strip else proc.stdout.rstrip()


def project_root(cwd: Path | str | None = None) -> Path:
    """Git toplevel of ``cwd`` (default: the working directory), else ``cwd`` itself."""
    base = Path(cwd) if cwd else Path.cwd()
    top = _git(base, 'rev-parse', '--show-toplevel')
    return Path(top) if top else base


def handoff_dir(root: Path) -> Path:
    return root / HANDOFF_DIR


def _ensure_dir(root: Path) -> Path:
    folder = handoff_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    ignore = folder / '.gitignore'
    if not ignore.exists():
        ignore.write_text('# gdr handoff state is per-machine\n*\n', encoding='utf-8')
    return folder


def _status_paths(root: Path) -> list[str]:
    out = _git(root, 'status', '--porcelain', strip=False)  # leading space is part of the XY status code
    paths: list[str] = []
    for line in (out or '').splitlines():
        path = line[3:].split(' -> ')[-1].strip().strip('"')
        if path:
            paths.append(path)
    return paths


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return float('inf')  # deleted counts as changed


@dataclass
class GitFacts:
    branch: str | None
    head: str | None
    uncommitted: list[str]
    commits_since: int | None = None
    changed_since: set[str] = field(default_factory=set)
    since_missing: bool = False


def git_facts(root: Path, since: str | None = None, written: float | None = None) -> GitFacts:
    """Live git state. With ``since`` (a commit): commits and files changed after it, plus uncommitted files
    modified after ``written`` (epoch seconds; all uncommitted files if None)."""
    facts = GitFacts(_git(root, 'branch', '--show-current') or None, _git(root, 'rev-parse', '--short', 'HEAD'), _status_paths(root))
    facts.changed_since = {p for p in facts.uncommitted if written is None or _mtime(root / p) > written}
    if since:
        count = _git(root, 'rev-list', '--count', f'{since}..HEAD')
        if count is None:
            facts.since_missing = True
        else:
            facts.commits_since = int(count)
            names = _git(root, 'diff', '--name-only', f'{since}..HEAD') or ''
            facts.changed_since |= {n.strip() for n in names.splitlines() if n.strip()}
    return facts


# --------------------------------------------------------------------------- parsing


@dataclass
class Handoff:
    title: str
    stamp: dict[str, str]
    sections: dict[str, str]
    unknown: list[str]

    def anchors(self) -> list[tuple[str, str]]:
        seen: dict[tuple[str, str], None] = {}
        for body in self.sections.values():
            for path, symbol in ANCHOR_RE.findall(body):
                seen[(path.replace('\\', '/'), symbol)] = None
        return list(seen)


def canonical_section(heading: str) -> str | None:
    low = heading.strip().lower()
    return next((name for name in SECTIONS if low.startswith(name.lower())), None)


def _split_stamp(text: str) -> tuple[dict[str, str], str]:
    match = STAMP_RE.search(text)
    if not match:
        return {}, text
    stamp = dict(part.split('=', 1) for part in match.group(1).split() if '=' in part)
    return stamp, text[: match.start()] + text[match.end() :]


def parse_handoff(text: str) -> Handoff:
    stamp, body = _split_stamp(text)
    title = ''
    sections: dict[str, str] = {}
    unknown: list[str] = []
    current: str | None = None
    buf: list[str] = []

    def flush() -> None:
        if current is not None:
            sections[current] = '\n'.join(buf).strip()

    for line in body.splitlines():
        if line.startswith('# ') and not title and current is None:
            title = line[2:].strip()
            title = title[len('handoff:') :].strip() if title.lower().startswith('handoff:') else title
            continue
        if line.startswith('## '):
            flush()
            heading = line[3:].strip()
            current = canonical_section(heading) or heading
            if canonical_section(heading) is None:
                unknown.append(heading)
            buf = []
            continue
        if current is not None:
            buf.append(line)
    flush()
    return Handoff(title, stamp, sections, unknown)


def _defines(stmt: ast.stmt, name: str) -> bool:
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return stmt.name == name
    if isinstance(stmt, ast.Assign):
        return any(isinstance(t, ast.Name) and t.id == name for t in stmt.targets)
    return isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == name


def find_symbol(path: Path, symbol: str) -> tuple[int | None, str | None]:
    """Line of ``symbol`` (``func``, ``Class``, ``Class.method`` or a module constant) in ``path``, or a problem."""
    if not path.is_file():
        return None, 'file missing'
    try:
        tree = ast.parse(path.read_text(encoding='utf-8', errors='replace'))
    except SyntaxError as exc:
        return None, f'syntax error: {exc.msg}'
    body: list[ast.stmt] = tree.body
    node: ast.stmt | None = None
    for part in symbol.split('.'):
        node = next((stmt for stmt in body if _defines(stmt, part)), None)
        if node is None:
            return None, 'symbol not found'
        body = list(getattr(node, 'body', []))
    return (node.lineno if node is not None else None), None


# --------------------------------------------------------------------------- validation + writing


@dataclass
class Validation:
    handoff: Handoff
    problems: list[str]
    warnings: list[str]


def validate(text: str, root: Path) -> Validation:
    _, body = _split_stamp(text)
    handoff = parse_handoff(body)
    problems: list[str] = []
    warnings: list[str] = []
    if not handoff.title:
        problems.append('missing a "# Handoff: <task>" title line')
    for name in REQUIRED:
        if not handoff.sections.get(name):
            problems.append(f'missing or empty required section "## {name}"')
    lines = body.strip().count('\n') + 1
    if lines > MAX_LINES or len(body) > MAX_CHARS:
        problems.append(f'too long: {lines} lines / {len(body)} chars (limit {MAX_LINES} lines / {MAX_CHARS} chars); condense')
    if handoff.unknown:
        warnings.append(f'unknown sections (kept, but not in the template): {", ".join(handoff.unknown)}')
    anchors = handoff.anchors()
    for path, symbol in anchors:
        _, problem = find_symbol(root / path, symbol)
        if problem:
            warnings.append(f'anchor `{path}::{symbol}`: {problem}')
    if not anchors:
        warnings.append('no `path.py::symbol` anchors: add them for code the next session must find')
    return Validation(handoff, problems, warnings)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec='minutes')


def write_handoff(text: str, root: Path) -> tuple[Path, Validation]:
    """Validate, stamp with time/branch/HEAD, and write HANDOFF.md. Raises HandoffError (writing nothing) on problems."""
    result = validate(text, root)
    if result.problems:
        raise HandoffError('handoff not written:\n' + '\n'.join(f'  - {p}' for p in result.problems))
    facts = git_facts(root)
    stamp = f'<!-- gdr-handoff: written={_now()} branch={facts.branch or "-"} head={facts.head or "-"} -->'
    _, body = _split_stamp(text)
    target = _ensure_dir(root) / HANDOFF_FILE
    target.write_text(f'{stamp}\n{body.strip()}\n', encoding='utf-8')
    return target, result


# --------------------------------------------------------------------------- rendering


def _age(written: str | None) -> tuple[str, float | None, float | None]:
    """(display text, age in days, epoch seconds) of a stamp time."""
    if not written:
        return 'unknown time', None, None
    try:
        then = datetime.fromisoformat(written)
    except ValueError:
        return written, None, None
    now = datetime.now(then.tzinfo) if then.tzinfo else datetime.now()
    seconds = max((now - then).total_seconds(), 0)
    if seconds < 3600:
        text = f'{int(seconds // 60)}m ago'
    elif seconds < 86400:
        text = f'{int(seconds // 3600)}h ago'
    else:
        text = f'{int(seconds // 86400)}d ago'
    return f'{then.strftime("%Y-%m-%d %H:%M")} ({text})', seconds / 86400, then.timestamp()


def _annotate_anchors(body: str, root: Path, problems: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        path, symbol = match.group(1).replace('\\', '/'), match.group(2)
        line, problem = find_symbol(root / path, symbol)
        if problem:
            problems[f'{path}::{symbol}'] = problem
            return f'{match.group(0)} (NOT FOUND)'
        return f'{match.group(0)} (L{line})'

    return ANCHOR_RE.sub(repl, body)


def _cap(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    cut = text.rfind('\n', 0, max_chars)
    return text[: cut if cut > 0 else max_chars] + f'\n... [truncated at {max_chars} chars: use --section]'


def _load(root: Path) -> Handoff | None:
    path = handoff_dir(root) / HANDOFF_FILE
    return parse_handoff(path.read_text(encoding='utf-8', errors='replace')) if path.is_file() else None


def _match_sections(handoff: Handoff, wanted: list[str]) -> tuple[list[str], list[str]]:
    found: list[str] = []
    missing: list[str] = []
    for want in wanted:
        low = want.strip().lower()
        hit = next((name for name in handoff.sections if name.lower().startswith(low)), None)
        (found if hit else missing).append(hit or want)
    return found, missing


def render_show(root: Path, sections: list[str] | None = None, full: bool = False, max_chars: int = SHOW_CHARS) -> str:
    """Handoff core (or chosen sections) under a live git header, with anchors resolved to current lines."""
    handoff = _load(root)
    if handoff is None:
        auto = handoff_dir(root) / AUTO_FILE
        hint = f' A pre-compaction snapshot exists: {auto.relative_to(root).as_posix()}' if auto.is_file() else ''
        return f'No handoff at {(HANDOFF_DIR / HANDOFF_FILE).as_posix()}. Write one with /handoff.{hint}'
    written, age_days, epoch = _age(handoff.stamp.get('written'))
    since = handoff.stamp.get('head')
    facts = git_facts(root, since if since and since != '-' else None, epoch)
    now = f'now {facts.branch or "-"} @ {facts.head or "-"}'
    if facts.commits_since is not None:
        now += f', {facts.commits_since} commit(s) since'
    if facts.uncommitted:
        now += f', {len(facts.uncommitted)} uncommitted file(s)'
    out = [f'# Handoff: {handoff.title}', f'[written {written} on {handoff.stamp.get("branch", "-")} @ {since or "-"} | {now}]']
    if handoff.stamp.get('branch') not in (None, '-', facts.branch):
        out.append(f'WARN: written on branch {handoff.stamp.get("branch")}, current branch is {facts.branch}')
    if age_days is not None and age_days > STALE_DAYS:
        out.append(f'WARN: older than {STALE_DAYS} days; verify before relying on it')
    if facts.since_missing:
        out.append(f'WARN: handoff commit {since} not found (rebased?); cannot tell what changed since')
    changed = sorted({path for path, _ in handoff.anchors()} & facts.changed_since)
    if changed:
        out.append(f'WARN: anchored files changed since the handoff: {", ".join(changed)}. Re-verify claims about them.')
    if sections:
        chosen, missing = _match_sections(handoff, sections)
        if missing:
            out.append(f'WARN: no section matching: {", ".join(missing)} (have: {", ".join(handoff.sections)})')
    else:
        chosen = list(handoff.sections) if full else [name for name in CORE if name in handoff.sections]
    problems: dict[str, str] = {}
    for name in chosen:
        out += ['', f'## {name}', _annotate_anchors(handoff.sections[name], root, problems)]
    if problems:
        out.insert(2, 'WARN: anchors not found: ' + ', '.join(f'{a} ({p})' for a, p in problems.items()))
    rest = [f'{name.lower()} ({handoff.sections[name].count(chr(10)) + 1} lines)' for name in handoff.sections if name not in chosen]
    footer = ['']
    if rest:
        footer.append(f'more: gdr handoff show --section <name>: {", ".join(rest)}')
    footer.append('code changed on this branch: gdr handoff working-set')
    return _cap('\n'.join(out), max_chars - 200) + '\n' + '\n'.join(footer)


def render_pointer(root: Path) -> str | None:
    """One line for a fresh session: what handoff exists and how to load it."""
    handoff = _load(root)
    if handoff is None:
        return None
    written, _, epoch = _age(handoff.stamp.get('written'))
    since = handoff.stamp.get('head')
    facts = git_facts(root, since if since and since != '-' else None, epoch)
    bits: list[str] = []
    if facts.commits_since is not None:
        bits.append(f'{facts.commits_since} commit(s) since')
    changed = {path for path, _ in handoff.anchors()} & facts.changed_since
    if changed:
        bits.append(f'{len(changed)} anchored file(s) changed')
    branch = handoff.stamp.get('branch', '-')
    if branch not in ('-', facts.branch):
        bits.append(f'written on {branch}, now on {facts.branch}')
    extra = f' ({"; ".join(bits)})' if bits else ''
    return f'[gdr] Handoff "{handoff.title}" from {written} on {branch}{extra}. If the user continues that work, load it: gdr handoff show'


# --------------------------------------------------------------------------- transcript + snapshot


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(str(b.get('text', '')) for b in content if isinstance(b, dict) and b.get('type') == 'text')
    return ''


def read_transcript(path: Path, n_prompts: int = 5) -> tuple[list[str], str, list[str]]:
    """Last ``n_prompts`` user prompts (IDE/system tags stripped), the last assistant text, and notes on skipped lines."""
    prompts: deque[str] = deque(maxlen=n_prompts)
    last_assistant = ''
    bad = 0
    notes: list[str] = []
    try:
        with path.open(encoding='utf-8', errors='replace') as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                if not isinstance(rec, dict) or rec.get('isSidechain') or rec.get('isMeta'):
                    continue
                msg = rec.get('message')
                if not isinstance(msg, dict):
                    continue
                if rec.get('type') == 'user' and msg.get('role') == 'user':
                    text = TAG_RE.sub('', _text_of(msg.get('content'))).strip()
                    if text:
                        prompts.append(text if len(text) <= PROMPT_CHARS else text[:PROMPT_CHARS] + ' [...]')
                elif rec.get('type') == 'assistant':
                    text = _text_of(msg.get('content')).strip()
                    if text:
                        last_assistant = text
    except OSError as exc:
        notes.append(f'transcript unreadable: {exc}')
    if bad:
        notes.append(f'{bad} unparseable transcript line(s) skipped')
    if len(last_assistant) > ASSISTANT_CHARS:
        last_assistant = last_assistant[:ASSISTANT_CHARS] + ' [...]'
    return list(prompts), last_assistant, notes


def render_snapshot(root: Path, transcript: Path | None = None, n_prompts: int = 5) -> str:
    facts = git_facts(root)
    out = [f'# Auto snapshot (pre-compaction) {_now()}', '', '## Git', f'branch {facts.branch or "-"} @ {facts.head or "-"}']
    log = _git(root, 'log', '--oneline', '-5')
    out.append('recent commits:\n' + (log or '(none / not a git repo)'))
    if facts.uncommitted:
        shown = facts.uncommitted[:30]
        more = f'\n  ... {len(facts.uncommitted) - 30} more' if len(facts.uncommitted) > 30 else ''
        out.append('uncommitted:\n' + '\n'.join(f'  {p}' for p in shown) + more)
    notes: list[str] = []
    if transcript is not None:
        prompts, last_assistant, notes = read_transcript(transcript, n_prompts)
        out += ['', '## Recent user prompts (oldest first)', *(f'- {p}' for p in prompts)]
        if last_assistant:
            out += ['', '## Last assistant message', last_assistant]
    if notes:
        out += ['', '## Notes', *(f'- {n}' for n in notes)]
    return '\n'.join(out) + '\n'


def save_snapshot(root: Path, transcript: Path | None = None) -> Path:
    target = _ensure_dir(root) / AUTO_FILE
    target.write_text(render_snapshot(root, transcript), encoding='utf-8')
    return target


# --------------------------------------------------------------------------- status line


def render_status(data: dict[str, Any], warn: int = 60, crit: int = 75) -> str:
    """Status line: model, branch, context %, handoff age. Context % turns yellow at ``warn``, red at ``crit``."""
    model = (data.get('model') or {}).get('display_name') or ''
    cwd = (data.get('workspace') or {}).get('current_dir') or data.get('cwd') or os.getcwd()
    parts = [p for p in (model, _git(Path(cwd), 'branch', '--show-current', timeout=1)) if p]
    pct = (data.get('context_window') or {}).get('used_percentage')
    if isinstance(pct, (int, float)):
        label = f'ctx {int(pct)}%'
        if pct >= crit:
            label = f'\033[31m{label} -> /handoff\033[0m'
        elif pct >= warn:
            label = f'\033[33m{label}\033[0m'
        parts.append(label)
    handoff = handoff_dir(project_root(cwd)) / HANDOFF_FILE
    if handoff.is_file():
        minutes = (datetime.now().timestamp() - handoff.stat().st_mtime) / 60
        parts.append(f'handoff {int(minutes)}m' if minutes < 120 else f'handoff {int(minutes // 60)}h' if minutes < 2880 else f'handoff {int(minutes // 1440)}d')
    return ' | '.join(parts)


# --------------------------------------------------------------------------- hook entry (plugin)


def run_hook(payload: dict[str, Any]) -> str:
    """Handle a SessionStart / PreCompact / PostCompact payload; return text for stdout ('' for none)."""
    event = payload.get('hook_event_name')
    root = project_root(payload.get('cwd'))
    in_project = handoff_dir(root).is_dir() or _git(root, 'rev-parse', '--git-dir') is not None
    if event == 'SessionStart':
        source = payload.get('source')
        if source == 'startup':
            return render_pointer(root) or ''
        if source in ('clear', 'compact') and (handoff_dir(root) / HANDOFF_FILE).is_file():
            return render_show(root)
        if source == 'clear' and (handoff_dir(root) / AUTO_FILE).is_file():
            return f'[gdr] No handoff, but a pre-compaction snapshot exists: {(HANDOFF_DIR / AUTO_FILE).as_posix()}'
        return ''
    if event == 'PreCompact':
        if in_project:
            transcript = payload.get('transcript_path')
            save_snapshot(root, Path(transcript) if transcript else None)
        return COMPACT_INSTRUCTIONS
    if event == 'PostCompact':
        summary = payload.get('compact_summary')
        if in_project and isinstance(summary, str) and summary.strip():
            (_ensure_dir(root) / SUMMARY_FILE).write_text(f'# Compaction summary {_now()}\n\n{summary.strip()}\n', encoding='utf-8')
        return ''
    return ''


def hook_main() -> int:
    """Plugin hook entry: JSON payload on stdin, context on stdout. Fails open (exit 0) on any error."""
    try:
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8')  # pyright: ignore[reportAttributeAccessIssue]
        out = run_hook(json.load(sys.stdin))
    except Exception as exc:  # a hook must never break the session
        print(f'gdr handoff hook skipped: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 0
    if out:
        print(out)
    return 0


# --------------------------------------------------------------------------- CLI (gdr handoff ...)


def _root(root: Path | None) -> Path:
    return Path(root).resolve() if root is not None else project_root()


def show(
    section: Annotated[list[str] | None, 'Sections to print (prefix match, e.g. decisions); default: the core sections'] = None,
    full: Annotated[bool, 'Print every section'] = False,
    max_chars: Annotated[int, 'Hard cap on printed characters'] = SHOW_CHARS,
    root: Annotated[Path | None, 'Override detected project root'] = None,
) -> None:
    """Print the handoff (core sections by default) under live git facts; anchors resolved to current lines."""
    print(render_show(_root(root), section, full, max_chars))


def write(
    source: Annotated[str, 'Markdown file with the handoff, or - for stdin'],
    /,
    root: Annotated[Path | None, 'Override detected project root'] = None,
) -> None:
    """Validate, stamp (time, branch, HEAD) and save the handoff to .claude/handoff/HANDOFF.md."""
    text = sys.stdin.read() if source == '-' else Path(source).read_text(encoding='utf-8')
    try:
        target, result = write_handoff(text, _root(root))
    except HandoffError as exc:
        raise SystemExit(str(exc)) from None
    lines = text.strip().count('\n') + 1
    print(f'wrote {target} ({lines} lines, {len(result.handoff.anchors())} anchor(s))')
    for warning in result.warnings:
        print(f'WARN: {warning}')


def working_set(
    base: Annotated[str | None, 'Compare against this ref (default: merge-base with main/master, else the handoff commit)'] = None,
    max_chars: Annotated[int, 'Hard cap on printed characters'] = 6000,
    root: Annotated[Path | None, 'Override detected project root'] = None,
) -> None:
    """Outline (gdr map) of only the Python files changed on this branch plus uncommitted ones."""
    from gdr.tools.export import build_linkage_graph, get_all_valid_files
    from gdr.tools.map import render_map

    root_dir = _root(root)
    ref = base
    if ref is None:
        for trunk in ('main', 'master'):
            merge_base = _git(root_dir, 'merge-base', 'HEAD', trunk)
            if merge_base and merge_base != _git(root_dir, 'rev-parse', 'HEAD'):
                ref = merge_base
                break
    if ref is None:
        handoff = _load(root_dir)
        head = handoff.stamp.get('head') if handoff else None
        ref = head if head and head != '-' else None
    changed = set(_status_paths(root_dir))
    if ref:
        changed |= {n for n in (_git(root_dir, 'diff', '--name-only', f'{ref}..HEAD') or '').splitlines() if n}
    if not changed:
        print(f'No changed files (base {ref or "none"}).')
        return
    wanted = {(root_dir / p).resolve() for p in changed}
    py_files = [f for f in get_all_valid_files(root_dir, include_tests=True) if f.suffix == '.py']
    selected = sorted(f for f in py_files if f.resolve() in wanted)
    others = sorted(p for p in changed if not p.endswith('.py'))
    header = f'working set vs {ref or "uncommitted only"}: {len(selected)} python file(s)'
    if others:
        header += f'; other changed: {", ".join(others[:15])}' + (' ...' if len(others) > 15 else '')
    body = ''
    if selected:
        signatures, forward, reverse = build_linkage_graph(root_dir, py_files)
        body = render_map(selected, root_dir, signatures, forward, reverse)
    print(_cap(f'{header}\n{body}'.rstrip(), max_chars))


def snapshot(
    transcript: Annotated[Path | None, 'Session transcript (.jsonl) to pull recent prompts from'] = None,
    root: Annotated[Path | None, 'Override detected project root'] = None,
) -> None:
    """Save git facts (and recent prompts) to .claude/handoff/auto.md, as the PreCompact hook does."""
    print(f'wrote {save_snapshot(_root(root), transcript)}')


def status_line(
    warn: Annotated[int, 'Context % at which to turn yellow'] = 60,
    crit: Annotated[int, 'Context % at which to turn red and suggest /handoff'] = 75,
) -> None:
    """Status line command: reads Claude Code's status JSON on stdin."""
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(f'gdr status: bad input ({exc.msg})')
        return
    print(render_status(data if isinstance(data, dict) else {}, warn, crit))


def main(argv: list[str] | None = None, prog: str = 'gdr handoff') -> None:
    from gdr.core.cli import auto_cli

    auto_cli([show, write, working_set, snapshot, status_line], prog=prog, argv=argv)


if __name__ == '__main__':
    main()
