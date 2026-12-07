#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘↔回测 **parity 校验**：同一天、同参数，两侧选出的候选必须一致。

为什么要有这个脚本（2026-12-06 审计 P0-4）
------------------------------------------
`quant_v7.py doctor` 只比对 **argparse 默认值**，不比对**结果**。于是 4 处已知分叉
（ST 用当前名 vs PIT 名、市值用 T-1 面板 vs 当日、概念池写死 50 vs 参数、
MA 有效窗口 7 vs `--entry-ma`）都能让「同一天实盘给 A、回测给 B」而测试全绿。
2026-12-05 的 D7（板块收益率单位漏 /100）四处同错、一致性检查查不出来，就是同一类问题。

做法
----
1. 以 `--date`（默认缓存最新日）为锚，取最近 `--window`（默认 262 = `config.START_TDAYS`）
   个交易日 —— 与 `pick_v7` 的默认取数窗口逐日相同，保证两边 `gain_since_low` 用的是
   同一个「近一年板块低点」。
2. 跑 `pick_v7.py --date D --out <tmp>`（独立进程，与生产同一条代码路径）。
3. 跑 `topdown_v9.py --start <D-261> --end D --dump-cands <tmp>`，参数全部取自
   `config.as_backtest_args()`（禁止手写）。
4. 比对：① 实盘 top1 是否等于回测当日 best；② 实盘 top10 是否全部出现在回测候选集里。

口径约定（必读）
----------------
· `--dump-cands` 导出的是 `(日期, 代码)` 二元组，**同一天最后一个元素 = 回测当日 best**
  （内核在循环末尾额外 append 一次 best）。本脚本依赖这个顺序，勿改格式。
· 两侧的候选集大小**不要求相等**：实盘产物只落 `candidates[:10]`，回测落全部。
  因此判据是「top1 相同」+「top10 ⊆ 回测候选集」，而不是集合相等。
· 差异必须要么修掉、要么写进 `--allow` 白名单并注明原因；**不允许静默放过**。

用法
----
    E:/anaconda3/python.exe scripts/parity_v7.py                # 最新日
    E:/anaconda3/python.exe scripts/parity_v7.py --date 20261204
    E:/anaconda3/python.exe scripts/parity_v7.py --allow 000001.SZ,600000.SH
