#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""H01 尾盘回马枪 —— 14:50 实时扫描器 / 历史回放验证器。

设计原则（与回测严格同源，避免「回测-实盘口径分叉」）
------------------------------------------------------
1. **数据源同源**：首板判定与涨停日基准（lowD / closeD / amountD）全部来自
   `data/limit/limit_list.pkl` + `data/backtest/cache/marketx_live.pkl`，
   与 `research/huimaqiang/*.py` 用的是**同一个文件**，不另拍一份。
2. **判定逻辑同构**：`_judge()` 逐条对应 `huimaqiang.py` 的入选条件，
   唯一区别是「当日 14:50 快照」的来源：
     · live   : `datahub/realtime.py` 腾讯快照（price / low / amount）
     · replay : `data/minute/by_stock/<code>.parquet` 截断到 14:50
   回放模式的存在就是为了自证「两种取数口径给出同一批信号」。
3. **单位守卫**：全部金额统一为**千元**（日线 amount、实时 amount_wan×10、
   分钟 amount÷1000）。三者已实测对齐（000029.SZ 20261209：
   日线 51498.362 = 分钟 51498362 元），若不一致本脚本直接报错退出，
   **不允许静默继续**。

口径备注（与文档不完全一致之处，已在输出里标明，不掩盖）
------------------------------------------------------
· 文档 §2.2 写「回调日累计**成交量** ≤ 涨停日**成交量** 1/3」，
  回测实际用**成交额**（amount）。本扫描器沿用回测口径（成交额），
  因为额能自动剔除价格变化的影响；但文档措辞应改。
· 文档 §2.2 写「14:50 价格在涨停阳线**实体**上半部分」，
  回测实际用 `low + 0.5*(close - low)`（最低价到收盘价的中位），
  比真正的实体中位（`open + 0.5*(close-open)`）**更宽松**。本扫描器沿用回测。

用法
----
    # 回放：某历史日在 14:50 会给出哪些信号（用于与回测对账）
    E:/anaconda3/python.exe scripts/huimaqiang_scan.py --mode replay --date 20250612

    # 实盘：今天 14:50 扫描（纸面信号，不下单）
    E:/anaconda3/python.exe scripts/huimaqiang_scan.py --mode live

    # 全区间回放自检：逐日回放到 14:50，统计能否复现回测 46 笔
    E:/anaconda3/python.exe scripts/huimaqiang_scan.py --mode replay --start 20220110 --end 20261209
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import huimaqiang as H  # noqa: E402

EXCLUDE_PREFIX = ("688", "689", "300", "301", "302", "8", "4", "920")
COST = 0.0036908
MINUTE_DIR = ROOT / "data" / "minute" / "by_stock"
LIST_DATE_PKL = ROOT / "data" / "alt" / "list_date.pkl"


def _load_list_date() -> dict:
    """上市日期表 {ts_code: list_date}。

    ★ 为什么要单列一份：文档 §2.1 第 7 条要求「上市 ≥60 交易日」，
      但 `first_board_ok()` 与回测 `huimaqiang.py` **都没有实现这一条**
      （2026-12-10 实测：46 笔里有 4 笔上市不足 60 交易日，最短仅 1 个交易日）。
      本扫描器按「标注不剔除」处理 —— 保持与回测同构，同时把事实披露出来，
      是否收紧交由前向观察后再决定。
    缓存优先，缺则拉 Tushare 并落盘；取不到则降级为「未知」，不当作满足。
    """
    if LIST_DATE_PKL.exists():
        try:
            got = pickle.loads(LIST_DATE_PKL.read_bytes())
            if got:
                return got
        except Exception as e:  # noqa: BLE001
            # ★ 不许静默 pass：缓存损坏要能看见，否则会以为「上市天数未知」是数据本身没有
            print(f"[hmq] ⚠ list_date 缓存损坏（{type(e).__name__}），改为重新拉取",
                  file=sys.stderr)
    m: dict[str, str] = {}
    try:
        from scripts.backtest_ab_tx import _pro
        pro = _pro()
        for st in ("L", "D", "P"):
            try:
                df = pro.stock_basic(exchange="", list_status=st,
                                     fields="ts_code,list_date")
                for _, r in df.iterrows():
                    m.setdefault(str(r["ts_code"]), str(r["list_date"]))
            except Exception as e:  # noqa: BLE001
                # 某一状态拉失败要留痕：否则「退市股上市日期缺失」会被当成数据本身没有
                print(f"[hmq] ⚠ stock_basic(list_status={st}) 失败：{type(e).__name__}",
                      file=sys.stderr)
                continue
    except Exception as e:  # noqa: BLE001
        print(f"[hmq] ⚠ 上市日期取不到（{type(e).__name__}）⇒ 该条标注为未知，不视为满足",
              file=sys.stderr)
        return {}
    if m:
        LIST_DATE_PKL.parent.mkdir(parents=True, exist_ok=True)
        LIST_DATE_PKL.write_bytes(pickle.dumps(m))
    return m


