"""Run the gdr bundled with the plugin, ahead of any gdr installed in the interpreter's environment."""
import sys

if sys.version_info < (3, 10):  # noqa: UP036  (a launcher may find an older Python)
    sys.exit(f'gdr needs Python 3.10+, found {sys.version.split()[0]} at {sys.executable}. Set GDR_PYTHON to a newer '
             'interpreter, for example in the env block of .claude/settings.local.json.')

from pathlib import Path

# Explicit, because -I, -P or PYTHONSAFEPATH stop Python from adding this script's folder to sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
# find_project_root falls back to the script's location; that must not resolve to the plugin's own folder.
sys.argv[0] = 'gdr'

from gdr.main import main

main()
