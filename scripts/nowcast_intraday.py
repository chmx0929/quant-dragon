#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""盘中梯队预览（nowcast）—— 用实时行情推算「此刻」的涨停板与连板高度（2026-10-13 新增）。

为什么需要
----------
`limit_list_d` / `daily` / `kpl_list` / `ths_daily` **全部是收盘后发布**（实测 14:00
盘中四者均返回 0 行）⇒ 09:00~15:00 之间「现在几个涨停 / 情绪在升还是退」此前无法回答。
但**实时行情是可得的**：腾讯 `qt.gtimg.cn` 批量 **300 只/请求、约 0.4s**，
全市场约 5500 只 ⇒ 19 次请求、约 8 秒即可取全。

★★ 这不是回测口径，**不得用于买入决策**（纪律 17）
--------------------------------------------------
回测定稿几何（`tp_mult = stop_mult = 6.0`、ATR / 买区 / 止损）全部基于**日线收盘 bar**。
盘中 bar 未完成 ⇒ 用它算出的价位与回测**不同源**；且在品种间「口径更自洽」不构成
改几何的理由（纪律 17），要改必须先回测证明正增量。
⇒ 本脚本**只输出「情绪状态预览」**，**不产出买入清单、不写任何已封存交付件**。
★ 同一交易日的不同时刻结论会不同（封板 / 炸板动态变化）—— **单次快照不是「今日结论」**。

方法（已在 20261012 交叉验证通过）
----------------------------------
推算涨停 = 「现价 == 涨停价」，**涨停价直接取行情源给出的字段**（腾讯第 47 位），
不自己算舍入（各板块 10/20/5/30% 的取整规则容易错）。

验证（2026-10-13 实跑，脚本内 `--validate 20261012` 可复现）：
  · 用 `daily(20261012)` 推算 ⇒ **47** 只；官方 `limit_list_d(limit='U')` ⇒ **46** 只；
  · **官方 46 只全部被推算命中**（「官方有推算无」= 空集）；
  · 推算多出 1 只 = `*ST仕净 301030.SZ`（ST 股，官方口径不收）。
  ⇒ **排除 ST 后与官方完全一致（46 = 46）**。

用法
----
    E:/anaconda3/python.exe scripts/nowcast_intraday.py                  # 盘中预览
    E:/anaconda3/python.exe scripts/nowcast_intraday.py --prev 20261012  # 指定对比基准日
    E:/anaconda3/python.exe scripts/nowcast_intraday.py --no-write       # 只打印不落盘
    E:/anaconda3/python.exe scripts/nowcast_intraday.py --validate 20261012  # 复现交叉验证

产出
----
`data/live/nowcast_<YYYYMMDD_HHMM>.json`（每次运行新文件，**不覆盖**既有产物）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, LIMIT_UP_DIR, resolve_trade_date  # noqa: E402
from datahub.freeze import frozen_write_json  # noqa: E402

OUT_DIR = DATA_DIR / "live"
OUT_DIR.mkdir(parents=True, exist_ok=True)

#: 腾讯行情地址（无需鉴权、无需积分）
QT_URL = "https://qt.gtimg.cn/q="
#: 单次请求代码数（实测 300 只/请求稳定返回 300 条、约 0.4s）
BATCH = 300
#: 请求间隔（礼貌限速；19 次请求总耗时约 8s + 4.75s）
SLEEP = 0.25
#: 腾讯字段位（下标即 `~` 分隔后的位置，已用 sh601179 实测核对）
F = {"name": 1, "price": 3, "pre_close": 4, "open": 5, "vol": 6,
     "quote_ts": 30, "pct_chg": 32, "high": 33, "low": 34,
     "amount_wan": 37, "turnover": 38, "limit_up_px": 47, "limit_dn_px": 48}

CAVEATS = [
    "★ 非回测口径：回测定稿几何基于日线收盘 bar；盘中 bar 未完成，价位与回测不同源"
    "（纪律 17）。本产物**不构成买入清单**。",
    "★ 动态漂移：封板/炸板随时变化 ⇒ 同一交易日不同时刻结论不同，**单次快照不是「今日结论」**。",
    "★ 连板高度 = 上一交易日官方 `limit_list_d(limit='U').limit_times` + 1（不在该集合里的记首板）；"
    "ladder 的 `boards` 只作兜底。⇒ 昨日涨停而今日再涨停才可能 >1 板，口径上**不应低估**；"
    "但若昨日涨停股未被官方 U 收录（如 ST），其连板仍会记成首板。",
    "★ 题材聚合用上一交易日 `ladder` 的标签（kpl `kpl_list` 盘中不发布，无当日标签可用）"
    "⇒ 昨日没进梯队的票记为 `(今日新涨停)`，昨日涨停但无标签的记为 `(昨日涨停·无标签)`；"
    "**两者都不代表「没有题材」**。",
    "★ 数据源为腾讯公开行情（`qt.gtimg.cn`），非 tushare 口径，未接入 `datahub/` 适配器 ⇒ "
    "**无指纹、不可用于回测**。",
]