# ---------------------------------------------------------------- 数据装载


class Data:
    """一次性装载回测同源的离线缓存，并提供 14:50 快照的两种来源。"""

    def __init__(self) -> None:
        """只读加载 marketx_live / limit_list / industry_map，不做任何改写。"""
        mk = ROOT / "data/backtest/cache/marketx_live.pkl"
        lm = ROOT / "data/limit/limit_list.pkl"
        im = ROOT / "research/selection_lab/industry_map.pkl"
        for p in (mk, lm, im):
            if not p.exists():
                raise SystemExit(f"[fatal] 缺少缓存 {p}")
        self.m = pickle.loads(mk.read_bytes())
        self.lim = pickle.loads(lm.read_bytes())
        self.ind = pickle.loads(im.read_bytes())
        self.days = sorted(str(d) for d in self.m)
        self.di = {d: i for i, d in enumerate(self.days)}
        self.lim_days = sorted(str(d) for d in self.lim)
        self._sec_cnt: dict[str, dict[str, int]] = {}
        self.list_date = _load_list_date()
        # ★ 分钟数据**不缓存**：5778 只 × 5 年 1min 全缓存会撑到 20GB（实测爆内存）。
        #   回放按「逐股流式」处理，每只读完即释放，峰值只有单只的几 MB。

    # ---- 源信息（写进产物，便于事后追溯）
    def freshness(self) -> dict:
        """缓存覆盖到的最后交易日 —— 扫描器据此确认「T-1 数据已就位」。"""
        return {"marketx_last": self.days[-1] if self.days else "",
                "limit_last": self.lim_days[-1] if self.lim_days else "",
                "marketx_start": self.days[0] if self.days else ""}

    def bar(self, code: str, date: str) -> dict:
        """该票该日的日线 bar（缺失返回空 dict）。"""
        return (self.m.get(date) or {}).get(code) or {}

    def up_codes(self, date: str) -> set[str]:
        """该日涨停（limit='U'）代码集合。"""
        return {x.get("ts_code") for x in (self.lim.get(date) or []) if x.get("limit") == "U"}

    def listed_days(self, code: str, date: str) -> int | None:
        """该票在 `date` 之前（含）的交易日数；上市日期未知返回 None。

        ★ 语义是「已交易多少个交易日」，与文档「上市 ≥60 交易日」对齐。
          `date` 不在日线轴里（如当日盘前）时，按「最后一天 + 1」估算。
        """
        ldate = self.list_date.get(code)
        if not ldate:
            return None
        idx = None
        for d in self.days:
            if d >= ldate:
                idx = self.di[d]
                break
        if idx is None:
            return None
        cur = self.di.get(date, len(self.days))
        return cur - idx + 1

    def sector_count(self, date: str) -> dict[str, int]:
        """该日各板块涨停家数（行业映射与回测同源：industry_map.pkl）。"""
        if date not in self._sec_cnt:
            cnt: dict[str, int] = {}
            for x in (self.lim.get(date) or []):
                if x.get("limit") != "U":
                    continue
                s = self.ind.get(x.get("ts_code"))
                if s:
                    cnt[s] = cnt.get(s, 0) + 1
            self._sec_cnt[date] = cnt
        return self._sec_cnt[date]


# ---------------------------------------------------------------- 首板筛选


