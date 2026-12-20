"""项目线上入口指向 A21337 GH45，默认只读。"""

from .a21337.cli import main, status as status

if __name__ == "__main__":
    raise SystemExit(main())
