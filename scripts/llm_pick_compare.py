# -*- coding: utf-8 -*-
"""三方同口径对比：c_all3 / 直接 LLM / 上证指数（T+1 开盘买、T+3 开盘卖）。

直接 LLM 的公平性约束
- 与 c_all3 使用**同一每日候选池**；
- 屏蔽股票名称与代码，只给匿名 ID + T 日量价/题材特征，避免凭记忆得知后势；
- temperature=0、逐日结果落盘可复查，非法/缺失答案不静默替换；
- 与系统共用 `short_horizon.simulate`，整手、真实费率、容量和开盘退出一致。

示例：
  python scripts/llm_pick_compare.py --start 20250701 --sample-days 30 --batch-days 5
"""
from __future__ import annotations

import argparse
import bisect
import concurrent.futures
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B
from quant.backtest.short_horizon import ShortConfig, simulate
from quant.news import llm_judge
from scripts.short_optimize import _c_all3

CACHE = ROOT / "data" / "llm_cache" / "pick_compare.jsonl"
SCHEMA = 2


def _cid(i: int) -> str:
    """匿名候选 ID：A01..A40，避免 A–Z 之后出现不可选的非法字符。"""
    return f"A{i + 1:02d}"


def _load_cache() -> dict[str, dict]:
    out = {}
    if CACHE.exists():
        for line in CACHE.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
                if d.get("schema") == SCHEMA and d.get("model") == llm_judge.model_name():
                    out[d["signal_date"]] = d
            except (ValueError, KeyError):
                continue
    return out


def _append_cache(row: dict) -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    with CACHE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _features(days, mkt, lims, th, hist, plan):
    streak, prev = {}, set()
    out = {}
    for k in sorted(x for x in plan if isinstance(x, int)):
        if k + 1 >= len(days):
            continue
        orders = plan[k]
        today = {o["theme"] for o in orders}
        for t in today:
            streak[t] = streak.get(t, 0) + 1 if t in prev else 1
        prev = today
        rows = []
        for od in orders:
            hh = hist.get(od["code"]); f = {}
            if hh:
                p = bisect.bisect_left(hh["idx"], k)
                if 0 <= p < len(hh["idx"]):
                    cl, am, hi, lo = hh["c"], hh["amt"], hh["h"], hh["l"]
                    if p >= 20:
                        m20 = sum(cl[p - 19:p + 1]) / 20
                        f["ma20"] = abs(cl[p] / m20 - 1) * 100 if m20 else 99.0
                    if p >= 5:
                        a5 = sum(am[p - 5:p]) / 5
                        f["vr"] = am[p] / a5 if a5 else 1.0
                        f["ret5"] = (cl[p] / cl[p - 5] - 1) * 100 if cl[p - 5] else 0.0
                    if p >= 3:
                        f["mom3"] = (cl[p] / cl[p - 3] - 1) * 100 if cl[p - 3] else 0.0
                    span = hi[p] - lo[p]
                    f["close_pos"] = (cl[p] - lo[p]) / span if span > 0 else 0.5
                    f["amt_yi"] = float(am[p] or 0) / 1e5
                    f["amt"] = float(am[p] or 0)       # c_all3 的排序字段（tushare 千元）
                    f["pct"] = float(hh["pc"][p] or 0)
            f["heat"] = len((lims.get(days[k]) or set()) & th.get(od["theme"], set()))
            f["streak"] = streak.get(od["theme"], 1)
            rows.append({"code": od["code"], "theme": od["theme"], **f})
        if rows:
            out[k] = rows
    return out


