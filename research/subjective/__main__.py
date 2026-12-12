"""运行一份主观研究方案。仅读离线缓存，写入独立研究目录。"""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from config import fees

from .backtest import simulate
from .market import ROOT, load_market
from .rules import validate


def report(data):
    def pct(n):
        return "暂无" if n is None else f"{n:+.3f}%"

    lines = [f"# 主观研究 · {data['idea']['id']}", "", data["idea"]["hypothesis"], "",
             "本次为单仓历史模拟。胜率按扣费严格盈利的平仓笔数计算，未平仓按最后可用价格估值。",
             "跨分界日持仓继续占用资金，笔均收益按平仓日分段，净值按交易日分段。",
             "买入限价为涨停价与可选高开放弃价中较低者减一分。盘前按限价含费锁定整手数，低开不加股。", "",
             "| 时段 | 平仓 | 净胜率 | 笔均净收益 | 累计净收益 | 日净值最大回撤 |",
             "|---|---:|---:|---:|---:|---:|"]
    for p in data["periods"].values():
        win = f"{p['win_pct']:.2f}%" if p["win_pct"] is not None else "暂无"
        lines.append(f"| {p['start']}–{p['end']} | {p['closed']} | {win} | {pct(p['mean_pct'])} "
                     f"| {pct(p['net_pct'])} | {p['dd_pct']:.2f}% |")
    lines += ["", f"期末持仓 {int(bool(data['open_position']))} 只，待买 {int(bool(data['pending_buy']))} 只。",
              "", "## 数据和执行", ""]
    if any(k.endswith(("_no_limits", "_no_factor", "_outside_limits", "_missing"))
           or k in {"carried_mark", "signal_incomplete"} for k in data["counters"]):
        lines.append("**有缺失数据或沿用估值的记录，先检查明细与覆盖率再解释收益。**")
    if data["counters"]:
        lines += ["", "买入被阻挡则取消，卖出被阻挡的每个交易日分别计数。", ""]
    else:
        lines.append("未记录过滤、缺价或买卖受阻。")
    lines.extend(f"- `{key}` 共 {n} 次" for key, n in sorted(data["counters"].items()))
    if data["trades"]:
        lines += ["", "## 已平仓交易（最多展示前 20 笔）", "",
                  "| 股票 | 信号日 | 买入日 | 股数 | 卖出信号 | 卖出日 | 扣费收益 |",
                  "|---|---|---|---:|---|---|---:|"]
        for lot in data["trades"][:20]:
            lines.append(f"| {lot['code']} | {lot['signal']['date']} | {lot['entry']} | {lot['shares']} "
                         f"| {lot['pending_exit']['date']} | {lot['exit']} | {pct(lot['net_pct'])} |")
    lines += ["", "完整条件、订单、逐笔记录、每日净值、估费参数和缓存清单见 [result.json](result.json)。",
              "按开盘价足量成交，未模拟排队和盘口容量。固定名单与手工日期可能带有事后选择偏差。"]
    return "\n".join(lines) + "\n"


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"方案字段重复 {key}")
        fields[key] = value
    return fields


def run(spec, explore=False):
    validate(spec)
    idea = json.dumps(spec, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    digest = hashlib.sha256(idea.encode()).hexdigest()
    data = simulate(spec, load_market(spec))
    data["idea_sha256"] = digest
    data["costs"] = {k: getattr(fees, k) for k in
                     ("SLIPPAGE", "STAMP_TAX", "TRANSFER_FEE_SH", "COMMISSION_MIN", "COMMISSION_RATE")}
    text = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)
    view = report(data)
    base = ROOT / ("artifacts" if explore else "reports") / "subjective"
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f")
    dest = base / f"{spec['id']}_{stamp}_{digest[:10]}"
    dest.mkdir(parents=True)
    (dest / "idea.json").write_text(idea, encoding="utf8")
    (dest / "result.json").write_text(text, encoding="utf8")
    (dest / "summary.md").write_text(view, encoding="utf8")
    return dest


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("idea", type=Path, help="一份 JSON 方案")
    cli.add_argument("--explore", action="store_true", help="写入 artifacts/subjective/，默认 reports/subjective/")
    args = cli.parse_args()
    try:
        spec = json.loads(args.idea.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
        dest = run(spec, args.explore)
    except (ValueError, OSError) as exc:
        cli.error(str(exc))
    print(dest / "summary.md")


if __name__ == "__main__":
    main()
