"""复核原生参数在相同冻结输入下是否还原历史交易。

本脚本固定 legacy 行业、概念和预热，仅检查历史兼容性。
当前 doctor 命令以信号时点为准，另见 research.rebuild.p01_timing。

用法：
  python -m research.p01.attr_doctor_parity            # 用缓存里的产物，缺则现跑
  python -m research.p01.attr_doctor_parity --rerun    # 强制重跑裸内核（约 2~3 分钟）
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

OUT = ROOT / "reports/credibility_20261212/legacy_native.json"
BASE = ROOT / "reports/v7_base_latest.json"
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
END = "20261204"      # 与基准同窗口；不用 latest，否则窗口本身就不同


def run_plain_kernel() -> None:
    """原生六规则采用配置，不重复拼接参数。"""
    from config import v7 as V7
    cmd = V7.as_command(cache=CACHE, out=OUT.relative_to(ROOT).as_posix(), end=END, legacy=True)
    cmd += " --industry-etf-cache data/etf/industry_etf_qfq_20261204.pkl"
    # ★ 必须用参数列表：as_command() 里含中文/引号的选项在 cmd.exe 下会被拆错
    #   （实测 `--disable-sell-rules 'a,b'` 会被当成两个参数并直接报未知规则）。
    res = subprocess.run(shlex.split(cmd), cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    if res.returncode:
        raise RuntimeError(f"裸内核失败 rc={res.returncode}: {res.stderr[-400:]}")


def summarize() -> int:
    plain = json.loads(OUT.read_text(encoding="utf-8"))
    base = json.loads(BASE.read_text(encoding="utf-8"))
    kp = {(t["d"], t["c"]) for t in plain["trades"]}
    kb = {(t["d"], t["c"]) for t in base["trades"]}
    print(f"{'':14}{'笔数':>6}{'毛累计':>13}{'净累计':>13}{'已实现回撤':>12}{'胜率':>9}")
    for name, d in (("历史原生参数", plain), ("真基准(harness)", base)):
        print(f"{name:14}{d['n']:>6}{d['cum']:>12.2f}%{d['net_cum']:>12.2f}%"
              f"{d['mdd']:>11.2f}%{d['win']:>8.2f}%")
    print()
    print(f"逐笔交集 {len(kp & kb)} 笔｜仅裸内核有 {len(kp - kb)} 笔｜仅基准有 {len(kb - kp)} 笔"
          f"｜差异合计 **{len(kp ^ kb)}** 笔")
    matched = all(plain.get(k) == base.get(k) for k in ("trades", "open_positions", "net_cum"))
    print(f"历史原生参数与冻结基准逐笔、期末持仓及净收益一致 {matched}")
    payload = dict(matched=matched, plain={k: plain[k] for k in ("n", "cum", "net_cum", "mdd", "win")},
                   base={k: base[k] for k in ("n", "cum", "net_cum", "mdd", "win")},
                   only_plain=len(kp - kb), only_base=len(kb - kp),
                   diff_lots=len(kp ^ kb), net_gap_pp=base["net_cum"] - plain["net_cum"])
    path = ROOT / "reports/doctor_parity.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写 {path.relative_to(ROOT)}")
    return 0 if matched else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rerun", action="store_true", help="强制重跑裸内核")
    args = ap.parse_args()
    meta = json.loads(OUT.read_bytes()).get("meta", {}) if OUT.exists() else {}
    if args.rerun or Path(meta.get("cache", "")) != Path(CACHE) or "rotation" not in meta:
        run_plain_kernel()
    return summarize()


if __name__ == "__main__":
    raise SystemExit(main())