def _prompt(batch: list[tuple[str, list[dict]]]) -> str:
    lines = [
        "你是独立的 A 股短打量化选股器。目标：次日开盘买入，第 3 个交易日开盘卖出。",
        "每个交易日只能从给定候选中选 1 个匿名 ID，不得引入外部信息或猜测真实股票名称/代码。",
        "依据题材强度、个股相对位置、成交额、量比、短动量与收盘质量综合判断；",
        "不要机械地偏好低价、低市值或单纯放量。输出严格 JSON：",
        '{"picks":[{"day":"YYYYMMDD","id":"A01","confidence":0.0,"reason":"不超过30字"}]}',
        "每个 day 必须恰好出现一次，id 必须属于当日候选。",
    ]
    for day, rows in batch:
        lines.append(f"\n交易日 {day}：")
        for i, r in enumerate(rows):
            cid = _cid(i)
            lines.append(
                f"{cid}: 题材={r['theme']}, 题材涨停数={r.get('heat',0)}, 连续启动={r.get('streak',1)}天, "
                f"距MA20={r.get('ma20',99):.2f}%, 当日涨跌={r.get('pct',0):.2f}%, "
                f"3日动量={r.get('mom3',0):.2f}%, 5日动量={r.get('ret5',0):.2f}%, "
                f"成交额={r.get('amt_yi',0):.2f}亿, 量比={r.get('vr',1):.2f}, "
                f"收盘位置={r.get('close_pos',0.5):.2f}")
    return "\n".join(lines)


