"""尾盘回马枪纸面观察兼容入口。执行实现见 research/huimaqiang/huimaqiang_scan.py。"""

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from research.huimaqiang import huimaqiang_scan as _impl

if __name__ == "__main__":
    raise SystemExit(_impl.main())
else:
    sys.modules[__name__] = _impl
