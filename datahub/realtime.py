#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""盘中实时叠加层 —— 让**同一套选股链路**在收盘前也能拿到当日数据（2026-10-13 新增）。

要解决的问题
------------
此前系统是「双轨」的：

  · 盘前（09:00 定时任务）= 基于**上一交易日收盘**数据的推荐；
  · 盘中 = 另一套临时脚本（`live_today` / `nowcast_intraday`），口径与回测不同源。

根因只有一个：**日频四源盘中都不发布**。实测（14:00）：

    pro.daily(trade_date=今日)         → 0 行
    pro.limit_list_d(trade_date=今日)  → 0 行
    pro.kpl_list(trade_date=今日)      → 0 行
    pro.ths_daily(end_date=今日)       → 无当日行

而 `theme_pick` 的「题材阶段」依赖 `ths_daily`，新鲜度闸门（`max_age_days=0`）
一看到「指数最新交易日 < 目标日」就 **fail-closed 全剔** ⇒ 盘中跑主链路会得到
空结论，于是才被迫另开一条预览链路。

★ 做法：**叠加层（overlay），不是新链路**
----------------------------------------
实时行情其实完全可得：腾讯 `qt.gtimg.cn` 免鉴权、批量 **300 只/请求**、约 0.4s，
全市场 ≈ 19 次请求 ≈ 12 秒。于是本模块把它**合成当日未完成 bar**，再通过
`datahub/rate_limit.get_pro()` 的**代理**注入 —— 所有走 `get_pro()` 的代码
（`theme_ctx` / `stage` / `candidate` / `low_absorb` / `levels` …）**一行不改**即生效。

被拦截的四类日频调用（其余原样透传）：

    pro.daily(trade_date=今日)          → 用快照合成全市场当日 bar
    pro.daily_basic(trade_date=今日)    → 合成 circ_mv / turnover_rate
    pro.limit_list_d(trade_date=今日)   → 用快照推算 U / Z / D（口径见下）
    pro.ths_daily(..., end_date≥今日)   → 用成分股实时涨跌合成板块指数当日 bar

★★ 两条硬约束
--------------
1. **只做「兜底」，绝不「覆盖」**：每个方法都**先调官方接口**，只要官方当日有数据
   （收盘后 ~15:30 起陆续发布）就原样返回 ⇒ 收盘后自动切回官方口径，
   叠加层安静退场。**不存在「用了合成数据却不知道」的可能。**
2. **不落盘、不进回测**：合成 bar 不写 `data/daily/*.json` 缓存（见
   `daily_history.append_today`），也不参与任何回测 —— 回测口径永远是日线收盘 bar。

涨停口径（已在 20261012 交叉验证，脚本内 `nowcast_intraday.py --validate` 可复现）
  · 「此刻封板」= 现价 == 行情源给出的涨停价（字段 47），排除 ST；
    实测该口径**完全覆盖**官方 `limit_list_d(limit='U')`（46/46，多出的 1 只是 ST）。
  · 炸板（Z）= 当日最高价触及涨停价但现价已回落。
  · 连板高度 = 上一交易日官方 `limit_times` + 1（不在该集合记首板）。

用法
----
    from datahub import realtime
    if realtime.enable():          # 交易日盘中/收盘后未出数据时返回 True
        ...                        # 之后所有 get_pro() 调用自动带当日数据
        realtime.disable()

    E:/anaconda3/python.exe -m datahub.realtime --probe   # 自检：取一次快照并打印