def _ts_symbol(ts_code: str) -> str:
    """`601179.SH` → `sh601179`（北交所需 `bj` 前缀，用 `sz` 会取不到）。"""
    n = str(ts_code)[:6]
    suf = str(ts_code).split(".")[-1].upper()
    pre = "sh" if suf == "SH" else "bj" if suf == "BJ" else "sz"
    return pre + n


def _to_f(x, d=0.0):
    try:
        v = float(x)
        return v
    except (TypeError, ValueError):
        return d


def parse_qt_payload(text: str) -> dict[str, dict]:
    """解析腾讯行情响应（**纯函数**，便于离线测试：`v_<sym>="a~b~c";` 多条）。

    ★ 为什么要单独抽出来：字段位（下标）是与**外部格式的硬约定**，改错会**静默算错**
      （比如把涨停价读成别的列，就再也推不出涨停）。抽成纯函数才能用固定串做可证伪断言。
    """
    out: dict[str, dict] = {}
    for seg in text.split(";"):
        seg = seg.strip()
        if not seg.startswith("v_"):
            continue
        head, _, payload = seg.partition("=")
        symbol = head[2:].strip()
        if len(symbol) < 8:
            continue
        f = payload.strip().strip('"').split("~")
        if len(f) <= max(F.values()):
            continue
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
        url = QT_URL + ",".join(_ts_symbol(c) for c in chunk)
        try:
            r = subprocess.run(["curl", "-s", "--max-time", "20", url],
                               capture_output=True, check=False)
            text = r.stdout.decode("gbk", "ignore")
        except Exception as e:  # noqa: BLE001
            print(f"[nowcast] 第 {i // BATCH + 1} 批请求异常：{type(e).__name__}: "
                  f"{str(e)[:60]}", file=sys.stderr)
            fails += len(chunk)
            continue
        got = parse_qt_payload(text)
        out.update(got)
        fails += len(chunk) - len(got)
        time.sleep(SLEEP)
    return out, fails


def derive_limit_up(quotes: dict[str, dict], names: dict[str, str]) -> list[dict]:
    """推算「此刻封板」的股票。★ 排除 ST（与官方 `limit_list_d` 口径一致，见模块 docstring）。"""
    rows = []
    for code, q in quotes.items():
        nm = names.get(code, q.get("name") or "")
        if "ST" in str(nm):          # ST 不纳入（官方 U 口径不含 ST）
            continue
        px = _to_f(q.get("price"))
        lim = _to_f(q.get("limit_up_px"))
        if px <= 0 or lim <= 0:
            continue                      # 停牌 / 无涨跌幅限制（新股首日等）
        if abs(px - lim) < 1e-6:
            rows.append({"ts_code": code, "name": nm, "price": px,
                         "pre_close": _to_f(q.get("pre_close")),
                         "limit_up_px": lim,
                         "pct_chg": _to_f(q.get("pct_chg")),
                         "amount_wan": _to_f(q.get("amount_wan"))})
    rows.sort(key=lambda r: r["ts_code"])   # 唯一 tiebreak（纪律 6/7）
    return rows


