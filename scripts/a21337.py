"""GH45 同群限价入口。run 收盘，push 晨核，sync 仅补表，replay 只读。"""

from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from online.a21337.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
