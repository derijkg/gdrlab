"""SessionStart / PreCompact / UserPromptSubmit hook: restore the session handoff, steer compaction summaries and
nudge at the context threshold.

The logic is gdr.tools.handoff in the plugin's lib/ (stdlib only), so this runs under any Python 3.10+ without gdr
installed. Fails open.
"""
from __future__ import annotations

import sys
from pathlib import Path

if __name__ == '__main__':
    if sys.version_info < (3, 10):  # noqa: UP036  (an older Python may run hooks; never block Claude Code)
        sys.exit(0)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
    from gdr.tools.handoff import hook_main
    sys.exit(hook_main())