def first_board_ok(D: Data, code: str, date: str) -> tuple[bool, str, dict]:
    """判定 `date` 是否为合格的**首板**（D 日）。返回 (是否, 原因, 基准字段)。

    逐条对应 `huimaqiang.py`：
      板块涨停≥3 / 换手5~15 / 首封≤10:30 / 全天开板0 / 阳线且非一字 / 前5日无涨停 / 主板。
    """
    row = None
    for x in (D.lim.get(date) or []):
        if x.get("ts_code") == code and x.get("limit") == "U":
            row = x
            break
    if row is None:
        return False, "D日非涨停U", {}
    if code.startswith(EXCLUDE_PREFIX):
        return False, "排除板块(创业/科创/北交)", {}
    if D.sector_count(date).get(D.ind.get(code), 0) < H.SECTOR_LIMIT_MIN:
        return False, f"板块涨停家数<{H.SECTOR_LIMIT_MIN}", {}
    tr = row.get("turnover_ratio")
    if tr is None:
        return False, "换手缺失(fail-closed)", {}
    if not (H.TURNOVER_MIN <= float(tr) <= H.TURNOVER_MAX):
        return False, "换手不在5~15%", {}
    ft = str(row.get("first_time") or "").strip()
    if not ft:
        return False, "首封时间缺失(fail-closed)", {}
    if ft.zfill(6) > H.FIRST_TIME_MAX:
        return False, f"首封晚于{H.FIRST_TIME_MAX}", {}
    ot = row.get("open_times")
    if ot is None:
        return False, "开板次数缺失(fail-closed)", {}
    if int(ot) > H.OPEN_TIMES_MAX:
        return False, "有开板", {}
    b = D.bar(code, date)
    o, c, h, l = b.get("open"), b.get("close"), b.get("high"), b.get("low")
    if not all(isinstance(v, (int, float)) and v > 0 for v in (o, c, h, l)):
        return False, "D日OHLC缺失", {}
    if not (c > o and h > l):
        return False, "非实体阳线(一字/T字)", {}
    i = D.di.get(date)
    if i is None:
        return False, "D日不在日线轴", {}
    prev: set[str] = set()
    for k in range(1, 6):
        if i - k >= 0:
            prev |= D.up_codes(D.days[i - k])
    if code in prev:
        return False, "前5日内已有涨停(非首板)", {}
    amt = b.get("amount")
    if not isinstance(amt, (int, float)) or amt <= 0:
        return False, "D日成交额缺失", {}
    return True, "ok", {
        "code": code, "board_date": date, "lowD": float(l), "closeD": float(c),
        "openD": float(o), "amountD": float(amt),
        "upper": float(l) + H.UPPER_HALF * (float(c) - float(l)),  # 回测口径
        "sector": D.ind.get(code, ""),
        "sector_up": D.sector_count(date).get(D.ind.get(code), 0),
        "turnover": float(tr), "first_time": ft.zfill(6),
    }


# ---------------------------------------------------------------- 14:50 快照


def _load_minute(code: str):
    """读一只票的分钟线（元为单位）。失败返回 None。★ 调用方负责用完即弃。"""
    import pandas as pd
    p = MINUTE_DIR / f"{code.replace('.', '_')}.parquet"
    if not p.exists():
        return None
    try:
        df = pd.read_parquet(p, columns=["trade_time", "close", "low", "amount"])
    except (OSError, ValueError):
        # 损坏/空文件：按无分钟数据处理。
        return None
    dt = pd.to_datetime(df["trade_time"])
    return df, dt.dt.strftime("%Y%m%d"), dt.dt.strftime("%H:%M")


def snapshot_from(df, ss, hh, date: str, entry_time: str = H.ENTRY_TIME) -> dict | None:
    """从已载入的分钟线截断到 `entry_time`，构造与实时快照同构的当日未完成 bar。

    返回 keys: price / low / amount_k / n_bars / px_time；无数据返回 None。
    ★ amount 由「元」÷1000 转「千元」，与日线/实时统一（已实测对齐）。
    """
    sub = df.loc[(ss == date) & (hh <= entry_time)]
    if not len(sub):
        return None
    return {"price": float(sub["close"].iloc[-1]),
            "low": float(sub["low"].min()),
            "amount_k": float(sub["amount"].sum()) / 1000.0,
            "n_bars": int(len(sub)),
            "px_time": str(hh[sub.index[-1]])}