"""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

#: 固定 UTC+8：宿主时区/Windows tzdata 会改变「现在几点」，从而改变盘中/收盘判定。
SHANGHAI = timezone(timedelta(hours=8))

#: 腾讯行情地址（免鉴权、免积分）
QT_URL = "https://qt.gtimg.cn/q="
#: 单次请求代码数（实测 300 只/请求稳定返回 300 条）
BATCH = 300
#: 请求间隔（礼貌限速）
SLEEP = 0.25
#: 单次请求超时
TIMEOUT = 20
#: 快照有效期（秒）—— 同一进程内多次取数复用，避免 `theme_pick` 反复抓
TTL = 60.0

#: 腾讯行情字段位（下标 = `~` 分隔后的位置）。★ 位置是与**外部格式的硬约定**，
#:  改错会**静默算错**（例如把涨停价读成别的列，就再也推不出涨停）⇒ 单独抽成常量，
#:  并由 `selftest._realtime_checks()` 用固定串做可复现断言。
F = {
    "name": 1, "price": 3, "pre_close": 4, "open": 5, "vol": 6,
    "quote_ts": 30, "change": 31, "pct_chg": 32, "high": 33, "low": 34,
    "amount_wan": 37, "turnover": 38, "amplitude": 43,
    "circ_mv_yi": 44, "total_mv_yi": 45, "pb": 46,
    "limit_up_px": 47, "limit_dn_px": 48, "volume_ratio": 49, "avg_price": 51,
}

#: 允许启用叠加层的「市况时刻」
OVERLAY_MOMENTS = ("auction", "intraday", "closing")

MOMENT_CN = {
    "non_trading": "非交易日", "preopen": "开盘前",
    "auction": "集合竞价", "intraday": "盘中", "closing": "收盘后(数据未发布)",
    "closed": "收盘(官方数据已可用)",
}


# ---------------------------------------------------------------- 纯函数


def _to_f(x, d: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def ts_symbol(ts_code: str) -> str:
    """`601179.SH` → `sh601179`。★ 北交所需 `bj` 前缀，用 `sz` 会**取不到**（实测）。"""
    n = str(ts_code)[:6]
    suf = str(ts_code).split(".")[-1].upper()
    pre = "sh" if suf == "SH" else "bj" if suf == "BJ" else "sz"
    return pre + n


def parse_qt_payload(text: str) -> dict[str, dict]:
    """解析腾讯行情响应（**纯函数**，`v_<sym>="a~b~c";` 多条）。

    抽成纯函数的目的：字段位是与外部格式的硬约定，只有用固定串断言才可证伪。
    """
    out: dict[str, dict] = {}
    for seg in str(text or "").split(";"):
        seg = seg.strip()
        if not seg.startswith("v_"):
            continue
        head, _, payload = seg.partition("=")
        symbol = head[2:].strip()
        if len(symbol) < 8:
            continue
        f = payload.strip().strip('"').split("~")
        if len(f) <= max(F.values()):
            continue          # 字段位不足 ⇒ 丢弃（宁缺勿错）
        pre = symbol[:2]
        suf = "SH" if pre == "sh" else "BJ" if pre == "bj" else "SZ"
        out[f"{symbol[2:8]}.{suf}"] = {k: f[idx] for k, idx in F.items()}
    return out


def fetch_quotes(codes: list[str]) -> tuple[dict[str, dict], int]:
    """批量拉实时行情。返回 `({ts_code: 字段}, n_failed)`。"""
    out: dict[str, dict] = {}
    fails = 0
    for i in range(0, len(codes), BATCH):
        chunk = codes[i:i + BATCH]
        url = QT_URL + ",".join(ts_symbol(c) for c in chunk)
        try:
            r = subprocess.run(["curl", "-s", "--max-time", str(TIMEOUT), url],
                               capture_output=True, check=False)
            text = r.stdout.decode("gbk", "ignore")
        except Exception as e:  # noqa: BLE001
            print(f"[realtime] 第 {i // BATCH + 1} 批行情请求异常："
                  f"{type(e).__name__}: {str(e)[:60]}", file=sys.stderr)
            fails += len(chunk)
            continue
        got = parse_qt_payload(text)
        out.update(got)
        fails += len(chunk) - len(got)
        time.sleep(SLEEP)
    return out, fails


def market_moment(now: datetime | None = None) -> str:
    """当前市况时刻（**纯函数**，便于注入时钟做断言）。"""
    cur = now or datetime.now(SHANGHAI)
    if cur.tzinfo is None:
        cur = cur.replace(tzinfo=SHANGHAI)
    hhmm = (cur.hour, cur.minute)
    if hhmm < (9, 15):
        return "preopen"
    if hhmm < (9, 30):
        return "auction"
    if hhmm < (15, 0):
        return "intraday"
    if hhmm < (16, 30):
        return "closing"
    return "closed"


def is_st(name: str) -> bool:
    """ST / *ST 判定（与官方 `limit_list_d` 的 U 口径一致：不含 ST）。"""
    return "ST" in str(name or "").upper()


def build_bar(code: str, q: dict, trade_date: str, name: str = "") -> dict:
    """把一条实时快照变成**当日未完成 bar**（字段与 `daily_history` 缓存同构）。

    ★ 单位必须与 tushare 口径一致，否则下游静默算错：
      `vol` = 手（腾讯字段 6）；
      `amount` = **千元**（腾讯字段 37 是万元 ⇒ ×10）。
    """
    pre = _to_f(q.get("pre_close"))
    px = _to_f(q.get("price")) or pre
    op = _to_f(q.get("open")) or px
    hi = _to_f(q.get("high")) or px
    lo = _to_f(q.get("low")) or px
    # ★ OHLC 关系必须自洽（否则会被 daily_history 的结构性 QC 剔掉）
    lo = min(lo, op, px)
    hi = max(hi, op, px)
    change = px - pre
    pct = _to_f(q.get("pct_chg"))
    if not pct and pre > 0:
        pct = change / pre * 100.0
    return {
        "ts_code": str(code), "trade_date": str(trade_date),
        "open": round(op, 3), "high": round(hi, 3),
        "low": round(lo, 3), "close": round(px, 3),
        "pre_close": round(pre, 3),
        "change": round(change, 3), "pct_chg": round(pct, 3),
        "vol": _to_f(q.get("vol")),
        "amount": _to_f(q.get("amount_wan")) * 10.0,     # 万元 → 千元
        "source": "realtime", "name": name,
    }


def limit_state(q: dict, name: str) -> str:
    """单只票的涨停状态：`'U'`（封住）/ `'Z'`（炸板）/ `'D'`（跌停）/ `''`。"""
    up = _to_f(q.get("limit_up_px"))
    dn = _to_f(q.get("limit_dn_px"))
    px = _to_f(q.get("price"))
    hi = _to_f(q.get("high"))
    if is_st(name):
        return ""                       # 官方 U 口径不含 ST
    if up > 0 and px > 0:
        if abs(px - up) < 1e-6:
            return "U"
        if hi > 0 and abs(hi - up) < 1e-6:
            return "Z"                  # 盘中触板但现价已回落
    if dn > 0 and px > 0 and abs(px - dn) < 1e-6:
        return "D"
    return ""


# ---------------------------------------------------------------- 叠加状态


class _State:
    """一次运行的实时快照 + 派生数据（进程级单例）。"""

    def __init__(self) -> None:
        self.enabled = False
        self.today = ""
        self.prev_day = ""
        self.reason = ""
        self.quotes: dict[str, dict] = {}
        self.names: dict[str, str] = {}
        self.industry: dict[str, str] = {}
        self.prev_boards: dict[str, int] = {}
        self.members: dict[str, list[str]] = {}
        self.fetched_at = 0.0
        self.fails = 0
        self.universe = 0
        self.quote_ts = ""
        self._base: Any = None
        self._proxy: Any = None
        self.calls: dict[str, int] = {}

    # ---- 快照读写
    def fresh(self) -> bool:
        return bool(self.quotes) and (time.time() - self.fetched_at) < TTL

    def ensure(self) -> None:
        if self.fresh():
            return
        codes = sorted(self.names)                 # 确定性顺序（唯一 tiebreak）
        t0 = time.time()
        quotes, fails = fetch_quotes(codes)
        self.quotes, self.fails = quotes, fails
        self.fetched_at = time.time()
        qts = ""
        for q in quotes.values():
            s = str(q.get("quote_ts") or "")
            if len(s) == 14 and s.isdigit() and s > qts:
                qts = s
        self.quote_ts = qts
        print(f"[realtime] 快照 {len(quotes)}/{len(codes)} 只（失败 {fails}）"
              f"耗时 {time.time() - t0:.1f}s，行情时间 {qts or '—'}", file=sys.stderr)

    def name_of(self, code: str) -> str:
        q = self.quotes.get(code) or {}
        return self.names.get(code) or str(q.get("name") or "")

    def members_of(self, ths_code: str) -> list[str]:
        if ths_code not in self.members:
            try:
                df = self._base.ths_member(ts_code=ths_code)
                self.members[ths_code] = [str(c) for c in df["con_code"]] if len(df) else []
            except Exception as e:  # noqa: BLE001
                print(f"[realtime] ths_member({ths_code}) 失败：{str(e)[:60]}",
                      file=sys.stderr)
                self.members[ths_code] = []
        return self.members[ths_code]

    # ---- 合成
    def bars(self) -> list[dict]:
        self.ensure()
        return [build_bar(c, q, self.today, self.name_of(c))
                for c, q in sorted(self.quotes.items())]

    def dataframes(self):
        """合成 `daily` / `daily_basic` 两个 DataFrame（缺 pandas 时返回 (None, None)）。"""
        try:
            import pandas as pd
        except Exception:  # noqa: BLE001
            return None, None
        bars = self.bars()
        if not bars:
            return pd.DataFrame(), pd.DataFrame()
        d = pd.DataFrame(bars)
        d["source"] = "realtime_overlay"
        basic = pd.DataFrame([
            {"ts_code": r["ts_code"], "trade_date": r["trade_date"],
             "close": r["close"],
             "turnover_rate": _to_f((self.quotes.get(r["ts_code"]) or {}).get("turnover")),
             "volume_ratio": _to_f((self.quotes.get(r["ts_code"]) or {}).get("volume_ratio")),
             "circ_mv": _to_f((self.quotes.get(r["ts_code"]) or {}).get("circ_mv_yi")) * 1e4,
             "total_mv": _to_f((self.quotes.get(r["ts_code"]) or {}).get("total_mv_yi")) * 1e4,
             } for r in bars])
        return d, basic

    def limit_rows(self) -> list[dict]:
        """推算 U / Z / D 名单（字段与官方 `limit_list_d` 同构）。"""
        self.ensure()
        rows: list[dict] = []
        for code, q in sorted(self.quotes.items()):
            nm = self.name_of(code)
            st = limit_state(q, nm)
            if not st:
                continue
            prev = int(self.prev_boards.get(code) or 0)
            lt = (prev + 1) if st == "U" and prev > 0 else 1
            rows.append({
                "trade_date": self.today, "ts_code": code,
                "name": nm, "industry": self.industry.get(code, ""),
                "close": _to_f(q.get("price")),
                "pct_chg": build_bar(code, q, self.today)["pct_chg"],
                "amount": _to_f(q.get("amount_wan")) * 10.0,
                "limit_amount": 0.0,
                "float_mv": _to_f(q.get("circ_mv_yi")) * 1e4,
                "total_mv": _to_f(q.get("total_mv_yi")) * 1e4,
                "turnover_ratio": _to_f(q.get("turnover")),
                "fd_amount": 0.0, "first_time": "", "last_time": "",
                "open_times": 0, "up_stat": "",
                "limit_times": lt, "limit": st,
                "source": "realtime_overlay",
            })
        return rows

    def ths_bar(self, ths_code: str, prev_close: float) -> dict | None:
        """用成分股实时涨跌合成板块指数当日 bar（等权均值，与 stage 的退化口径同源）。"""
        self.ensure()
        mem = [c for c in self.members_of(ths_code) if c in self.quotes]
        if not mem or prev_close <= 0:
            return None
        pcts = [build_bar(c, self.quotes[c], self.today)["pct_chg"] for c in mem]
        mean = sum(pcts) / len(pcts)
        vol = sum(_to_f(self.quotes[c].get("vol")) for c in mem)
        return {"trade_date": self.today, "close": round(prev_close * (1 + mean / 100.0), 3),
                "pct_change": round(mean, 4), "vol": vol, "amount": vol}

    def info(self) -> dict:
        return {
            "enabled": self.enabled, "reason": self.reason,
            "trade_date": self.today, "prev_date": self.prev_day,
            "quote_ts": self.quote_ts,
            "n_quotes": len(self.quotes), "n_universe": self.universe,
            "n_failed": self.fails, "source": "tencent qt.gtimg.cn",
            "intercepted": dict(sorted(self.calls.items())),
            "ttl": TTL,
        }


_STATE: _State | None = None


class _Overlay:
    """安装到 `rate_limit` 的覆盖层：为每个 base 缓存一个代理。"""

    def __init__(self, st: _State) -> None:
        self.st = st

    def attach(self, base):
        if self.st._proxy is None or self.st._base is not base:
            self.st._base = base
            self.st._proxy = _RealtimePro(base, self.st)
        return self.st._proxy


class _RealtimePro:
    """pro 代理：拦截四类「当日」日频调用，其余原样透传。

    ★ 优先级：**先官方、后合成**。官方一旦有当日数据（收盘后发布），叠加层自动退场。
    """

    _PATCHED = ("daily", "daily_basic", "limit_list_d", "ths_daily")

    def __init__(self, base, st: _State) -> None:
        self._base = base
        self._st = st

    def __getattr__(self, name: str):
        return getattr(self._base, name)

    # ---- daily
    def daily(self, *args, **kwargs):
        df = self._base.daily(*args, **kwargs)
        td = str(kwargs.get("trade_date") or "")
        if td and td == self._st.today and (df is None or not len(df)):
            self._st.calls["daily"] = self._st.calls.get("daily", 0) + 1
            return self._st.dataframes()[0]
        return df

    # ---- daily_basic
    def daily_basic(self, *args, **kwargs):
        df = self._base.daily_basic(*args, **kwargs)
        td = str(kwargs.get("trade_date") or "")
        if td and td == self._st.today and (df is None or not len(df)):
            self._st.calls["daily_basic"] = self._st.calls.get("daily_basic", 0) + 1
            return self._st.dataframes()[1]
        return df

    # ---- limit_list_d
    def limit_list_d(self, *args, **kwargs):
        df = self._base.limit_list_d(*args, **kwargs)
        td = str(kwargs.get("trade_date") or "")
        if td and td == self._st.today and (df is None or not len(df)):
            self._st.calls["limit_list_d"] = self._st.calls.get("limit_list_d", 0) + 1
            try:
                import pandas as pd
            except Exception:  # noqa: BLE001
                return df
            rows = self._st.limit_rows()
            lt = kwargs.get("limit_type")
            if lt:
                rows = [r for r in rows if r["limit"] == str(lt)]
            return pd.DataFrame(rows)
        return df

    # ---- ths_daily
    def ths_daily(self, *args, **kwargs):
        df = self._base.ths_daily(*args, **kwargs)
        end = str(kwargs.get("end_date") or "")
        code = str(kwargs.get("ts_code") or "")
        if not code or not end or end < self._st.today:
            return df
        if df is not None and len(df) and str(df["trade_date"].max()) >= self._st.today:
            return df                       # 官方已有当日 ⇒ 不动
        try:
            import pandas as pd
        except Exception:  # noqa: BLE001
            return df
        prev_close = float(df.sort_values("trade_date")["close"].iloc[-1]) \
            if (df is not None and len(df)) else 0.0
        bar = self._st.ths_bar(code, prev_close)
        if not bar:
            return df
        self._st.calls["ths_daily"] = self._st.calls.get("ths_daily", 0) + 1
        if df is None or not len(df):
            return pd.DataFrame([bar])
        return pd.concat([df, pd.DataFrame([bar])], ignore_index=True)


# ---------------------------------------------------------------- 对外 API


def _base_pro():
    """取**裸**的限流 pro（临时摘掉覆盖层，避免 enable 二次调用时递归）。"""
    import datahub.rate_limit as rl
    prev = rl.get_override()
    rl.set_override(None)
    try:
        return rl.get_pro()
    finally:
        rl.set_override(prev)


def today_str(now: datetime | None = None) -> str:
    cur = now or datetime.now(SHANGHAI)
    if cur.tzinfo is None:
        cur = cur.replace(tzinfo=SHANGHAI)
    return cur.astimezone(SHANGHAI).strftime("%Y%m%d")


def is_trading_day(pro, date: str) -> bool:
    try:
        cal = pro.trade_cal(exchange="SSE", start_date=date, end_date=date)
        return bool(len(cal) and int(cal.iloc[0]["is_open"]) == 1)
    except Exception:  # noqa: BLE001
        return False


def prev_trading_day(pro, date: str, lookback: int = 40) -> str:
    d0 = datetime.strptime(date, "%Y%m%d")
    start = (d0 - timedelta(days=lookback)).strftime("%Y%m%d")
    try:
        cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=date)
        opens = sorted(str(x) for x in cal[cal["is_open"] == 1]["cal_date"]
                       if str(x) <= date)
    except Exception:  # noqa: BLE001
        return ""
    return opens[-2] if len(opens) >= 2 else (opens[-1] if opens else "")


def enable(codes: list[str] | None = None, *, now: datetime | None = None,
           require_moment: bool = True) -> bool:
    """启用叠加层。返回是否真的启用（False = 非交易日 / 非盘中，按原有口径走）。

    codes : 限定股票池（默认取 `stock_basic` 全市场 —— 只有全市场才能推算
            `limit_list_d`，进而让 `stage` 的涨停统计有意义）。
    """
    global _STATE
    base = _base_pro()
    today = today_str(now)
    moment = market_moment(now)

    if not is_trading_day(base, today):
        print(f"[realtime] {today} 非交易日 ⇒ 不启用叠加层", file=sys.stderr)
        disable()
        return False
    if require_moment and moment not in OVERLAY_MOMENTS:
        print(f"[realtime] 市况「{MOMENT_CN.get(moment, moment)}」⇒ 不启用叠加层"
              f"（官方口径已可用）", file=sys.stderr)
        disable()
        return False

    st = _State()
    st.today, st.reason = today, f"moment={moment}"
    st.prev_day = prev_trading_day(base, today)
    try:
        nb = base.stock_basic(exchange="", list_status="L",
                              fields="ts_code,name,industry")
        st.names = {str(r["ts_code"]): str(r["name"]) for _, r in nb.iterrows()}
        st.industry = {str(r["ts_code"]): str(r["industry"] or "") for _, r in nb.iterrows()}
    except Exception as e:  # noqa: BLE001
        st.reason = f"stock_basic 失败: {e}"
        print(f"[realtime] ✗ 无法取股票列表 ⇒ 不启用叠加层（{st.reason}）", file=sys.stderr)
        disable()
        return False

    if codes:
        want = set(str(c) for c in codes)
        st.names = {c: n for c, n in st.names.items() if c in want}
    st.universe = len(st.names)
    if not st.universe:
        disable()
        return False

    if st.prev_day:
        try:
            u = base.limit_list_d(trade_date=st.prev_day, limit_type="U")
            if u is not None and len(u):
                st.prev_boards = {str(c): int(t or 1)
                                  for c, t in zip(u["ts_code"], u.get("limit_times", []))}
        except Exception as e:  # noqa: BLE001
            print(f"[realtime] 上一交易日涨停名单取数失败（连板高度将按首板计）："
                  f"{str(e)[:60]}", file=sys.stderr)

    st.enabled = True
    st._base = base
    _STATE = st
    st.ensure()                      # 立刻抓一次：失败也在这里暴露，而不是稍后静默
    if not st.quotes:
        print("[realtime] ✗ 实时行情为空 ⇒ 不启用叠加层", file=sys.stderr)
        disable()
        return False
    import datahub.rate_limit as rl
    rl.set_override(_Overlay(st))
    print(f"[realtime] ✓ 叠加层已启用：目标日 {today}（上一交易日 {st.prev_day}"
          f"）· {len(st.quotes)}/{st.universe} 只 · 行情时间 {st.quote_ts or '—'}",
          file=sys.stderr)
    return True


def disable() -> None:
    """卸载叠加层（`get_pro()` 立刻回到官方口径）。"""
    global _STATE
    import datahub.rate_limit as rl
    rl.set_override(None)
    if _STATE is not None:
        _STATE.enabled = False
    _STATE = None


def is_active() -> bool:
    return bool(_STATE is not None and _STATE.enabled and _STATE.quotes)


def today() -> str:
    return _STATE.today if _STATE else ""


def state() -> _State | None:
    return _STATE


def info() -> dict:
    return _STATE.info() if _STATE else {"enabled": False, "reason": "未启用"}


def today_bar(code: str) -> dict | None:
    """该票的当日合成 bar（无快照/非当日则 None）。"""
    if not is_active():
        return None
    q = _STATE.quotes.get(str(code))
    if not q:
        return None
    return build_bar(str(code), q, _STATE.today, _STATE.name_of(str(code)))


def bar_for_limit(code: str) -> dict | None:
    """该票的当日合成 bar（不检查是否启用，供离线断言用）。"""
    if _STATE is None:
        return None
    q = _STATE.quotes.get(str(code))
    return build_bar(str(code), q, _STATE.today, _STATE.name_of(str(code))) if q else None


def _probe() -> int:
    """自检：取一次快照并打印关键状态（不安装到 rate_limit）。"""
    sys.stdout.reconfigure(encoding="utf-8")
    base = _base_pro()
    today = today_str()
    moment = market_moment()
    print(f"[probe] now={datetime.now(SHANGHAI).strftime('%Y-%m-%d %H:%M:%S')} "
          f"moment={moment}({MOMENT_CN.get(moment, moment)}) today={today} "
          f"trading={is_trading_day(base, today)}")
    ok = enable()
    print(f"[probe] enable → {ok}")
    if ok:
        st = state()
        bars = st.bars()
        ups = [r for r in st.limit_rows() if r["limit"] == "U"]
        print(f"[probe] 合成 bar {len(bars)} 条 / 推算涨停 {len(ups)} 只")
        print(f"[probe] info = {info()}")
        disable()
    return 0 if ok or not is_trading_day(base, today) else 0


if __name__ == "__main__":
    sys.exit(_probe())
