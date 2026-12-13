"""查看线上系统。无参数时只读配置。run 和 push 会产生正式业务操作。"""

import argparse
import json
import sys

from config import v7


def status():
    """只报告配置，不把预期命令当成平台运行记录。"""
    return {
        "system": "P01",
        "profile": v7.online_snapshot()["profile"],
        "legacy_profile": v7.RULE_PROFILE,
        "effective_date": v7.online_snapshot()["effective_date"],
        "sha256": v7.online_snapshot()["sha256"],
        "tasks": [
            {"time": row["time"], "cmd": row["cmd"]}
            for row in v7.SCHEDULE
            if not row.get("paper_only")
        ],
    }


def main():
    if sys.argv[1:2] and sys.argv[1] in {"run", "push", "doctor", "schedule"}:
        from .p01.quant_v7 import main as dispatch

        return dispatch()
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="schedule 查看全部预期任务，doctor 诊断环境，run 运行每日流程，push 重推已归档结果。",
    )
    parser.add_argument("--json", action="store_true", help="输出只读配置摘要")
    args = parser.parse_args()
    info = status()
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(
            f"本机线上目标 · {info['system']}  {info['profile']}  自 {info['effective_date']} 收盘信号生效"
        )
        print(f"参数指纹  {info['sha256']}")
        print("预期任务（实际启停与运行结果查调度平台）")
        for task in info["tasks"]:
            print(f"  {task['time']}  {task['cmd']}")
        print("操作与风险见 online/README.md。研究目录用 python -m research 查看。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