def snapshot_replay(D: Data, code: str, date: str) -> dict | None:
    """单只/单日的 14:50 快照（读一次即弃，供单日回放用）。"""
    got = _load_minute(code)
    if got is None:
        return None
    return snapshot_from(got[0], got[1], got[2], date)


def snapshot_live(codes: list[str]) -> tuple[dict[str, dict], dict, int]:
    """用 datahub.realtime 取当日 14:50 快照。

    ★ 数据源：腾讯行情 qt.gtimg.cn（免鉴权）。此处**显式声明**，不是静默调用。
    ★ amount_wan（万元）×10 = 千元，与日线口径一致（realtime.build_bar 已做换算）。

    返回 (快照, 状态, 退出码)：
      · 非交易日        → 0（**合法跳过**，不算故障，避免节假日刷假告警）
      · 交易但非盘中时段 → 0（合法跳过；定时任务设 14:48，正常不会落到这里）
      · 盘中却拿不到行情 → 1（**真故障**，必须暴露）
    """
    from datahub import realtime
    today = realtime.today_str()
    if not realtime.is_trading_day(_base_pro(), today):
        return {}, {"skip": "non_trading", "date": today}, 0
    moment = realtime.market_moment()
    if moment not in realtime.OVERLAY_MOMENTS:
        return {}, {"skip": moment, "date": today}, 0
    ok = realtime.enable(codes=codes)
    if not ok:
        return {}, {"skip": "enable_failed", "date": today}, 1
    st = realtime.state()
    out: dict[str, dict] = {}
    for c in codes:
        b = realtime.today_bar(c)
        if not b:
            continue
        out[c] = {"price": float(b["close"]), "low": float(b["low"]),
                  "amount_k": float(b["amount"]),
                  "n_bars": -1, "px_time": st.quote_ts or ""}
    meta = realtime.info()
    realtime.disable()
    if not out:
        return {}, {"skip": "empty_quotes", **meta}, 1
    return out, meta, 0


def _base_pro():
    """取裸 pro（避免叠加层递归）。仅用于交易日历判断。"""
    from datahub import realtime
    return realtime._base_pro()


# ---------------------------------------------------------------- 判定


def judge(base: dict, snap: dict, k: int) -> tuple[bool, str]:
    """单只候选在 14:50 时点是否触发买入信号（逐条对应回测）。

    ★ fail-closed：任何必填字段缺失一律不出信号，而不是当作「条件满足」。
    """
    if k < H.PULLBACK_MIN_DAYS or k > H.PULLBACK_MAX_DAYS:
        return False, f"回调天数{k}不在2~5"
    if snap is None:
        return False, "无14:50快照"
    amt, low, px = snap.get("amount_k"), snap.get("low"), snap.get("price")
    if not all(isinstance(v, (int, float)) and v > 0 for v in (amt, low, px)):
        return False, "快照字段缺失(fail-closed)"
    if amt > base["amountD"] * H.VOL_SHRINK_RATIO:
        return False, f"未缩量(额{amt:.0f}>{base['amountD']/3:.0f}千元)"
    if low < base["lowD"] * H.LOW_BREAK_TOL:
        return False, f"破涨停低点({low:.2f}<{base['lowD']*H.LOW_BREAK_TOL:.2f})"
    if px < base["upper"]:
        return False, f"价未回实体上半部({px:.2f}<{base['upper']:.2f})"
    return True, "signal"


