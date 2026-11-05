#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""均线择时验证 —— "站上 MA5/MA20/MA60 再买入效果更好吗？"

上一轮（20260929 会诊）的结论与不足
----------------------------------
结论：574 只主板非 ST，MA20 站上组 vs 未站上组近 20 日中位差 +10.36pct；
      但属"动量恒等式"（横截面≠因果）；题材股 21/21 站上 MA20 → 无区分度。

不足（本轮修正）
----------------
1. **缺前瞻性**：上一轮用的是"近 20 日已实现涨幅"，这是**后视**，
   只能证明"涨的股票确实在均线上方"，无法回答"站上均线后买入是否能赚"。
2. **缺事件定义**：必须定义"**上穿信号日**"（T 日收盘首次站上 MA），
   再看 T+1 开盘买入、T+N 收盘卖出的真实收益。
3. **缺对照组**：必须与"随机买入"或"全样本基准"对比。

本模块实现
----------
- 信号检测：首次上穿 MA（T-1 在下方、T 在上方）
- 前瞻收益：T+1 开盘 → T+N 收盘（可配置 N）
- 区分度：信号组 vs 全样本基准的超额收益 + 胜率 + t 统计量
- 分层对比：MA5 / MA20 / MA60 横向比较
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import MAIN_BOARD_PREFIX  # noqa: E402
from datahub.daily_history import load_one  # noqa: E402

#: **降级计数器**（P2-H，2026-10-06）：口径降级必须留痕、可被事后归因。
#  ★ 原先三处 `except Exception: pass` 会把「口径悄悄变了」这件事完全吞掉：
#    ST 名单缺失 ⇒ 样本混入 ST；指数取数失败 ⇒ 滑到合成代理指数；
#    政策标签解析失败 ⇒ category 静默降级。这些都属纪律 12 那一类。
_FALLBACKS: dict[str, int] = {}


@dataclass
class TimingResult:
    """单条均线规则的前瞻收益检验结果（信号组 vs 全样本基准）。

    `excess` 与 `t_stat` 才是结论本体：只看 `avg_fwd_ret` 会把「牛市里所有规则都赚」
    误读成「规则有效」。`rets` 是原始收益序列，**不序列化**（体积大且可重算）。
    """

    ma: int
    signals: int = 0
    avg_fwd_ret: float = 0.0        # 信号组平均前瞻收益 %
    median_fwd_ret: float = 0.0
    win_rate: float = 0.0           # 正收益占比 %
    baseline_mean: float = 0.0      # 全样本同期平均 %
    excess: float = 0.0             # 超额 %
    t_stat: float = 0.0             # 与基准的 t 值
    note: str = ""
    rets: list[float] = field(default_factory=list)

    def to_dict(self) -> dict:
        """转 dict 并**剔除 `rets`**：原始收益序列不进产物，避免报告体积随样本膨胀。"""
        d = self.__dict__.copy()
        d.pop("rets", None)
        return d


def get_daily(pro, ts_code: str, start: str, end: str) -> list[dict]:
    """取个股日线，按日期升序。缓存到 data/daily/（与 datahub.daily_history 同一份缓存）。"""
    return load_one(pro, ts_code, start, end)


def ma_series(closes: list[float], window: int) -> list[float | None]:
    """简单移动平均，前 window-1 位为 None。"""
    out: list[float | None] = []
    for i in range(len(closes)):
        if i + 1 < window:
            out.append(None)
        else:
            out.append(sum(closes[i + 1 - window:i + 1]) / window)
    return out


def detect_cross_signals(rows: list[dict], window: int) -> list[int]:
    """返回"首次上穿"的索引列表（T日收盘站上，T-1收盘在下方）。"""
    closes = [float(r["close"]) for r in rows]
    mas = ma_series(closes, window)
    idxs = []
    for i in range(1, len(rows)):
        if mas[i] is None or mas[i - 1] is None:
            continue
        if closes[i - 1] <= mas[i - 1] and closes[i] > mas[i]:
            idxs.append(i)
    return idxs