def _llm_batch(batch, key: str) -> dict[str, dict]:
    raw = llm_judge._post_chat([
        {"role": "system", "content": "只输出符合用户指定结构的 JSON，不要解释。"},
        {"role": "user", "content": _prompt(batch)},
    ], key=key, base_url=llm_judge.DEFAULT_BASE_URL,
       model=llm_judge.model_name(), timeout=90)
    obj = json.loads(raw)
    out = {}
    for p in obj.get("picks") or []:
        day = str(p.get("day") or "")
        out[day] = p
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认取本地行情缓存最早日")
    ap.add_argument("--end", default=None)
    ap.add_argument("--sample-days", type=int, default=30)
    ap.add_argument("--batch-days", type=int, default=5)
    ap.add_argument("--max-batches", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4, help="LLM 批次并发数（结果按日缓存）")
    a = ap.parse_args()
    key = llm_judge.api_key()
    if not key:
        print("未配置 LLM_API_KEY，无法运行直接 LLM 组", file=sys.stderr)
        return 2
    end, _ = B.resolve_trade_date(a.end)
    if not a.start:
        caches = sorted(B.CACHE_DIR.glob("marketx_*.pkl"), key=lambda f: f.stem.split("_")[1])
        a.start = caches[0].stem.split("_")[1] if caches else "20240102"
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th = B.PF.load_themes_cached(pro, 40)
    hist = B.OF.build_hist_ohlc(mkt, days, set().union(*th.values()))
    plan = B.build_plans(days, mkt, lims, th, hist, 1, 3,
                         tp_mult=6.0, stop_mult=12.0, selector_mode="small")
    feat = _features(days, mkt, lims, th, hist, plan)
    ks = [k for k in sorted(feat) if isinstance(k, int)][-a.sample_days:]
    cache = _load_cache()

    pending = []
    for k in ks:
        day = days[k]
        if day not in cache:
            pending.append((k, day))
    batches = [pending[i:i + a.batch_days] for i in range(0, len(pending), a.batch_days)]
    if a.max_batches:
        batches = batches[:a.max_batches]
    def _handle(group, ans) -> None:
        for k, day in group:
            rows = feat[k]
            p = ans.get(day)
            if not p:
                print(f"  ⚠ {day} 缺答案", file=sys.stderr)
                continue
            cid = str(p.get("id") or "").upper()
            try:
                idx = int(cid[1:]) - 1 if cid.startswith("A") else -1
            except ValueError:
                idx = -1
            if not (0 <= idx < len(rows)):
                print(f"  ⚠ {day} 非法 id={cid}", file=sys.stderr)
                continue
            row = dict(rows[idx])
            row.update({"schema": SCHEMA, "model": llm_judge.model_name(),
                        "signal_date": day, "id": cid,
                        "confidence": p.get("confidence"), "reason": p.get("reason")})
            cache[day] = row
            _append_cache(row)
            print(f"  {day} → {cid} {row['code']} {row['theme']}", flush=True)

    def _call(group):
        return group, _llm_batch([(day, feat[k]) for k, day in group], key)

    # 网络调用并行，缓存写入仍在主线程，避免 JSONL 竞争；失败批次只记缺失，不冒充有答案。
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
        futures = {pool.submit(_call, group): (bi, group) for bi, group in enumerate(batches, 1)}
        for fut in concurrent.futures.as_completed(futures):
            bi, group = futures[fut]
            print(f"[llm] 批次 {bi}/{len(batches)} 返回：{group[0][1]}~{group[-1][1]}", flush=True)
            try:
                _, ans = fut.result()
            except Exception as e:
                print(f"  ✗ {type(e).__name__}: {str(e)[:120]}", file=sys.stderr)
                continue
            _handle(group, ans)

    # 只比较 LLM 已成功给出合法答案的日期，c_all3 用完全相同的日期集合
    valid = {int(k) for k, d in ((k, days[k]) for k in ks) if d in cache}
    if not valid:
        print("没有可评估的 LLM 样本", file=sys.stderr)
        return 3

    def _signals(mode: str) -> dict:
        sig = {}
        for k in sorted(valid):
            rows = feat[k]
            if mode == "llm":
                row = next(r for r in rows if r["code"] == cache[days[k]]["code"])
            else:
                row = _c_all3(rows)[0]
            bar = (mkt.get(days[k]) or {}).get(row["code"]) or {}
            sig[k] = [{"code": row["code"], "theme": row["theme"],
                       "signal_date": days[k],
                       "amount_yuan": float(bar.get("amount") or 0) * 1000}]
        return sig

    print(f"\n可评估信号日 {len(valid)}（{days[min(valid)]}~{days[max(valid)]}）")
    print(f"{'组':12s}{'笔数':>6s}{'胜率':>8s}{'均笔净':>9s}{'累计净':>10s}{'最大回撤':>10s}{'均笔毛':>9s}")
    result = {"start": a.start, "end": end, "sample_days": len(valid),
              "model": llm_judge.model_name(),
              "window": [days[min(valid)], days[max(valid)]], "groups": {}}
    for mode in ("c_all3", "llm"):
        out = simulate(days, mkt, _signals(mode), ShortConfig(hold_days=3, capital=1_000_000, max_positions=3))
        raws = [t["exit_price"] / t["entry_price"] - 1 for t in out["trades"]]
        raw_mean = sum(raws) / len(raws) * 100 if raws else 0
        result["groups"][mode] = {
            "n_trades": out["n_trades"], "win_pct": out["win_pct"],
            "mean_trade_pct": out["mean_trade_pct"], "return_pct": out["return_pct"],
            "max_drawdown_pct": out["max_drawdown_pct"], "raw_mean_pct": raw_mean,
            "unresolved_positions": out.get("unresolved_positions"),
        }
        print(f"{mode:12s}{out['n_trades']:>6d}{(out['win_pct'] or 0):>7.1f}%"
              f"{(out['mean_trade_pct'] or 0):>+8.2f}%{out['return_pct']:>+9.1f}%"
              f"{-out['max_drawdown_pct']:>+9.1f}%{raw_mean:>+8.2f}%")

    # 指数：同一组信号日的 T+1 开盘至 T+3 开盘，毛收益；另给全样本买入持有。
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1])
    idx = idx.sort_values("trade_date")
    imap = {str(r["trade_date"]): r for _, r in idx.iterrows()}
    irets = []
    for k in sorted(valid):
        if k + 3 >= len(days):
            continue
        b1, b2 = imap.get(days[k + 1]), imap.get(days[k + 3])
        if b1 is not None and b2 is not None:
            irets.append(float(b2["open"]) / float(b1["open"]) - 1)
    if irets:
        result["groups"]["index_h3"] = {
            "n_trades": len(irets),
            "win_pct": sum(x > 0 for x in irets) / len(irets) * 100,
            "raw_mean_pct": sum(irets) / len(irets) * 100,
        }
        print(f"{'上证同频H3':12s}{len(irets):>6d}{sum(x>0 for x in irets)/len(irets)*100:>7.1f}%"
              f"{'—':>9s}{'—':>10s}{'—':>10s}{sum(irets)/len(irets)*100:>+8.2f}%")
    first, last = imap.get(days[min(valid) + 1]), imap.get(days[max(valid)])
    if first is not None and last is not None:
        bh = float(last["close"]) / float(first["open"]) - 1
        result["groups"]["index_buy_hold"] = {"return_pct": bh * 100}
        print(f"上证买入持有（{days[min(valid)+1]}~{days[max(valid)]}）：{bh*100:+.2f}%")
    out_path = ROOT / "artifacts" / f"llm_compare_{a.start}_{a.sample_days}_{llm_judge.model_name()}.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