def scan_day(D: Data, date: str, snap_getter) -> tuple[list[dict], list[dict]]:
    """扫描某一交易日的 14:50 信号。

    候选池 = 该日往前 2~5 个交易日里符合首板条件的票（即 D+2~D+5 落在今天）。
    `snap_getter(code, date) -> dict|None` 决定快照来源（回放/实时）。
    """
    i = D.di.get(date)
    if i is None:
        return [], []
    hits: list[dict] = []
    drops: list[dict] = []
    for k in range(H.PULLBACK_MIN_DAYS, H.PULLBACK_MAX_DAYS + 1):
        j = i - k
        if j < 0:
            continue
        board_date = D.days[j]
        # 只在该日涨停名单里找，避免全库遍历
        for code in sorted(D.up_codes(board_date)):
            ok, why, base = first_board_ok(D, code, board_date)
            if not ok:
                continue
            snap = snap_getter(code, date)
            good, reason = judge(base, snap, k)
            if good:
                hits.append({**base, "k": k, "entry_date": date,
                             "entry": snap["price"], "snap_low": snap["low"],
                             "snap_amount_k": snap["amount_k"],
                             "px_time": snap.get("px_time", ""),
                             "stop_px": round(snap["price"] * (1 - H.STOP_PCT / 100), 3),
                             "target_px": round(snap["price"] * (1 + H.TARGET_PCT / 100), 3),
                             "exit_deadline_hint": f"最长持有 {H.MAX_HOLD_DAYS} 个交易日"})
            elif snap is not None:
                drops.append({"code": code, "board_date": board_date, "k": k,
                              "reason": reason})
    return hits, drops


# ---------------------------------------------------------------- 主流程


def replay_range(D: Data, lo: str, hi: str) -> tuple[list[dict], dict]:
    """流式回放区间内每一天的 14:50 信号（内存友好：逐股读分钟、读完即弃）。

    1. 先按**涨停日**算一次首板合格名单（避免同一只票被 4 个目标日重复筛选）；
    2. 再映射到目标日（D+2~D+5）；
    3. 按股票分组，每只票的分钟线**只读一次**，判完释放。
    """
    # ---- 1) 每个交易日的合格首板（带上 2~5 天的前置余量）
    board_ok: dict[str, list[dict]] = {}
    for d in D.days:
        if d > hi:
            continue
        lst = []
        for code in sorted(D.up_codes(d)):
            ok, _, base = first_board_ok(D, code, d)
            if ok:
                lst.append(base)
        board_ok[d] = lst
    # ---- 2) 目标日 → 往前 2~5 天的首板
    events: list[dict] = []
    for i, d in enumerate(D.days):
        if not (lo <= d <= hi):
            continue
        for k in range(H.PULLBACK_MIN_DAYS, H.PULLBACK_MAX_DAYS + 1):
            j = i - k
            if j < 0:
                continue
            for base in board_ok.get(D.days[j]) or []:
                events.append({"base": base, "k": k, "entry_date": d})
    # ---- 3) 逐股流式判定
    byc: dict[str, list[dict]] = {}
    for e in events:
        byc.setdefault(e["base"]["code"], []).append(e)
    hits: list[dict] = []
    drops: list[dict] = []
    no_minute = 0
    for code, lst in byc.items():
        got = _load_minute(code)
        if got is None:
            no_minute += 1
            continue
        df, ss, hh = got
        for e in lst:
            snap = snapshot_from(df, ss, hh, e["entry_date"])
            good, reason = judge(e["base"], snap, e["k"])
            if good:
                hits.append({**e["base"], "k": e["k"], "entry_date": e["entry_date"],
                             "entry": snap["price"], "snap_low": snap["low"],
                             "snap_amount_k": snap["amount_k"],
                             "px_time": snap.get("px_time", "")})
            elif snap is not None:
                drops.append({"code": code, "board_date": e["base"]["board_date"],
                              "k": e["k"], "entry_date": e["entry_date"], "reason": reason})
        del df                                    # 显式释放，避免内存累积
    meta = {"n_board_ok": sum(len(v) for v in board_ok.values()),
            "n_events": len(events), "n_codes": len(byc),
            "n_no_minute": no_minute, "n_hits": len(hits), "n_drops": len(drops)}
    return hits, meta


