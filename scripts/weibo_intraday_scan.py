"""博主推荐追踪兼容入口。执行实现见 research/blogger/weibo_intraday_scan.py。"""

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from research.blogger import weibo_intraday_scan as _impl

if __name__ == "__main__":
    _impl.main()
else:
    sys.modules[__name__] = _impl
