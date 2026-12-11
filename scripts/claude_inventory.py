"""Print a keys-only inventory of Claude Code config and native state (no secret values, no transcript text)."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

HOME = Path.home()
CONFIG_ENV = os.environ.get('CLAUDE_CONFIG_DIR')
CLAUDE_DIR = Path(CONFIG_ENV) if CONFIG_ENV else HOME / '.claude'
GLOBAL_CONFIG = (CLAUDE_DIR if CONFIG_ENV else HOME) / '.claude.json'
MANAGED_DIRS = [Path('C:/ProgramData/ClaudeCode'), Path('C:/Program Files/ClaudeCode'), Path('/Library/Application Support/ClaudeCode'), Path('/etc/claude-code')]
# Strings print as <str> unless the key is listed here: settings can hold tokens, URLs and shell commands.
SAFE_STRINGS = {'model', 'theme', 'defaultMode', 'outputStyle', 'autoUpdatesChannel', 'editorMode', 'preferredNotifChannel', 'type', 'scope', 'version',
                'forceLoginMethod', 'matcher', 'source', 'repo', 'lastUpdated', 'effortLevel', 'maxEffortLevel', 'autoCompactWindow',
                'promptCacheTtl', 'subagentPromptCacheTtl', 'claudeCode.preferredLocation', 'claudeCode.initialPermissionMode'}
KEYS_ONLY = {'env', 'mcpServers', 'oauthAccount'}
SHOW_LIST = {'additionalDirectories', 'enabledMcpjsonServers', 'disabledMcpjsonServers'}
SKIP_DIRS = {'.git', 'node_modules', '.venv', 'venv', 'trash', '__pycache__', '.ruff_cache'}
ENV_NAMES = re.compile(r'^(CLAUDE|ANTHROPIC|GDR|MCP|DISABLE_|MAX_THINKING|BASH_MAX|OTEL_)')
SHAPES = [(re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', re.IGNORECASE), '<id>'),
          (re.compile(r'agent-[0-9a-f]+'), 'agent-*'), (re.compile(r'toolu_\w+'), 'toolu_*'), (re.compile(r'[0-9a-f]{16,}'), '<hex>')]


def human(n: int) -> str:
    size = float(n)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if size < 1024:
            return f'{size:.0f}{unit}'
        size /= 1024
    return f'{size:.1f}TB'


def scalar(key: str, value: Any) -> str:
    if value is None or isinstance(value, (bool, int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return json.dumps(value) if key in SAFE_STRINGS else '<str>'
    if isinstance(value, list):
        return json.dumps(value) if key in SHOW_LIST else f'[{len(value)}]'
    if isinstance(value, dict):
        return f'{{{len(value)}}}'
    return f'<{type(value).__name__}>'


def walk(obj: Any, prefix: str = '', depth: int = 3) -> list[str]:
    """Key paths with safe values; env/MCP/account subtrees show key names only, hooks show events and matchers."""
    out: list[str] = []
    if not isinstance(obj, dict):
        return out
    for key, value in obj.items():
        path = f'{prefix}.{key}' if prefix else str(key)
        if key in KEYS_ONLY and isinstance(value, dict):
            out.append(f'{path}: keys {sorted(value)}')
        elif key == 'hooks' and isinstance(value, dict):
            events = [f'{event}({"|".join(str(m.get("matcher") or "*") for m in entries if isinstance(m, dict))})'
                      for event, entries in value.items() if isinstance(entries, list)]
            out.append(f'{path}: {", ".join(events)}')
        elif isinstance(value, dict) and value and depth > 0:
            out.extend(walk(value, path, depth - 1))
        else:
            out.append(f'{path}: {scalar(str(key), value)}')
    return out


def find_keys(obj: Any, pattern: re.Pattern[str], prefix: str = '') -> list[str]:
    out: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f'{prefix}.{key}' if prefix else str(key)
            if pattern.search(str(key)):
                out.extend(walk(value, path, 2) if isinstance(value, dict) and value else [f'{path}: {scalar(str(key), value)}'])
            else:
                out.extend(find_keys(value, pattern, path))
    elif isinstance(obj, list):
        for i, item in enumerate(obj[:50]):
            out.extend(find_keys(item, pattern, f'{prefix}[{i}]'))
    return out


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        print(f'  ! {path}: unreadable ({type(exc).__name__})')
        return None


def dir_stats(path: Path) -> str:
    files = size = 0
    newest = 0.0
    for p in path.rglob('*'):
        if p.is_file():
            st = p.stat()
            files, size, newest = files + 1, size + st.st_size, max(newest, st.st_mtime)
    when = datetime.fromtimestamp(newest).strftime('%Y-%m-%d') if newest else '-'
    return f'{files} files, {human(size)}, newest {when}'


def file_note(path: Path) -> str:
    return f'{path} ({human(path.stat().st_size)}, ~{path.stat().st_size // 4} tok)' if path.is_file() else ''


def section(title: str) -> None:
    print(f'\n## {title}')


def show_settings(label: str, path: Path) -> Any:
    if not path.is_file():
        print(f'{label}: none')
        return None
    data = load_json(path)
    print(f'{label}: {path}')
    for line in walk(data):
        print(f'  {line}')
    return data


def show_global_config(root: Path) -> Any:
    data = load_json(GLOBAL_CONFIG) if GLOBAL_CONFIG.is_file() else None
    if not isinstance(data, dict):
        print(f'{GLOBAL_CONFIG}: none')
        return None
    print(f'{GLOBAL_CONFIG} ({human(GLOBAL_CONFIG.stat().st_size)}, {len(data)} top-level keys)')
    print('  values: ' + ', '.join(f'{k}={scalar(k, v)}' for k, v in data.items() if not isinstance(v, (dict, list))))
    print('  containers: ' + ', '.join(f'{k}{scalar(k, v)}' for k, v in data.items() if isinstance(v, (dict, list))))
    if isinstance(data.get('mcpServers'), dict):
        print(f'  mcpServers (user scope): {sorted(data["mcpServers"])}')
    projects = data.get('projects')
    if isinstance(projects, dict):
        mine = {k: v for k, v in projects.items() if str(k).replace('\\', '/').rstrip('/').lower() == root.as_posix().lower()}
        print(f'  projects: {len(projects)} entries; this project: {list(mine) or "none"}')
        for entry in mine.values():
            for line in walk(entry, '', 1):
                print(f'    {line}')
    return data


def show_plugins() -> None:
    pdir = CLAUDE_DIR / 'plugins'
    installed = load_json(pdir / 'installed_plugins.json') if (pdir / 'installed_plugins.json').is_file() else None
    plugins = installed.get('plugins', installed) if isinstance(installed, dict) else {}
    for name, entries in plugins.items() if isinstance(plugins, dict) else []:
        items = entries if isinstance(entries, list) else [entries]
        desc = '; '.join(', '.join(f'{k}={v}' for k, v in e.items() if k in ('scope', 'version')) for e in items if isinstance(e, dict))
        print(f'  installed {name}: {desc}')
    markets = load_json(pdir / 'known_marketplaces.json') if (pdir / 'known_marketplaces.json').is_file() else None
    if isinstance(markets, dict):
        print(f'  marketplaces: {sorted(markets)}')


def show_project_state(root: Path) -> None:
    slug = re.sub(r'[^A-Za-z0-9]', '-', str(root)).lower()
    projects = CLAUDE_DIR / 'projects'
    pdirs = [p for p in projects.iterdir() if p.name.lower() == slug] if projects.is_dir() else []
    for pdir in pdirs:
        shapes: Counter[str] = Counter()
        sizes: Counter[str] = Counter()
        for p in pdir.rglob('*'):
            if p.is_file():
                shape = p.relative_to(pdir).as_posix()
                for rx, repl in SHAPES:
                    shape = rx.sub(repl, shape)
                shapes[shape] += 1
                sizes[shape] += p.stat().st_size
        print(f'{pdir}:')
        for shape, n in sorted(shapes.items()):
            print(f'  {shape} x{n} ({human(sizes[shape])})')
        kinds: Counter[str] = Counter()
        compacted = bad = 0
        for transcript in pdir.glob('*.jsonl'):
            seen_compact = False
            with transcript.open(encoding='utf-8', errors='replace') as fh:
                for line in fh:
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        bad += 1
                        continue
                    if not isinstance(rec, dict):
                        bad += 1
                        continue
                    kind = str(rec.get('type')) + (f':{rec["subtype"]}' if rec.get('subtype') else '') + (':compact-summary' if rec.get('isCompactSummary') else '')
                    kinds[kind] += 1
                    seen_compact |= rec.get('subtype') == 'compact_boundary'
            compacted += seen_compact
        print(f'  transcript entry types: {dict(kinds.most_common())}')
        print(f'  sessions with a compaction: {compacted}; unparseable lines: {bad}')


def show_vscode() -> None:
    appdata = os.environ.get('APPDATA')
    paths = [Path(appdata) / name / 'User' / 'settings.json' for name in ('Code', 'Code - Insiders', 'Cursor')] if appdata else []
    paths += [HOME / '.config/Code/User/settings.json', HOME / 'Library/Application Support/Code/User/settings.json']
    for path in paths:
        if path.is_file():
            hits = re.findall(r'"(claude[\w.-]*)"\s*:\s*(true|false|-?\d+(?:\.\d+)?|"[^"]*"|\[|\{)', path.read_text(encoding='utf-8'), flags=re.IGNORECASE)
            shown = [f'{k}={v if not v.startswith(chr(34)) or k in SAFE_STRINGS else "<str>"}' if v not in ('[', '{') else f'{k}=<{"list" if v == "[" else "obj"}>'
                     for k, v in hits]
            print(f'{path}: ' + (', '.join(shown) or 'no claude* keys'))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd(), help='project root (default: cwd)')
    parser.add_argument('--grep', help='also list every config key matching this regex, e.g. compact')
    args = parser.parse_args()
    root: Path = args.root.resolve()
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')  # type: ignore[attr-defined]

    section('Managed (highest precedence)')
    found = [str(d / 'managed-settings.json') for d in MANAGED_DIRS if (d / 'managed-settings.json').is_file()]
    print(', '.join(found) or 'none')

    section('Settings (user < project < local)')
    configs = [show_settings('user', CLAUDE_DIR / 'settings.json'), show_settings('user local', CLAUDE_DIR / 'settings.local.json'),
               show_settings('project', root / '.claude/settings.json'), show_settings('local', root / '.claude/settings.local.json')]
    print(f'project .mcp.json: {"yes" if (root / ".mcp.json").is_file() else "none"}')

    section('Global config')
    configs.append(show_global_config(root))

    section('Instructions loaded into context (~4 chars/token)')
    for path in [CLAUDE_DIR / 'CLAUDE.md', *sorted(p for p in (CLAUDE_DIR / 'rules').glob('*.md'))]:
        if path.is_file():
            print(f'user: {file_note(path)}')
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath, name)
            if name in ('CLAUDE.md', 'CLAUDE.local.md') or (path.parent.name == 'rules' and path.parent.parent.name == '.claude'):
                print(f'project: {file_note(path)}')

    section('User-level extensions')
    for sub in ('skills', 'agents', 'commands', 'output-styles', 'rules'):
        path = CLAUDE_DIR / sub
        names = sorted(p.name for p in path.iterdir()) if path.is_dir() else []
        print(f'{sub}: {names or "none"}')
    show_plugins()

    section(f'Native state under {CLAUDE_DIR}')
    for child in sorted(CLAUDE_DIR.iterdir()):
        print(f'{child.name}{"/" if child.is_dir() else ""}: {dir_stats(child) if child.is_dir() else human(child.stat().st_size)}')

    section('This project')
    show_project_state(root)

    section('Environment variable names')
    print(', '.join(sorted(k for k in os.environ if ENV_NAMES.match(k))) or 'none')

    section('VS Code settings')
    show_vscode()

    if args.grep:
        section(f'Keys matching /{args.grep}/')
        pattern = re.compile(args.grep, re.IGNORECASE)
        for data in configs:
            for line in find_keys(data, pattern):
                print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