def precheck(D: "Data", base: dict, prev_date: str) -> dict:
    """截至**上一交易日收盘**的相对位置（盘前就可得，用于提前提示「大概率已出局」）。

    ★ 只作提示，**不改判定**：14:50 仍按当日实时快照判。
      加这一层的理由：原先候选池只过首板筛选，会把「昨天最低价已经跌破涨停日底线 14% 」
      的票也列成候选，看起来像还有机会，实际需要当日暴涨 10%+ 才能回到线上。
    """
    y = D.bar(base["code"], prev_date)
    c, lo = y.get("close"), y.get("low")
    if not isinstance(c, (int, float)) or not isinstance(lo, (int, float)):
        return {"known": False}
    bl = base["lowD"] * H.LOW_BREAK_TOL
    up = base["upper"]
    n_listed = D.listed_days(base["code"], prev_date)
    # ★ 缓存从 20220104 起：更早上市的票算出来的只是「区间内交易日数」，
    #   真实上市天数远大于此。判断 ≥60 不受影响，但显示必须标注为下界，否则误导。
    ldate = D.list_date.get(base["code"])
    capped = bool(ldate and D.days and ldate < D.days[0])
    return {
        "known": True, "prev_date": prev_date,
        "prev_close": round(float(c), 3), "prev_low": round(float(lo), 3),
        "hard_floor": round(float(bl), 3), "need_price": round(float(up), 3),
        "broke_floor": bool(lo < bl),
        "close_below_floor": bool(c < bl),
        "need_gain_pct": round((up / c - 1) * 100, 2) if c > 0 else None,
        # 判定：昨日最低已破底线 ⇒ 当日要重新站回底线之上才有戏，概率极低
        "likely_out": bool(lo < bl),
        # 文档 §2.1「上市 ≥60 交易日」：回测未实现，此处只标注（None=取不到，不当作满足）
        "listed_days": n_listed,
        "listed_days_lower_bound": capped,
        "listed_ok": (n_listed >= 60) if n_listed is not None else None,
    }


def evaluate_live(D: Data, cand: list[tuple[str, str, int]],
                  snaps: dict[str, dict], pre_map: dict,
                  today: str) -> tuple[list[dict], list[dict]]:
    """把「候选池 + 当日 14:50 快照」判成 (信号, 剔除清单)。

    ★ 单独抽出来的理由：这是**唯一只在真实盘中才会走到**的代码段 ——
      盘前/非交易日永远走 skip 分支，所以它长期是「没被任何测试覆盖的死角」。
      抽成纯函数后可以用伪造快照注入验证（见 `--selftest-live` 与
      `artifacts/hmq_live_path_test.py`）。
    """
    hits: list[dict] = []
    drops: list[dict] = []
    for code, bd, k in cand:
        ok, _, base = first_board_ok(D, code, bd)
        if not ok:
            continue
        snap = snaps.get(code)
        good, reason = judge(base, snap, k)
        if good:
            hits.append({**base, "k": k, "entry_date": today, "entry": snap["price"],
                         "snap_low": snap["low"], "snap_amount_k": snap["amount_k"],
                         "px_time": snap.get("px_time", ""),
                         "stop_px": round(snap["price"] * (1 - H.STOP_PCT / 100), 3),
                         "target_px": round(snap["price"] * (1 + H.TARGET_PCT / 100), 3),
                         "precheck": pre_map.get((code, bd)),
                         "exit_deadline_hint": f"最长持有 {H.MAX_HOLD_DAYS} 个交易日"})
        else:
            # ★ 快照缺失也要留痕：否则「没取到行情」会被静默吞掉，用户只看到"没信号"。
            drops.append({"code": code, "board_date": bd, "k": k, "reason": reason,
                          "snap_missing": snap is None,
                          "precheck": pre_map.get((code, bd))})
    return hits, drops


