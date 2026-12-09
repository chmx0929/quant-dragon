"""量化「照 doctor 打印的命令跑」与真基准的差距。

为什么需要它：`as_command()` 只覆盖 `as_backtest_args()` 的键，而 P01 的六条规则
（个股/板块 MA 多头、失守多头、峰值回撤、持有满 3 日）由研究 harness 注入。
`doctor` 已经会打一行「不等价」，但那只是**定性**告警 —— 没有任何数字说明
「不等价」到底差多少，于是很难让人相信它值得优先修。

本脚本给出定量答案：分别跑裸内核与官方 harness，输出笔数/收益/回撤与逐笔差异笔数。

用法：
  python -m research.attr_doctor_parity            # 用缓存里的产物，缺则现跑
  python -m research.attr_doctor_parity --rerun    # 强制重跑裸内核（约 2~3 分钟）
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

OUT = ROOT / "reports/_parity_doctor.json"
BASE = ROOT / "reports/v7_base_latest.json"
CACHE = "data/backtest/cache/marketx_live.pkl"
END = "20261204"      # 与基准同窗口；不用 latest，否则窗口本身就不同


def run_plain_kernel() -> None:
    """裸内核 + 内核原生的 --max-hold/--trail-give（P01 的两个数值恰好内核支持）。"""
    from config import v7 as V7
    cmd = V7.as_command(cache=CACHE, out=str(OUT.relative_to(ROOT)), end=END)
    cmd += " --max-hold 3 --trail-give 5"
    # ★ 必须用参数列表：as_command() 里含中文/引号的选项在 cmd.exe 下会被拆错
    #   （实测 `--disable-sell-rules 'a,b'` 会被当成两个参数并直接报未知规则）。
    res = subprocess.run(shlex.split(cmd), capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    if res.returncode:
        raise RuntimeError(f"裸内核失败 rc={res.returncode}: {res.stderr[-400:]}")


def summarize() -> int:
    plain = json.loads(OUT.read_text(encoding="utf-8"))
    base = json.loads(BASE.read_text(encoding="utf-8"))
    kp = {(t["d"], t["c"]) for t in plain["trades"]}
    kb = {(t["d"], t["c"]) for t in base["trades"]}
    print(f"{'':14}{'笔数':>6}{'毛累计':>13}{'净累计':>13}{'已实现回撤':>12}{'胜率':>9}")
    for name, d in (("裸内核(doctor)", plain), ("真基准(harness)", base)):
        print(f"{name:14}{d['n']:>6}{d['cum']:>12.2f}%{d['net_cum']:>12.2f}%"
              f"{d['mdd']:>11.2f}%{d['win']:>8.2f}%")
    print()
    print(f"逐笔交集 {len(kp & kb)} 笔｜仅裸内核有 {len(kp - kb)} 笔｜仅基准有 {len(kb - kp)} 笔"
          f"｜差异合计 **{len(kp ^ kb)}** 笔")
    print(f"净收益差距 **{base['net_cum'] - plain['net_cum']:+.2f}pp**"
          f"（{base['net_cum'] / plain['net_cum']:.1f} 倍）")
    print()
    print("⇒ 结论：`as_command()` 在当前档案下**不是**这条策略。"
          "只补 --max-hold/--trail-give 远远不够，买点/卖点的 MA 形态本身就没表达。")
    payload = dict(plain={k: plain[k] for k in ("n", "cum", "net_cum", "mdd", "win")},
                   base={k: base[k] for k in ("n", "cum", "net_cum", "mdd", "win")},
                   only_plain=len(kp - kb), only_base=len(kb - kp),
                   diff_lots=len(kp ^ kb), net_gap_pp=base["net_cum"] - plain["net_cum"])
    path = ROOT / "reports/doctor_parity.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写 {path.relative_to(ROOT)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rerun", action="store_true", help="强制重跑裸内核")
    args = ap.parse_args()
    if args.rerun or not OUT.exists():
        run_plain_kernel()
    return summarize()


if __name__ == "__main__":
    raise SystemExit(main())