def prev_context(prev_date: str) -> tuple[set, dict, dict, int, dict]:
    """上一交易日的涨停集合、连板高度、题材标签、题材成分（用于递推与聚合）。

    连板高度**优先取官方 `limit_list_d.limit_times`**（覆盖 46 家），
    其次才退到 `ladder_<prev>.json` 的 `boards`（只含有题材的 39 家）。
    ★ 覆盖率差异会直接影响「最高板」：只靠 ladder 会把不在 ladder 里的连板票记成首板。
    """
    pro = _pro()
    prev_u: set = set()
    boards: dict[str, int] = {}
    try:
        off = pro.limit_list_d(trade_date=prev_date)
        u = off[off["limit"] == "U"]
        prev_u = set(u["ts_code"])
        boards = {str(c): int(t or 1) for c, t in zip(u["ts_code"], u["limit_times"])}
    except Exception as e:  # noqa: BLE001
        print(f"[nowcast] 取 {prev_date} 官方涨停失败：{str(e)[:70]}", file=sys.stderr)
    theme: dict[str, str] = {}
    theme_codes: dict[str, list[str]] = {}
    p = LIMIT_UP_DIR / f"ladder_{prev_date}.json"
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        for grp in (d.get("ladders") or []):
            for r in (grp.get("rows") or []):
                code = str(r.get("ts_code") or "")
                if not code:
                    continue
                # 官方 limit_times 缺失时才用 ladder 的 boards 兜底（不覆盖更权威的值）
                boards.setdefault(code, int(r.get("boards") or 1))
                th = str(r.get("reason") or grp.get("theme") or "")
                theme[code] = th
                theme_codes.setdefault(th, []).append(code)
        dmax = max((int(g.get("max_boards") or 0) for g in (d.get("ladders") or [])), default=0)
    else:
        dmax = 0
    return prev_u, boards, theme, dmax, theme_codes


def _pro():
    from datahub.rate_limit import get_pro
    return get_pro()