退出码：0 一致；6 不一致；4 某一侧运行失败（先看 stderr，不要当成"策略差异"）。
"""
from __future__ import annotations

import argparse
import json
import pickle
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PY = r"E:/anaconda3/python.exe"


def _marketx_latest() -> tuple[Path, str]:
    p = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
    if not p.exists():
        cands = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))
        if not cands:
            raise SystemExit("无 marketx 缓存，无法做 parity")
        p = cands[-1]
    days = sorted(pickle.loads(p.read_bytes()))
    return p, days[-1]


def _run(cmd: list[str], tag: str) -> tuple[int, str]:
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    tail = ((r.stdout or "")[-800:] + "\n" + (r.stderr or "")[-800:]).strip()
    print(f"[{tag}] rc={r.returncode}\n{tail[-1200:]}\n", flush=True)
    return r.returncode, tail


def main() -> int:
    from config import v7 as V7

    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="")
    ap.add_argument("--cache", default="")
    ap.add_argument("--window", type=int, default=int(V7.START_TDAYS))
    ap.add_argument("--allow", default="", help="允许差异的代码（逗号分隔），必须同时说明原因")
    a = ap.parse_args()

    cache = Path(a.cache) if a.cache else None
    if cache is None:
        cache, latest = _marketx_latest()
    else:
        latest = sorted(pickle.loads(cache.read_bytes()))[-1]
    target = a.date or latest
    all_days = sorted(d for d in pickle.loads(cache.read_bytes()) if d <= target)
    if target not in all_days:
        print(f"[error] {target} 不在缓存内（最新 {latest}）", file=sys.stderr)
        return 4
    if len(all_days) < a.window:
        print(f"[error] 缓存仅有 {len(all_days)} 天 < window {a.window}", file=sys.stderr)
        return 4
    start = all_days[-a.window]
    allow = {x.strip() for x in a.allow.split(",") if x.strip()}
    # ★ 回测的窗口必须比锚点**多一天**：内核在最后一天 `if i + 1 >= n_d: continue`（没有次日
    #   开盘价就不买），锚点若是窗口末日，回测永远给不出候选 ⇒ 会伪造出"FAIL"。
    #   多给一天不影响任何指标：MA/量能/低点回看都只用 i 之前的数据，锚点索引与
    #   live 侧同为 window-1，`lo = max(0, i-250)` 也一致。
    later = sorted(d for d in pickle.loads(cache.read_bytes()) if d > target)
    if not later:
        print(f"[error] {target} 已是缓存最后一天：回测无法在该日买入（无次日开盘），"
              f"请换一个更早的日期做 parity", file=sys.stderr)
        return 4
    bt_end = later[0]

    tmp = Path(tempfile.mkdtemp(prefix="parity_v7_"))
    pick_out = tmp / "pick.json"
    cands_out = tmp / "cands.json"
    bt_out = tmp / "bt.json"

    # 1) 实盘侧（★ 必须同时给 --date 与 --end：只给 --date 时窗口仍锚在缓存最新日，
    #    与回测窗口错位 ⇒ 会伪造出"差异"）
    print("本项复核使用两侧原版行业、ETF 代理与概念成员口径。逐日成分及日常选股用时点数据另行复核。", flush=True)
    rc1, t1 = _run([PY, str(ROOT / "scripts" / "pick_v7.py"), "--date", target,
                    "--industry-source", "legacy-static",
                    "--end", target, "--cache", str(cache), "--out", str(pick_out)], "pick_v7")
    if rc1 != 0 or not pick_out.exists():
        print("[error] pick_v7 未产出结果（不是策略差异，先修运行问题）", file=sys.stderr)
        return 4

    # 2) 回测侧（参数全部来自 config）
    p = V7.as_backtest_args()
    # ★ 只覆盖 `max_pos` 一项：实盘 parity 关心的是「当天该选谁」，不是「账户里有没有仓位」。
    #   1 仓满仓下，回测的 `len(pos) >= max_pos` 会因短窗口内的路径差异挡住买入
    #   ⇒ 制造与选股无关的假差异。放到 50 只只为解除这条路径依赖，排序键与过滤条件不动。
    p["max_pos"] = 50
    p["sector_source"] = "etf"
    p["concept_members"] = "legacy"
    cmd = [PY, str(ROOT / "research" / "rebuild" / "topdown_v9.py"),
           "--start", start, "--end", bt_end, "--cache", str(cache),
           "--out", str(bt_out), "--dump-cands", str(cands_out)]
    for k, v in p.items():
        cmd += [f"--{k.replace('_', '-')}", f"{v}"]
    rc2, t2 = _run(cmd, "topdown_v9")
    if rc2 != 0 or not cands_out.exists():
        print("[error] 回测内核未产出候选（先修运行问题）", file=sys.stderr)
        return 4

    live = json.loads(pick_out.read_text(encoding="utf-8"))
    live_c = [c["code"] for c in (live.get("candidates") or [])]
    pairs = json.loads(cands_out.read_text(encoding="utf-8"))
    day_pairs = [c for d, c in pairs if str(d) == target]
    bt_set = set(day_pairs)
    bt_best = day_pairs[-1] if day_pairs else None      # 约定：当天最后一条 = best

    top1 = live_c[0] if live_c else None
    missing = [c for c in live_c if c not in bt_set]
    ok_top1 = (top1 == bt_best) or (top1 is None and bt_best is None)
    ok_subset = all(c in allow for c in missing)
    vacuous = (top1 is None and bt_best is None)

    print("=" * 68)
    print(f"parity 锚点 {target}｜窗口 {start}~{target}（{a.window} 天）")
    print(f"静态口径选股 top1 = {top1}｜回测 best = {bt_best}｜一致 = {ok_top1}")
    print(f"静态口径选股 top10 = {live_c}")
    print(f"回测候选 {len(bt_set)} 只｜实盘不在回测集内 = {missing or '无'}")
    if vacuous:
        # ★ 空信号日（如情绪闸门拦下）两侧都为空 ⇒ PASS 但没有判别力。
        #   必须显式说明，否则会给人"一致性已验证"的错觉（这正是本项目反复踩的坑）。
        print("⚠ 本日两侧均无信号（可能被情绪/大盘闸门拦下）⇒ PASS 但**无判别力**，"
              "请换一个有信号的日期再验。")
    print(f"判定：{'PASS' if (ok_top1 and ok_subset) else 'FAIL'}")
    print("=" * 68)
    if not (ok_top1 and ok_subset):
        print("差异处理：要么修代码，要么用 --allow 白名单并写清原因（不允许静默放过）。",
              file=sys.stderr)
        return 6
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
