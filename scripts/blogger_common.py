"""博主推荐追踪兼容入口。执行实现见 research/blogger/blogger_common.py。"""

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from research.blogger import blogger_common as _impl

sys.modules[__name__] = _impl
