"""SessionStart / PreCompact hook: restore the session handoff and steer compaction summaries.

Logic lives in gdr_handoff.py, a verbatim copy of src/gdr/tools/handoff.py (stdlib only), so this
runs under any python without gdr installed. Fails open.
"""
from __future__ import annotations

import sys
from pathlib import Path

if __name__ == '__main__':
    if sys.version_info < (3, 10):  # noqa: UP036  (an older Python may run hooks; never block Claude Code)
        sys.exit(0)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from gdr_handoff import hook_main
    sys.exit(hook_main())
