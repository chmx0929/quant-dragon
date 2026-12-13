"""P01 兼容入口。实现和参数说明见 online/p01/v7_shadow_account.py。"""

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from online.p01 import v7_shadow_account as _impl

sys.modules[__name__] = _impl