def validate(date: str) -> int:
    """★ 复现交叉验证：用日线收盘推算涨停 vs 官方 `limit_list_d(limit='U')`。"""
    pro = _pro()
    d = pro.daily(trade_date=date)
    b = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
    names = dict(zip(b["ts_code"], b["name"]))

    def limit_pct(code: str, nm: str) -> float:
        n = code[:6]
        if code.endswith(".BJ"):
            return 0.30
        if n.startswith(("300", "301", "688", "689")):
            return 0.20
        return 0.05 if "ST" in str(nm) else 0.10

    derived = set()
    for code, pre, close in zip(d["ts_code"], d["pre_close"], d["close"]):
        pre, close = _to_f(pre), _to_f(close)
        if pre <= 0:
            continue
        nm = names.get(code, "")
        if "ST" in str(nm):
            continue                                   # 与线上推算口径一致：排除 ST
        tgt = round(pre * (1 + limit_pct(code, nm)) + 1e-9, 2)
        if abs(close - tgt) < 1e-6:
            derived.add(code)
    off = pro.limit_list_d(trade_date=date)
    official = set(off[off["limit"] == "U"]["ts_code"])
    print(f"[validate] {date}  推算(排除ST) {len(derived)} / 官方U {len(official)} / "
          f"交集 {len(derived & official)}")
    print(f"[validate] 官方有推算无：{sorted(official - derived) or '无'}")
    print(f"[validate] 推算有官方无：{sorted(derived - official) or '无'}")
    ok = not (official - derived)
    print(f"[validate] 判据（官方集合必须被推算完全覆盖）：{'✓ 通过' if ok else '✗ 失败'}")
    return 0 if ok else 1


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--prev", default=None, help="对比基准日（上一交易日）；不传则自动取")
    ap.add_argument("--no-write", action="store_true", help="只打印，不落盘")
    ap.add_argument("--validate", default=None, metavar="YYYYMMDD",
                    help="复现「推算涨停 vs 官方口径」的交叉验证后退出")
    args = ap.parse_args()

    if args.validate:
        return validate(args.validate)

    base, src = resolve_trade_date(None)          # 最近一个已完成交易日
    prev = args.prev or base
    print(f"[nowcast] 对比基准日 {prev}（{src}）；实时行情来自腾讯 qt.gtimg.cn",
          file=sys.stderr)

    pro = _pro()
    b = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
    names = dict(zip(b["ts_code"], b["name"]))
    codes = list(b["ts_code"])
    codes.sort()                                   # 确定性顺序（纪律 6/7）

    t0 = time.time()
    quotes, fails = fetch_quotes(codes)
    print(f"[nowcast] 行情快照 {len(quotes)} 只（失败 {fails}）耗时 {time.time() - t0:.1f}s",
          file=sys.stderr)

    ups = derive_limit_up(quotes, names)
    prev_u, boards, theme, prev_max, theme_codes = prev_context(prev)
    qts = ""
    for q in quotes.values():
        s = str(q.get("quote_ts") or "")
        if len(s) == 14 and s.isdigit() and s > qts:
            qts = s

    # ★ 题材「延续 vs 熄火」预览：昨日各题材的涨停股，今天还有几只封板。
    #   这才是「发酵期是否延续」在盘中的可观测代理 —— 收盘前没有别的办法拿到。
    up_set = {r["ts_code"] for r in ups}
    follow = []
    for th, codes in theme_codes.items():
        cs = sorted(set(codes))
        still = sorted(c for c in cs if c in up_set)
        follow.append({"theme": th, "prev_n": len(cs), "still_n": len(still),
                       "rate": round(len(still) / len(cs), 3) if cs else 0.0,
                       "still": still})
    follow.sort(key=lambda x: (-x["rate"], -x["prev_n"], x["theme"]))

    hist: dict[str, int] = {}
    for r in ups:
        nb = int(boards.get(r["ts_code"], 0)) + 1 if r["ts_code"] in boards else 1
        r["boards"] = nb
        r["in_prev_u"] = r["ts_code"] in prev_u
        # ★ 标签必须分清「昨日没涨停」与「昨日涨停但无题材标签」——两者含义完全不同。
        r["theme"] = theme.get(r["ts_code"]) or (
            "(昨日涨停·无标签)" if r["in_prev_u"] else "(今日新涨停)")
        hist[str(nb)] = hist.get(str(nb), 0) + 1
    max_b = max((r["boards"] for r in ups), default=0)

    by_theme: dict[str, dict] = {}
    for r in ups:
        e = by_theme.setdefault(r["theme"], {"theme": r["theme"], "n": 0, "max_boards": 0})
        e["n"] += 1
        e["max_boards"] = max(e["max_boards"], r["boards"])
    themes = sorted(by_theme.values(), key=lambda x: (-x["n"], -x["max_boards"], x["theme"]))

    out = {
        "kind": "intraday_nowcast", "schema": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "quote_ts": qts, "trade_date": datetime.now().strftime("%Y%m%d"),
        "prev_date": prev, "source": "tencent qt.gtimg.cn",
        "n_quotes": len(quotes), "n_failed": fails, "n_codes": len(codes),
        "limit_up": {"n": len(ups), "prev_n": len(prev_u),
                     "delta": len(ups) - len(prev_u),
                     "max_boards": max_b, "prev_max_boards": prev_max},
        "boards_hist": dict(sorted(hist.items(), key=lambda kv: int(kv[0]))),
        "themes": themes,
        "prev_theme_follow": follow,
        "rows": ups,
        "not_for_trading": True,
        "caveats": CAVEATS,
    }

    print(f"\n{'=' * 74}")
    print(f"盘中梯队预览（nowcast）  行情时间 {qts or '—'}  对比基准日 {prev}")
    print(f"{'=' * 74}")
    print(f"实时涨停 {len(ups)} 家（上一交易日 {len(prev_u)} 家，环比 "
          f"{len(ups) - len(prev_u):+d}）")
    print(f"最高板 {max_b} 板（上一交易日 {prev_max} 板）")
    print(f"连板分布：{out['boards_hist']}")
    print("\n按题材（标签取上一交易日；`(今日新涨停)` = 昨日没进梯队）：")
    for e in themes[:12]:
        print(f"  {e['theme']:<14} {e['n']:>2} 家  最高 {e['max_boards']} 板")
    print("\n★ 题材「延续 vs 熄火」（昨日各题材的涨停股今天还有几只封板）：")
    for e in follow[:12]:
        print(f"  {e['theme']:<14} 昨日 {e['prev_n']:>2} 家 → 今日封板 {e['still_n']:>2} 家"
              f"  延续率 {e['rate'] * 100:>5.1f}%")
    print("\n实时涨停明细（前 20，按连板降序/代码升序）：")
    for r in sorted(ups, key=lambda x: (-x["boards"], x["ts_code"]))[:20]:
        print(f"  {r['boards']}板  {r['ts_code']}  {r['name']:<8} {r['price']:>7.2f}  "
              f"{r['theme']}")
    print("\n⚠️ 这不是买入清单，也不是「今日结论」——盘中封板/炸板随时变化。"
          "回测口径基于日线收盘 bar，详见 caveats。")

    if not args.no_write:
        p = OUT_DIR / f"nowcast_{datetime.now().strftime('%Y%m%d_%H%M')}.json"
        st, _det = frozen_write_json(p, out, label="nowcast",
                                     artifact_date=datetime.now().strftime("%Y%m%d"))
        print(f"\n[nowcast] → {p}（写入状态 {st}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
