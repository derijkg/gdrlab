"""Run the gdr bundled with the plugin, ahead of any gdr installed in the interpreter's environment."""
import sys
from pathlib import Path

# Explicit, because -I, -P or PYTHONSAFEPATH stop Python from adding this script's folder to sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
# find_project_root falls back to the script's location; that must not resolve to the plugin's own folder.
sys.argv[0] = 'gdr'

from gdr.main import main

main()
