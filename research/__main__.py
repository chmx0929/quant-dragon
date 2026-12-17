"""列出策略研究的候选及结项记录。不读写行情、账本或远端平台。"""

import argparse
from dataclasses import asdict
import json

from .registry import DIRECTIONS, ongoing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--all", action="store_true", help="含停止选参、仅追踪和已结项的方向"
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()
    items = DIRECTIONS if args.all else ongoing()
    if args.json:
        print(json.dumps([asdict(d) for d in items], ensure_ascii=False, indent=2))
    else:
        print("策略研究 · 验证与归档目录，线上配置另查 python -m online")
        for item in items:
            print(f"  {item.title}（{item.status}）  {item.guide}\n    {item.purpose}")
        print("结项经验见 research/LESSONS.md。全部方向用 --all 查看。")
        print(
            "线上系统用 python -m online 查看。离线看板用 python -m research.dashboard 生成。"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
