"""只读核对原第 5 项日线和单角色分钟快照。新多角色试验请用 python -m research.p01.roles。"""

import argparse
import json

from .compare import PERIODS, compare, observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        nargs="?",
        default="overview",
        choices=["overview", "compare", "intraday", "validate"],
    )
    parser.add_argument(
        "--period", choices=PERIODS, default="full", help="同成本日线账户区间"
    )
    parser.add_argument("--json", action="store_true", help="输出摘要数据")
    args = parser.parse_args()
    if args.mode == "validate":
        if args.json or args.period != "full":
            parser.error("validate 只校验冻结资料，不接受区间或 JSON 输出选项")
        from research.subjective.corelab.integrity import validate

        validate()
        return 0
    if args.mode == "intraday" and args.period != "full":
        parser.error("分钟证据有独立区间，--period 仅用于日线账户")
    data = {}
    try:
        if args.mode != "intraday":
            data["daily"] = compare(args.period)
        if args.mode != "compare":
            data["intraday"] = observed()
    except (OSError, KeyError, ValueError) as exc:
        parser.error(f"无法核对本机证据，详见 research/concept_roles/README.md。{exc}")
    if args.json:
        print(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2))
        return 0
    print("第 5 项及单角色分钟旧档。新多角色试验请查 python -m research.p01.roles")
    if "daily" in data:
        daily = data["daily"]
        print(
            f"日线账户  {daily['start']}–{daily['end']}  {daily['sessions']} 日  往返 {daily['cost_pct']}%"
        )
        for row in daily["accounts"]:
            win = "无平仓" if row["win_pct"] is None else f"{row['win_pct']:.2f}%"
            print(
                f"{row['title']}  平仓 {row['closed']}  胜率 {win}  收益 {row['return_pct']:+.2f}%"
                f"  最大回撤 {row['drawdown_pct']:.2f}%  期初/末持仓 {row['carry_in']}/{row['open_end']}"
            )
        print("连续账户含跨期持仓。均衡、周五方案经事后筛选，事前冻结方案未通过复核。")
    if "intraday" in data:
        minute = data["intraday"]
        print(f"已观测成员分钟事件  {minute['start']}–{minute['end']}  不计入日线账户")
        for key, title in (("touch", "回踩"), ("confirm", "确认")):
            row = minute["events"][key]
            print(
                f"{title}  完成 {row['n']}  未决 {row['unresolved']}  胜率 {row['win']}%  笔均 {row['mean']}%"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