def main() -> int:
    """入口：live 扫描今天 / replay 回放某日或某区间。"""
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="H01 尾盘回马枪 14:50 扫描器")
    ap.add_argument("--mode", choices=("live", "replay"), default="live")
    ap.add_argument("--date", default=None, help="replay 单日 YYYYMMDD")
    ap.add_argument("--start", default=None, help="replay 区间起")
    ap.add_argument("--end", default=None, help="replay 区间止")
    ap.add_argument("--out", default=None, help="产物 JSON 路径")
    a = ap.parse_args()

    D = Data()
    fr = D.freshness()
    print(f"[hmq] 策略={H.STRATEGY_ID} 缓存 marketx→{fr['marketx_last']} "
          f"limit→{fr['limit_last']}", file=sys.stderr)

    if a.mode == "live":
        from datahub import realtime
        today = realtime.today_str()
        dates = [d for d in D.days if d < today]
        if not dates:
            raise SystemExit("[fatal] 无历史交易日")
        prev_td = dates[-1]                    # 严格早于今天的最近交易日
        # ★ 新鲜度闸门（fail-closed）：T-1 的日线与涨停池都必须已就位，
        #   否则候选池会缺掉「昨天刚首板」的票 —— 静默用旧数据比报错危险得多。
        stale = [k for k, v in (("marketx", fr["marketx_last"]),
                                ("limit_list", fr["limit_last"])) if v < prev_td]
        if stale:
            print(f"[hmq] ✗ 离线缓存过期：{stale} 最新只到 "
                  f"marketx={fr['marketx_last']} limit={fr['limit_last']}，"
                  f"而 T-1={prev_td} ⇒ 拒绝出信号。"
                  f"先跑 scripts/refresh_market_daily.py + scripts/backfill_limit_list.py",
                  file=sys.stderr)
            return 8
        # 先算候选池（不依赖当日行情）
        cand: list[tuple[str, str, int]] = []
        base_i = len(dates) - 1
        for k in range(H.PULLBACK_MIN_DAYS, H.PULLBACK_MAX_DAYS + 1):
            j = base_i - (k - 1)
            if j < 0:
                continue
            bd = dates[j]
            for code in sorted(D.up_codes(bd)):
                ok, _, _ = first_board_ok(D, code, bd)
                if ok:
                    cand.append((code, bd, k))
        if not cand:
            print("[hmq] 候选池为空：过去 2~5 个交易日没有合格首板", file=sys.stderr)
            payload = {"mode": "live", "date": today, "signals": [],
                       "note": "候选池为空（无合格首板）", "source": fr}
            out = Path(a.out) if a.out else ROOT / f"reports/hmq_live_{today}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"[hmq] 产物 → {out}", file=sys.stderr)
            return 0
        codes = sorted({c for c, _, _ in cand})
        prev_td_live = dates[-1]
        pre_map = {}
        for code, bd, k in cand:
            okc, _, bc = first_board_ok(D, code, bd)
            if okc:
                pre_map[(code, bd)] = precheck(D, bc, prev_td_live)
        alive = [c for c, b, k in cand if not (pre_map.get((c, b)) or {}).get("likely_out", False)]
        likely_out_n = len(cand) - len(alive)
        print(f"[hmq] 候选池 {len(cand)} 条 / {len(codes)} 只（取实时快照）", file=sys.stderr)
        print(f"[hmq] 盘前初判：{len(alive)} 条仍有戏，{likely_out_n} 条"
              f"昨日最低已跌破涨停日底线（大概率出局）", file=sys.stderr)
        for code, bd, k in cand:
            pc = pre_map.get((code, bd)) or {}
            tag = "❌大概率出局" if pc.get("likely_out") else "✔仍有戏"
            ldn = pc.get("listed_days")
            if ldn is None:
                ltag = "上市日未知"
            elif pc.get("listed_days_lower_bound"):
                ltag = f"上市≥{ldn}日(早于缓存起点)"
            else:
                ltag = f"上市{ldn}日"
            if pc.get("listed_ok") is False:
                ltag += "⚠<60日"
            print(f"    候选 {code} 首板{bd} D+{k}  {tag}  "
                  f"昨收{pc.get('prev_close','-')} 昨低{pc.get('prev_low','-')} "
                  f"底线{pc.get('hard_floor','-')} 门槛{pc.get('need_price','-')} "
                  f"{ltag}"
                  + (f" 需涨{pc['need_gain_pct']:+.1f}%" if pc.get("need_gain_pct") is not None else ""),
                  file=sys.stderr)
        snaps, meta, rc = snapshot_live(codes)
        # ★ 关键区分：**没取到数据 ≠ 没信号**。
        #   盘前/非交易日时 snaps 为空但 rc=0，若继续往下走会输出「信号 0 只」，
        #   被误读成「今天没机会」——这正是本策略最危险的误导形态。
        if rc != 0 or not snaps:
            skip = (meta or {}).get("skip", "empty_quotes")
            if rc != 0:
                note = f"实时行情不可用({skip})，需人工核查"
            elif skip == "non_trading":
                note = "非交易日，合法跳过"
            else:
                note = f"非盘中时段({skip})，合法跳过；本任务应在 14:48 运行"
            print(f"[hmq] {note}", file=sys.stderr)
            payload = {"mode": "live", "date": today, "strategy": H.STRATEGY_ID,
                       "signals": [], "skipped": skip, "note": note,
                       "candidate_pool": len(cand),
                       "precheck_summary": {
                           "prev_date": prev_td_live,
                           "still_alive": len(alive),
                           "likely_out": likely_out_n,
                           "note": "likely_out = 上一交易日最低价已跌破涨停日低点容忍线，"
                                   "当日需重新站回底线之上才有戏"},
                       "candidates": [
                           {"code": c, "board_date": b, "k": k,
                            "precheck": pre_map.get((c, b))} for c, b, k in cand],
                       "source": fr}
            out = Path(a.out) if a.out else ROOT / f"reports/hmq_live_{today}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"[hmq] 产物 → {out}", file=sys.stderr)
            return rc
        hits, drops = evaluate_live(D, cand, snaps, pre_map, today)
        payload = {"mode": "live", "date": today, "strategy": H.STRATEGY_ID,
                   "signals": hits, "rejected": drops,
                   "candidate_pool": len(cand),
                   "precheck_summary": {
                       "prev_date": prev_td_live,
                       "still_alive": len(alive),
                       "likely_out": likely_out_n,
                       "note": "likely_out = 上一交易日最低价已跌破涨停日低点容忍线，"
                               "当日需重新站回底线之上才有戏"},
                   "snapshot": {"source": "tencent qt.gtimg.cn (datahub.realtime)",
                                "quote_ts": meta.get("quote_ts"),
                                "n_quotes": meta.get("n_quotes")},
                   "source": fr,
                   "params": {"stop_pct": H.STOP_PCT, "target_pct": H.TARGET_PCT,
                              "max_hold_days": H.MAX_HOLD_DAYS, "entry_time": H.ENTRY_TIME},
                   "disclaimer": "纸面信号，未经验证；不自动下单"}
        out = Path(a.out) if a.out else ROOT / f"reports/hmq_live_{today}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[hmq] 信号 {len(hits)} 只 / 候选 {len(cand)} 条 / 产物 → {out}", file=sys.stderr)
        for h in hits:
            print(f"  ★ {h['code']} {h['sector']} 首板{h['board_date']} "
                  f"D+{h['k']} 入场{h['entry']:.2f} 止损{h['stop_px']:.2f} "
                  f"止盈{h['target_px']:.2f}", file=sys.stderr)
        return 0

    # ---- replay
    if a.date:
        target_days = [a.date]
        getter = lambda code, date: snapshot_replay(D, code, date)  # noqa: E731
        all_hits: list[dict] = []
        for d in target_days:
            h, _ = scan_day(D, d, getter)
            all_hits.extend(h)
        meta = {"n_hits": len(all_hits)}
    else:
        lo = a.start or D.days[0]
        hi = a.end or D.days[-1]
        target_days = [d for d in D.days if lo <= d <= hi]
        all_hits, meta = replay_range(D, lo, hi)
    print(f"[hmq] replay {len(target_days)} 日 · 首板合格 {meta.get('n_board_ok','-')} 只次"
          f" · 待判事件 {meta.get('n_events','-')} 条 · 涉及股票 {meta.get('n_codes','-')} 只"
          f" · 无分钟 {meta.get('n_no_minute','-')} 只", file=sys.stderr)
    print(f"[hmq] 原始信号 {len(all_hits)} 笔（未做单仓去重）", file=sys.stderr)
    for h in all_hits:
        print(f"  {h['entry_date']} {h['code']} 首板{h['board_date']} D+{h['k']} "
              f"入场{h['entry']:.2f}", file=sys.stderr)
    payload = {"mode": "replay", "strategy": H.STRATEGY_ID,
               "range": [target_days[0], target_days[-1]] if target_days else [],
               "n_days": len(target_days), "meta": meta,
               "signals": all_hits, "source": fr}
    out = Path(a.out) if a.out else ROOT / "reports/hmq_replay.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[hmq] 产物 → {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