def evaluate(pro, codes: list[str], start: str, end: str,
             windows=(5, 20, 60), fwd: int = 5) -> dict:
    """对全样本做均线择时验证。

    fwd : 前瞻持有天数（T+1 开盘买入，T+fwd 收盘卖出）
    """
    results: dict[int, TimingResult] = {w: TimingResult(ma=w) for w in windows}
    all_fwd: list[float] = []          # 全样本基准（每个交易日买入的收益）
    used = 0

    for code in codes:
        rows = get_daily(pro, code, start, end)
        if len(rows) < max(windows) + fwd + 5:
            continue
        used += 1
        closes = [float(r["close"]) for r in rows]
        opens = [float(r["open"]) for r in rows]

        # 全样本基准：每个 T 日 T+1 开盘买入 → T+fwd 收盘卖出
        for i in range(1, len(rows) - fwd):
            try:
                all_fwd.append((closes[i + fwd] / opens[i + 1] - 1) * 100)
            except (IndexError, ZeroDivisionError):
                continue

        for w in windows:
            for i in detect_cross_signals(rows, w):
                if i + 1 + fwd >= len(rows):
                    continue
                try:
                    r = (closes[i + fwd] / opens[i + 1] - 1) * 100
                except (IndexError, ZeroDivisionError):
                    continue
                results[w].rets.append(r)

    base = float(np.mean(all_fwd)) if all_fwd else 0.0
    base_std = float(np.std(all_fwd)) if len(all_fwd) > 1 else 0.0
    out: dict[int, dict] = {}
    for w, res in results.items():
        rets = res.rets
        res.signals = len(rets)
        if rets:
            arr = np.array(rets)
            res.avg_fwd_ret = round(float(arr.mean()), 3)
            res.median_fwd_ret = round(float(np.median(arr)), 3)
            res.win_rate = round(float((arr > 0).mean() * 100), 2)
            res.baseline_mean = round(base, 3)
            res.excess = round(res.avg_fwd_ret - base, 3)
            if len(arr) > 1 and base_std > 0:
                se = base_std / np.sqrt(len(arr))
                res.t_stat = round(float(res.excess / se), 2) if se > 0 else 0.0
            res.note = ("信号数充足" if len(arr) >= 30 else "样本偏少，结论仅供参考")
        else:
            res.note = "无信号"
        out[w] = res.to_dict()

    return {
        "window": {"start": start, "end": end},
        "forward_days": fwd,
        "universe_size": used,
        "baseline": {
            "mean_fwd_ret": round(base, 3),
            "n": len(all_fwd),
            "desc": "全样本每个交易日 T+1 开盘买入、持有 fwd 日的平均收益（基准）",
        },
        "results": out,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def main() -> int:
    """CLI：均线择时研究（`--fwd` 前瞻天数 / `--limit` 抽样只数 / `--out` 落盘）。

    ★ 逐票拉日线，必须走限流器；`--start` 是**研究窗口**（可固定），
      `--end` 才是「当前时点」（不传取最近已完成交易日）。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    # ★ 必须走限流器：ma_timing 会对数百只票逐票拉日线，裸 pro_api 必触发 500次/分钟 限流
    from datahub.rate_limit import get_pro
    pro = get_pro()

    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20250101",
                    help="研究窗口起始日（固定，非「当前时点」字段）")
    ap.add_argument("--end", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--fwd", type=int, default=5, help="前瞻持有天数")
    ap.add_argument("--limit", type=int, default=300, help="抽样股票数（控制耗时）")
    ap.add_argument("--out", default=None)
    ap.add_argument("--force-refreeze", action="store_true",
                    help="显式改写已封存的历史日产物（默认拒绝）")
    args = ap.parse_args()

    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    from config.settings import resolve_trade_date
    args.end, _src = resolve_trade_date(args.end)

    basic = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
    basics = basic.to_dict("records")
    st = set()
    try:
        sdf = pro.stock_st(trade_date=args.end)
        st = {str(c) for c in sdf["ts_code"]} if len(sdf) else set()
    except Exception as e:  # noqa: BLE001
        # ★ P2-H（2026-10-06）：原先静默 `pass` ⇒ ST 名单取不到时，样本会**悄悄多出 ST 股**，
        #   「主板非 ST」这个口径被无声破坏，而报告不会显示任何异常。
        #   改为**可见降级**：打 stderr + 计数（口径降级必须留痕）。
        _FALLBACKS["stock_st_fail"] = _FALLBACKS.get("stock_st_fail", 0) + 1
        print(f"[ma] ⚠ stock_st 取数失败（{type(e).__name__}: {e}）—— "
              f"本次样本**未剔除 ST**（口径降级）", file=sys.stderr)

    codes = []
    for r in basics:
        c = str(r["ts_code"])
        num = c.split(".")[0]
        if not num.startswith(MAIN_BOARD_PREFIX) or c in st:
            continue
        codes.append(c)
    if args.limit and len(codes) > args.limit:
        # ★ 2026-10-01 修正（P1-3）：原先这里是**第三套抽样实现**
        #   `np.random.default_rng(42).choice(...)` —— 虽然种子固定可复现，
        #   但与本项目唯一实现 `stable_sample` 不同源（顺序也不升序、
        #   元素是 numpy.str_ 而非 str）。全项目抽样必须收敛到一个实现。
        from quant.screen.sampling import stable_sample
        codes = stable_sample(codes, args.limit)

    print(f"[ma] 样本 {len(codes)} 只，区间 {args.start}~{args.end}，前瞻 {args.fwd} 日",
          file=sys.stderr)
    r = evaluate(pro, codes, args.start, args.end, fwd=args.fwd)

    out = Path(args.out) if args.out else (ROOT / "reports" / f"ma_timing_{args.end}.json")
    # ★ 内容冻结（2026-10-06，P1-E）：按日命名的择时结果属「已交付派生物」。
    from datahub.freeze import REFUSED_STATUSES, frozen_write_json
    _st, _ = frozen_write_json(out, r, label="ma_timing", artifact_date=args.end,
                               force=args.force_refreeze)
    if _st in REFUSED_STATUSES:
        print(f"[ma] ⚠ 未更新 {out.name}（{_st}）—— 已保留旧文件；"
              f"确要改写请加 --force-refreeze", file=sys.stderr)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print(f"\n[ma] 已保存 {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
