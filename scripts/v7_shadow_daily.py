"""P01 兼容入口。实现和参数说明见 online/p01/v7_shadow_daily.py。"""

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from online.p01 import v7_shadow_daily as _impl

if __name__ == "__main__":
    _impl.main()
else:
    sys.modules[__name__] = _impl
