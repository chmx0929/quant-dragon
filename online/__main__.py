"""项目线上入口固定指向 A21337，默认只读。"""

from .a21337.cli import main, status as status

if __name__ == "__main__":
    raise SystemExit(main())
