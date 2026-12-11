"""SessionStart / PreCompact hook: restore the session handoff and steer compaction summaries.

Logic lives in gdr_handoff.py, a verbatim copy of src/gdr/tools/handoff.py (stdlib only), so this
runs under any python without gdr installed. Fails open.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gdr_handoff import hook_main

if __name__ == '__main__':
    sys.exit(hook_main())
