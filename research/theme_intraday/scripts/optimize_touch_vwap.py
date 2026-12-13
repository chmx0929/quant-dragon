"""概念角色盘中研究兼容命令。实现见 research/concept_roles/intraday/optimize_touch_vwap.py。"""

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from research.concept_roles.intraday import optimize_touch_vwap as _impl

if __name__ == "__main__":
    _impl.main()
else:
    sys.modules[__name__] = _impl
