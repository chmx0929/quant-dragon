"""A21337 同群限价入口。run 收盘建档，push 盘前核验，sync 补表，replay 只读。"""

from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from online.a21337.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
