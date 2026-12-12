#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键流水线：项目选股 → Tushare 个股研究 → 最终买卖结论。

用途
----
替代原先 09:00 只跑 `engine.pick` 的定时任务。一次执行完成：
  ① `engine.pick` 选股（自动判定时点：盘前=上一交易日 / 盘中=今日叠加 / 收盘后=今日官方）
  ② 从产物 JSON 的 `result.buy_recommendations` 读可下单清单（**不手工抄，避免与选股结论漂移**）
  ③ 对每只跑 Tushare 全景取数（27 个接口）+ 指标计算
  ④ 用「四硬条件」出结论：A 在买区 / B 盈利 / C 现金流 / D 估值分位
  ⑤ 生成 `reports/panorama-<as_of>.html`，并把结论表格打到 stdout

设计约束（沿用项目纪律）
----------------------
· 基准日一律取 pick 产物里的 `as_of`，**不取 today** —— 盘前跑时 as_of 是上一交易日。
· 各脚本通过 `data/panorama/context.json` 传参，不改它们的默认行为（单独跑仍可用）。
· 任何一只取数失败不中断整体，报告里标注失败接口。
· stdout 只放结论，诊断信息走 stderr（便于定时任务原样粘贴）。

用法
----
    E:/anaconda3/python.exe scripts/daily_panorama.py
    E:/anaconda3/python.exe scripts/daily_panorama.py --date 20261021   # 指定基准日
    E:/anaconda3/python.exe scripts/daily_panorama.py --skip-pick       # 复用已有选股产物
    E:/anaconda3/python.exe scripts/daily_panorama.py --max 5           # 只研究前 N 只
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)  # 允许 `from scripts import daily_guard`
PY = sys.executable
PAN = os.path.join(ROOT, "data", "panorama")      # ★ 代码在 scripts/panorama，数据在 data/panorama
CTX = os.path.join(PAN, "context.json")


def log(msg):
    """诊断信息统一走 **stderr** —— stdout 只留推送正文/结论。"""
    print(msg, file=sys.stderr, flush=True)


# ---------- ★ 心跳登记（2026-10-22 接通） ----------
# 背景（记忆 §2-F/34a）：心跳唯一写入点是 `daily_guard.begin()/record()`，而 09:00
# 自动化只跑本脚本（`run_step` 不登记）⇒ 自动化的执行对心跳完全不可见，看门狗据此
# 结构性误报（已删）。这里把登记**内联进主流程**，使「跑 daily_panorama」本身即留下心跳。
# 心跳体系自身异常只 fail-visible（记 stderr），**不打断**选股/报告主流程。
def _hb_begin():
    """开一轮心跳（登记 run 开始时间）；失败只记 stderr，**不打断**主流程。"""
    try:
        from scripts import daily_guard as DG
        return DG.begin()
    except Exception as e:  # noqa: BLE001
        log(f"[heartbeat] 开轮失败（{type(e).__name__}: {str(e)[:80]}）")
        return None


def _hb(step, status, detail=""):
    """登记单步结果（`status ∈ ok / skip / fail`）；同样 fail-visible 不抛。

    ★ `status` 只允许 ok/skip/fail：用别的字符串会让 `check()` 的漏跑判据失效。
    """
    try:
        from scripts import daily_guard as DG
        DG.record(step, status, detail)
    except Exception as e:  # noqa: BLE001
        log(f"[heartbeat] 登记 {step} 失败（{type(e).__name__}: {str(e)[:80]}）")


def _hb_check():
    """收轮校验：必跑步骤是否都有非 fail 记录、有无漏跑 ⇒ 打 `ALERT_NEEDED` 标记。

    ★ `ALERT_NEEDED=1` 是给上层（自动化/人）**唯一**的告警信号，
      必须在 stderr 显式打出来，不能只留在返回值里。
    """
    try:
        from scripts import daily_guard as DG
        ok, problems, info = DG.check(80.0)
        if ok:
            log(f"[heartbeat] ✓ 本轮健康（{info.get('n_steps')} 步全非 fail、无漏跑；"
                f"ALERT_NEEDED=0）")
        else:
            for p in problems:
                log(f"[heartbeat] ALERT: {p}")
            log("[heartbeat] ALERT_NEEDED=1")
        return ok
    except Exception as e:  # noqa: BLE001
        log(f"[heartbeat] 判定失败（{type(e).__name__}: {str(e)[:80]}）")
        return None


def run_step(name, cmd, timeout=1800):
    """跑一个子进程，实时回显到 stderr。返回 (ok, stdout, stderr)。"""
    log(f"\n=== [{name}] {' '.join(cmd[-3:])} ===")
    t0 = datetime.now()
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        # ★ 2026-11-14：原实现不捕获 ⇒ 超时直接抛穿，跳过 _hb_check()，心跳停在半轮。
        dur = (datetime.now() - t0).total_seconds()
        log(f"=== [{name}] TIMEOUT >{timeout}s 用时 {dur:.0f}s ===")
        return False, "", f"timeout>{timeout}s"
    dur = (datetime.now() - t0).total_seconds()
    if p.stderr:
        log(p.stderr.rstrip()[-4000:])
    log(f"=== [{name}] exit={p.returncode} 用时 {dur:.0f}s ===")
    return p.returncode == 0, p.stdout, p.stderr


_PICK_RE = re.compile(r"^pick_(\d{8})_(\d{4})\.json$")
#: `engine.pick` 在 stderr 打印的产物路径行：`[pick] → <abs>/pick_<date>_<HHMM>.json`
_PICK_OUT_RE = re.compile(r"\[pick\]\s*→\s*(.+?pick_\d{8}_\d{4}\.json)")


def pick_output_from_stderr(stderr: str):
    """从 `engine.pick` 的 stderr 里解析**本次**产物的 JSON 路径。

    ★ 这是唯一无歧义的「刚写的这一份」来源：目录扫描靠文件名里的日期+时分排序，
      跨过午夜就会失真（次日 00:05 写入的 `_0005` 排在前一天 `_2053` **之前**），
      而本次运行自己打印的路径不会错。解析失败返回 None，由调用方回退。
    """
    hits = _PICK_OUT_RE.findall(stderr or "")
    return hits[-1].strip() if hits else None


def _pick_meta(p):
    """读产物内部的 as_of / generated_at / data_freshness.ok（显式事实，不看 mtime）。"""
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return "", "", None
    return (str(d.get("as_of") or ""), str(d.get("generated_at") or ""),
            (d.get("data_freshness") or {}).get("ok"))


def latest_pick_json(as_of=None):
    """取最近一次 pick 产物 JSON（**仅作回退**：`--skip-pick` 或 stderr 解析失败时）。

    优先同 `as_of`，其次「as_of 不晚于目标日且数据就绪」的最新一份。
    ★ 判据刻意用产物内的 as_of / generated_at（显式事实），不用 `st_mtime`（纪律 15）。
    ★ 它回答的是「目录里最新的一份」，**不保证**是「本次刚跑的那一份」——
      正常路径请用 `pick_output_from_stderr()`。

    ★ 2026-11-09 修回退 bug（用户实测：昨晚有推荐、周一盘前变成「今日不买」）：
      原回退直接按 `(日期, 时分)` 取全目录最大，于是跨周会抓到周六
      `pick_20261108_2147.json` —— 那份 `as_of=20261108` 无行情、自己写着
      `data_freshness.ok=false`「0 推荐是数据未就绪，不是策略结论」，
      结果把「数据没到」播成了「今天没好票」。
      ⇒ 回退必须 fail-closed：排除数据未就绪档，且不得选 as_of 晚于目标日的产物。
    """
    cands = []
    for p in glob.glob(os.path.join(ROOT, "data", "live", "pick_*.json")):
        m = _PICK_RE.match(os.path.basename(p))
        if m:
            cands.append((m.group(1), m.group(2), p))
    if not cands:
        return None
    if as_of:
        same = [c for c in cands if c[0] == str(as_of)]
        if same:
            # ★★ 2026-11-05 修 bug（用户实测：今天 08:05 跑完，档案记录的却是昨天的文件）：
            #   同一天多轮运行时，文件名里的时分**不代表新旧**——
            #   盘前 0822 的产物会被前一日盘中 1359 的产物盖住（1359 > 0822）。
            #   ⇒ 按产物内部的 `generated_at`（显式事实）排序，取不到再退回文件名。
            same.sort(key=lambda c: (_pick_meta(c[2])[1] or f"{c[0]}{c[1]}"))
            ready = [c for c in same if _pick_meta(c[2])[2] is not False]
            # ★ 2026-11-14：同日全部「数据未就绪」时必须 fail-closed 返回 None，
            #   不能把未就绪档当回退（本函数的 docstring 与 11-09 事故都要求如此，
            #   旧实现只在跨日分支遵守）。None 由调用方按「缺产物」处理。
            return ready[-1][2] if ready else None
    limit = str(as_of) if as_of else ""
    pool = []
    for d, hh, p in cands:
        ia, gen, ok = _pick_meta(p)
        if ok is False:                      # 数据未就绪档不参与回退
            continue
        if limit and ia and ia > limit:      # 晚于目标日的产物不是「本次」
            continue
        pool.append((ia or d, gen or hh, p))
    if not pool:
        return None                          # fail-closed：宁可报缺失，不改口径
    pool.sort(key=lambda c: (c[0], c[1]))
    return pool[-1][2]


def build_context(pick_path):
    """从 pick JSON 抽出写报告所需的全部口径。"""
    d = json.load(open(pick_path, encoding="utf-8"))
    res = d.get("result") or {}
    as_of = str(d.get("as_of") or "")
    recs = res.get("buy_recommendations") or []
    orders = ((d.get("action") or {}).get("orders") or {}).get("rows") or []
    wmap = {r.get("ts_code"): r for r in orders}
    picks = []
    for r in recs:
        code = r.get("ts_code")
        o = wmap.get(code) or {}
        picks.append({
            "ts_code": code,
            "name": r.get("name"),
            "theme": r.get("theme"),
            "stage": r.get("theme_stage"),
            "entry": r.get("entry") or "next_open",
            "hold_days": r.get("hold_days"),
            "stop_price": r.get("stop_price"),
            "take": None,
            "path": r.get("route"),
            "order": o.get("order_price") or o.get("price") or None,
            "weight": o.get("w_pct") or o.get("weight") or None,
            "in_zone": r.get("in_zone") or "",
        })
    # 挂单池里若有推荐清单外的票（理论上不会），补进来并标注
    codes = {p["ts_code"] for p in picks}
    for r in orders:
        if r.get("ts_code") in codes:
            continue
        picks.append({
            "ts_code": r.get("ts_code"), "name": r.get("name"),
            "theme": r.get("theme"), "stage": r.get("theme_stage"),
            "entry": r.get("entry") or "next_open",
            "hold_days": r.get("hold_days"),
            "stop_price": r.get("stop_price"), "take": None,
            "path": r.get("route"), "order": r.get("order_price") or r.get("price"),
            "weight": r.get("w_pct") or r.get("weight"),
            "in_zone": r.get("in_zone") or "",
        })
    ctx = {
        "as_of": as_of,
        # ★ moment 在 pick 产物的 `regime.moment`（非顶层），漏透传会让 ⑥⑦（台账结算/
        #   超跌反弹）的 `== "closed"` 恒为 False、从不执行（2026-10-22 修）。
        "moment": (d.get("regime") or {}).get("moment"),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "regime": d.get("regime"),
        "data_freshness": d.get("data_freshness"),
        # ★ 2026-11-14：T-1 回退成因（来自 engine.pick 产物；空串 = 正常）
        "data_pending_date": str(d.get("data_pending_date") or ""),
        "news_fetch": d.get("news_fetch"),
        "theme_source": res.get("theme_source"),
        "n_recommend": len(recs),
        "n_orders": len(orders),
        "picks": picks,
        # ★ 方案 C（2026-10-23）：LLM 兜底发现（只提示、未回测、不进选股闸门）
        "llm_discovered": (d.get("theme_meta") or {}).get("llm_discovered") or [],
        # ★ 交叉验证（2026-10-23）：关键词已分类消息的 LLM 复核（一致/分歧，只提示）
        "llm_crosscheck": (d.get("theme_meta") or {}).get("llm_crosscheck") or [],
        # ★ 盘中近似题材梯队（2026-10-23）：实时涨停名单拼的梯队（龙头/梯队/中军），只参考
        "live_theme_ladder": d.get("live_theme_ladder") or {},
        "pick_json": os.path.relpath(pick_path, ROOT).replace("\\", "/"),
    }
    return ctx


def zone_of(a):
    """★ 唯一买区口径 = **官方参考买区**（T-1 官方 bar 算出、盘中冻结）。

    为什么只留这一个（2026-10-22 定案）：
      · 回测口径是「T 日收盘算买区 → T+1 挂限价单」，买区全程固定；
        盘中动态买区（上沿 = min(技术位, 现价×1.005)）会跟着实时价走，
        「现价在买区内」几乎恒真 ⇒ A 条件零筛选力，且与回测不同源、无法被回测背书。
      · 实测：方正电机动态口径连续 7 次判 4/4，官方口径显示它高出买区上沿 9%~10%。
    仅当官方买区算不出（数据不足）时才回退系统买区，并显式标 `source`。
    """
    oz = a.get("official_zone") or {}
    if oz.get("buy_low") and oz.get("buy_high"):
        return {"lo": float(oz["buy_low"]), "hi": float(oz["buy_high"]),
                "stop": oz.get("stop"), "take": oz.get("take"),
                "source": "official", "signal_date": oz.get("signal_date")}
    pk = a.get("pick") or {}
    return {"lo": pk.get("buy_lo"), "hi": pk.get("buy_hi"),
            "stop": pk.get("stop"), "take": pk.get("take"),
            "source": "fallback_intraday", "signal_date": None}


def in_zone(zone, close):
    """现价是否落在**唯一买区**内。"""
    lo, hi = zone.get("lo"), zone.get("hi")
    if close is None or lo is None or hi is None:
        return False
    return float(lo) <= float(close) <= float(hi)


_TOPS_BEGIN = "<!-- TOPS:BEGIN -->"
_TOPS_END = "<!-- TOPS:END -->"
_HOT_QUOTES = None     # 今日强势概念的共用行情缓存（主板成分）
# ★★ 2026-11-05 修 P0-2：关键步骤失败的登记表。
#   原实现失败只 log 一行就继续出报告 ⇒「空推荐」与「数据坏了但跑完了」在产物上无法区分。
#   现在：① 每个降级点 _degrade()；② 报告顶部红色横幅；③ 推送首行同样标红。
_DEGRADED: list[str] = []
#: 本次运行对应的“最新页”文件名；preopen 才是执行权威版，intraday 不覆盖。
_PICK_HTML_NAME = "pick-latest.html"


def _pick_html_path() -> str:
    return os.path.join(ROOT, "reports", _PICK_HTML_NAME)


def _degrade(msg: str) -> None:
    """登记一次降级（幂等：同一句只记一次）。"""
    if msg and msg not in _DEGRADED:
        _DEGRADED.append(msg)
_LADDER_BEGIN = "<!-- LADDER:BEGIN -->"
_LADDER_END = "<!-- LADDER:END -->"


def _live_ladder_payload(ctx: dict):
    """用**盘中实时涨停**合成梯队 payload（与 ladder_*.json 同构，供两个渲染函数直接消费）。

    ★ 2026-11-05（用户要求「梯队数据盘中时使用盘中实时行情构建」）：
      官方 ladder_<date>.json 要收盘后才有，盘中原本只能显示"落后 1 天"的 T-1 梯队。
      engine.pick.live_theme_ladder() 已经用实时涨停名单算出了题材与逐票板数，
      本函数把它转成与官方梯队同构的结构，并标注 source=intraday。

    与官方梯队的差异（必须如实标注，不要假装等价）：
      · 无「首封时间 / 开板次数」（实时接口没有这两个字段）⇒ 显示 "—"
      · 板数由 realtime.prev_boards 递推（前一日连板 +1），可能与官方结算略有出入
      · state/desc 用简化规则推断（不是官方口径）
    """
    live = ctx.get("live_theme_ladder") or {}
    if not live.get("ok") or not (live.get("themes") or []):
        return None
    lads = []
    for t in live["themes"]:
        rows = t.get("rows") or []
        if not rows:
            continue
        tiers: dict[str, list] = {}
        for r in rows:
            tiers.setdefault(str(int(r.get("boards") or 1)), []).append(r.get("name"))
        mx = int(t.get("max_boards") or 1)
        cnt = int(t.get("limit_count") or len(rows))
        if mx <= 1:
            state, desc = "无高度", "全是首板，尚无龙头确立"
        elif cnt == 1:
            state, desc = "龙头独苗", f"{mx}板独走，梯队断层"
        elif t.get("second_boards") == 0:
            state, desc = "断层", f"{mx}板领涨，次高为首板"
        else:
            state, desc = "有梯队", f"{mx}板领涨，{t.get('second_boards')}只次高"
        lads.append({
            "theme": t["theme"], "limit_count": cnt, "max_boards": mx,
            "second_boards": t.get("second_boards"), "first_board_count": t.get("first_board_count"),
            "state": state, "desc": desc, "score": float(cnt) * 1.0,
            "dragon": t.get("dragon"), "dragon_code": "",
            "zhongjun": [], "tiers": tiers,
            "rows": [{"ts_code": r.get("ts_code"), "name": r.get("name"),
                      "boards": r.get("boards"), "amount_yi": r.get("amount_yi"),
                      "float_mv_yi": r.get("float_mv_yi"),
                      "first_time": "—", "open_times": 0, "is_zhongjun": False,
                      "reason": t["theme"]} for r in rows],
        })
    lads.sort(key=lambda x: (-int(x.get("max_boards") or 0), -int(x.get("limit_count") or 0)))
    return {"base_date": str(ctx.get("as_of") or ""), "source": "intraday",
            "overview": {"total_limit_up": live.get("total")}, "ladders": lads}


def _ladder_src(ctx: dict):
    """解析梯队：**盘中优先用实时合成**，否则读 ladder 文件（缺失则回退最近一期并报滞后天数）。

    返回 (as_of, path, payload或None, lag_days)。
    ★ 2026-11-05：盘中分支返回 lag=0 且 payload.source="intraday"，
      渲染时据此标注"盘中实时"，不再显示"落后 N 天"。
    """
    import json as _json
    _lp_live = _live_ladder_payload(ctx)
    if _lp_live is not None:
        return str(ctx.get("as_of") or ""), "<intraday>", _lp_live, 0
    as_of = str(ctx.get("as_of") or "")
    lp = os.path.join(ROOT, "data", "limit_up", f"ladder_{as_of}.json")
    lag = 0
    if not os.path.exists(lp):
        cand = sorted(glob.glob(os.path.join(ROOT, "data", "limit_up", "ladder_*.json")))
        cand = [c for c in cand if not c.endswith(".fingerprint")]
        if not cand:
            return as_of, lp, None, 0
        lp = cand[-1]                     # 文件名含日期，字典序即时间序
        try:
            _d = os.path.basename(lp).replace("ladder_", "").replace(".json", "")
            lag = len(_cal_days(_d, as_of)) if _d < as_of else 0
        except Exception:  # noqa: BLE001
            lag = 0
    try:
        with open(lp, encoding="utf-8") as f:
            return as_of, lp, _json.load(f), max(lag, 0)
    except (OSError, ValueError):
        return as_of, lp, None, 0


def _cal_days(a: str, b: str) -> list[str]:
    """粗略列出 (a, b] 之间的自然日（仅用于滞后天数提示，不做交易日精确计算）。"""
    from datetime import datetime as _dt, timedelta as _td
    try:
        d0 = _dt.strptime(a, "%Y%m%d")
        d1 = _dt.strptime(b, "%Y%m%d")
    except ValueError:
        return [a]
    out = []
    while d0 < d1:
        d0 += _td(days=1)
        out.append(d0.strftime("%Y%m%d"))
    return out


def _hot_concepts(ctx: dict, top: int = 12) -> list[dict]:
    """今日强势概念（指数维度）：按成分股实时等权涨幅排序，并标注是否已进题材池。

    ★ 2026-11-05（用户反馈"题材是不是不全"）：题材池靠「涨停股标签聚合 + 同标签≥3 只」，
      同花顺子标签过细（半导体设备/存储芯片/BC电池/HJT电池…），大涨道的涨停被拆散后
      每个都不达标 ⇒ 整条赛道被漏。实测 11-05：光伏电池链（BC +6.72%、HJT +6.27%、
      TOPCON +5.60%）与芯片（943 只、涨停 25 只）均未进池，而板块明显最强。
      本函数用**指数维度**补这个盲区：不依赖涨停聚合，只看成分股普涨程度。
    """
    try:
        from scripts import hot_themes as HT
        # ★ 2026-11-05 性能：为 hot_themes 与 hot_picks 共用同一批行情（原先各取一次 5000 只）
        global _HOT_QUOTES
        if _HOT_QUOTES is None:
            from datahub.realtime import fetch_quotes as _fq
            _HOT_QUOTES = _fq(HT.main_codes())[0]      # 原始行情 dict，两个模块共用
        rows = HT.scan(top, quotes=_HOT_QUOTES)
    except Exception as _e:  # noqa: BLE001
        log(f"⚠ 强势概念扫描失败（{type(_e).__name__}: {str(_e)[:60]}）")
        return []
    # 用**完整题材池**（pick 产物的 result.themes），不是挂单池的 5 个题材
    pool: set[str] = set()
    pj = ctx.get("pick_json")
    if pj:
        try:
            with open(os.path.join(ROOT, str(pj)), encoding="utf-8") as f:
                pool = set(((json.load(f).get("result") or {}).get("themes") or {}).keys())
        except (OSError, ValueError):
            pool = set()
    if not pool:
        pool = {str(b.get("theme") or "") for b in (ctx.get("picks") or [])}
    for r in rows:
        nm = r["name"]
        # 只认「完整包含」：曾用 nm[:2] in t 做前缀匹配，把「智能音箱」误判为在「人工智能」池内
        r["in_pool"] = any((nm in t or t in nm) for t in pool if t)
    return rows


def _hot_picks(ctx: dict, top: int = 6, per: int = 3) -> list[dict]:
    """在「未进题材池的强势概念」里筛出符合低吸条件的票（补充观察池）。

    ★ 2026-11-05：`hot_themes` 只能告诉你"漏了哪些赛道"，用户真正要的是
      "这些强势方向里有没有能低吸的票"。本函数复用 quant/screen 的口径
      （成交额≥2亿、流通≥30亿、非ST主板、未涨停、涨幅 −2%~+7%、站上MA20）。
      **只做观察，不进选股主流程** —— 这些票没经过题材阶段与风险预算闸门。
    """
    try:
        from scripts import hot_picks as HP
        hot = _hot_concepts(ctx, top)
        if not hot:
            return []
        return HP.compute([h for h in hot if not h.get("in_pool")], per, quotes=_HOT_QUOTES)
    except Exception as _e:  # noqa: BLE001
        log(f"⚠ 补充观察池计算失败（{type(_e).__name__}: {str(_e)[:60]}）")
        return []


def _inject_hotpicks_html(ctx: dict, top: int = 6, per: int = 3) -> None:
    import re as _re3
    groups = _hot_picks(ctx, top, per)
    if not groups:
        return
    hp = _pick_html_path()
    if not os.path.exists(hp):
        return
    try:
        with open(hp, encoding="utf-8") as f:
            h = f.read()
    except OSError:
        return
    h = _re3.sub(r"<!-- HPICK:BEGIN -->.*?<!-- HPICK:END -->", "", h, flags=_re3.S)
    blocks = []
    for g in groups:
        rows = "".join(
            f'<tr><td><b>{r["name"]}</b><br><span class="mut">{r["code"]}</span></td>'
            f'<td class="num">{r["pct"]:+.2f}%</td><td class="num">{r["px"]:.2f}</td>'
            f'<td class="num">{r["ma20"]:.2f}</td>'
            f'<td class="mut">{("、".join(x for x in r["concepts"] if x != g["concept"])[:18]) or "—"}</td></tr>'
            for r in g["picks"])
        blocks.append(
            f'<h3 style="margin:16px 0 6px;font-size:14px">{g["concept"]}'
            f'<span class="mut" style="font-weight:400;font-size:12px">'
            f' · 概念均涨 {g["avg"]:+.2f}% · 涨停 {g["limit"]} 只</span></h3>'
            f'<table><thead><tr><th>标的</th><th>今日</th><th>现价</th><th>MA20</th>'
            f'<th>同时属</th></tr></thead><tbody>{rows}</tbody></table>')
    block = ('<!-- HPICK:BEGIN --><h2>★ 补充观察池 · 强势概念里的低吸候选</h2>'
             '<div class="note"><b>⚠ 仅观察，不是买入建议</b>：这些票所在概念'
             '<b>未进系统题材池</b>（涨停分散在子标签），因此<b>没经过题材阶段与风险预算闸门</b>。'
             '筛选口径与主流程一致：成交额≥2亿、流通≥30亿、非ST主板、未涨停、'
             '涨幅 −2%~+7%、站上 MA20。</div>' + "".join(blocks) + '<!-- HPICK:END -->')
    i = h.find("<h2>三、观望")
    if i < 0:
        return
    h = h[:i] + block + "\n" + h[i:]
    with open(hp, "w", encoding="utf-8") as f:
        f.write(h)


def _inject_degraded_html() -> None:
    """把降级横幅插到 HTML 首个 h2 之前，让"这次数据有问题"一眼可见。"""
    import re as _re4
    if not _DEGRADED:
        return
    hp = _pick_html_path()
    if not os.path.exists(hp):
        return
    try:
        with open(hp, encoding="utf-8") as f:
            h = f.read()
    except OSError:
        return
    h = _re4.sub(r"<!-- DEGRADED:BEGIN -->.*?<!-- DEGRADED:END -->", "", h, flags=_re4.S)
    items = "".join(f"<li>{x}</li>" for x in _DEGRADED)
    banner = (f'<!-- DEGRADED:BEGIN -->'
              f'<div style="background:#fef2f2;border:2px solid #dc2626;border-radius:8px;'
              f'padding:14px 18px;margin:0 0 18px">'
              f'<div style="font-weight:700;color:#b91c1c;font-size:15px;margin-bottom:6px">'
              f'⚠ 本次运行有 {len(_DEGRADED)} 处降级 —— 结论可能不完整</div>'
              f'<ul style="margin:0;padding-left:20px;color:#7f1d1d;font-size:13px">{items}</ul>'
              f'<div style="color:#7f1d1d;font-size:12px;margin-top:6px">'
              f'请核对数据后重跑，不要用本报告直接下单。</div></div>'
              f'<!-- DEGRADED:END -->')
    m = _re4.search(r"<h2", h)
    if m:
        h = h[:m.start()] + banner + "\n" + h[m.start():]
    else:
        h = h.replace("<body>", "<body>" + banner, 1)
    with open(hp, "w", encoding="utf-8") as f:
        f.write(h)


def _inject_hot_html(ctx: dict, top: int = 12) -> None:
    import re as _re2
    rows = _hot_concepts(ctx, top)
    if not rows:
        return
    hp = _pick_html_path()
    if not os.path.exists(hp):
        return
    try:
        with open(hp, encoding="utf-8") as f:
            h = f.read()
    except OSError:
        return
    h = _re2.sub(r"<!-- HOT:BEGIN -->.*?<!-- HOT:END -->", "", h, flags=_re2.S)
    body = "".join(
        f'<tr><td><b>{r["name"]}</b><br><span class="mut">{r["code"]}</span></td>'
        f'<td class="num">{r["avg"]:+.2f}%</td><td class="num">{r["n"]}</td>'
        f'<td class="num">{r["limit"]}</td><td class="num">{r["up5"]}</td>'
        f'<td class="num">{r["up"] / r["n"] * 100:.0f}%</td>'
        f'<td>{"✅ 已在池" if r["in_pool"] else "<b class=\"bad\">⚠ 未进池</b>"}</td></tr>'
        for r in rows)
    miss = [r for r in rows if not r["in_pool"]]
    block = (
        f'<!-- HOT:BEGIN --><h2>★ 今日强势概念（指数维度 · 补题材池盲区）</h2>'
        f'<div class="note">按<b>成分股等权实时涨幅</b>排序（成分 ≥{__import__("scripts.hot_themes", fromlist=["x"]).MIN_MEMBERS} 只）。'
        f'题材池靠"涨停股标签聚合 + 同标签≥3 只"，子标签过细时整条赛道会被漏 —— '
        f'本表用指数维度补这个盲区。<b>{len(miss)} / {len(rows)} 个强势概念未进池</b>。</div>'
        f'<table><thead><tr><th>概念</th><th>均涨</th><th>成分</th><th>涨停</th>'
        f'<th>涨&gt;5%</th><th>上涨占比</th><th>题材池</th></tr></thead>'
        f'<tbody>{body}</tbody></table><!-- HOT:END -->')
    i = h.find("<h2>三、观望")
    if i < 0:
        return
    h = h[:i] + block + "\n" + h[i:]
    with open(hp, "w", encoding="utf-8") as f:
        f.write(h)


def _ladder_md(ctx: dict) -> list[str]:
    """推送用的梯队精简版：每个可买题材一行（板数构成 + 首封时间 + 开板次数）。"""
    as_of, lp, lad, lag = _ladder_src(ctx)
    if lad is None:
        return []
    want = []
    for b in (ctx.get("picks") or []):
        for part in str(b.get("theme") or "").split("、"):
            p = part.strip()
            if p and p not in want:
                want.append(p)
    by = {x["theme"]: x for x in (lad.get("ladders") or [])}
    _is_live = str((lad or {}).get("source") or "") == "intraday"
    if _is_live:
        _tag = "⚡ 盘中实时合成（首封时间/开板次数须收盘后才有，暂显示 —）"
    elif lag:
        _tag = f"⚠ 梯队数据落后 {lag} 天（{os.path.basename(lp).replace('ladder_','').replace('.json','')}）"
    else:
        _tag = ""
    lines = ["**可买题材 · 涨停梯队**（首封越早越强，开板越多越弱）" + (f"　{_tag}" if _tag else ""), ""]
    n = 0
    for th in want:
        x = by.get(th) or next((v for k, v in by.items() if th in k or k in th), None)
        if not x:
            lines.append(f"- **{th}**：当日无涨停（梯队为空）")
            n += 1
            continue
        parts = []
        for r in sorted((x.get("rows") or []),
                        key=lambda z: (-int(z.get("boards") or 1), str(z.get("first_time") or ""))):
            parts.append(f"{int(r.get('boards') or 1)}板 {r.get('name')}"
                         f"（{str(r.get('first_time') or '—')[:5]}·开板{int(r.get('open_times') or 0)}）")
        lines.append(f"- **{x['theme']}**（涨停 {x.get('limit_count')} · 最高 {x.get('max_boards')} 板 · "
                     f"{x.get('state')} · 龙头 {x.get('dragon') or '—'}）："
                     + "；".join(parts or ["—"]))
        n += 1
    return lines if n else []


def _inject_ladder_html(ctx: dict) -> None:
    """把**可买题材的涨停梯队构成**注入 HTML 报告。
    幂等：用 LADDER:BEGIN/END 包裹，重复运行先删旧块。
    """
    import re as _re
    hp = _pick_html_path()
    if not os.path.exists(hp):
        return
    as_of, lp, lad, lag = _ladder_src(ctx)
    if lad is None:
        return
    # 可买题材（来自本次选股的推荐）
    want = []
    for b in (ctx.get("picks") or []):
        t = str(b.get("theme") or "")
        for part in _re.split(r"[、,，]", t):
            p = part.strip()
            if p and p not in want:
                want.append(p)
    tiers_by_theme = {x["theme"]: x for x in (lad.get("ladders") or [])}
    blocks = []
    for th in want:
        x = tiers_by_theme.get(th)
        if not x:
            # 允许子串匹配（题材名常见"物理AI、机器人"这类并列）
            cand = [v for k, v in tiers_by_theme.items() if th in k or k in th]
            x = cand[0] if cand else None
        if not x:
            continue
        rows = x.get("rows") or []
        body = "".join(
            f"<tr><td class=\"num\">{int(r.get('boards') or 1)}</td>"
            f"<td><b>{r.get('name')}</b><br><span class=\"mut\">{r.get('ts_code')}</span></td>"
            f"<td class=\"num\">{float(r.get('amount_yi') or 0):.1f}亿</td>"
            f"<td class=\"num\">{float(r.get('float_mv_yi') or 0):.0f}亿</td>"
            f"<td>{r.get('first_time') or '—'}</td>"
            f"<td class=\"num\">{int(r.get('open_times') or 0)}</td>"
            f"<td>{'中军' if r.get('is_zhongjun') else ''}</td>"
            f"<td class=\"mut\">{r.get('reason') or ''}</td></tr>"
            for r in sorted(rows, key=lambda z: (-int(z.get('boards') or 1),
                                                 str(z.get('first_time') or "")))
        )
        tier_txt = " / ".join(f"{k}板{len(v)}只" for k, v in
                              sorted((x.get("tiers") or {}).items(), key=lambda kv: -int(kv[0])))
        blocks.append(
            f"<h3 style=\"margin:18px 0 6px;font-size:15px\">{x['theme']}"
            f"<span class=\"mut\" style=\"font-weight:400;font-size:13px\">"
            f" · 涨停 {x.get('limit_count')} 只 · 最高 {x.get('max_boards')} 板 · "
            f"{x.get('state')} · 龙头 {x.get('dragon') or '—'}</span></h3>"
            f"<div class=\"note\">{x.get('desc') or ''}"
            f"　梯队：{tier_txt or '—'}</div>"
            f"<table><thead><tr><th>板</th><th>股票</th><th>成交额</th><th>流通市值</th>"
            f"<th>首封时间</th><th>开板</th><th>中军</th><th>涨停原因</th></tr></thead>"
            f"<tbody>{body}</tbody></table>")
    if not blocks:
        pass
    # ② 当日**最强梯队**（全部题材，按最高板→涨停家数→评分排序），最多 8 个，
    #    用于展示"有涨停梯队的题材长什么样"，即使它们当天不可买。
    shown = {b.split("<h3", 1)[1].split("\">", 1)[1].split("<", 1)[0] for b in blocks} if blocks else set()
    extra = []
    for x in sorted((lad.get("ladders") or []),
                    key=lambda z: (-int(z.get("max_boards") or 0),
                                   -int(z.get("limit_count") or 0),
                                   -float(z.get("score") or 0)))[:8]:
        if x.get("theme") in shown:
            continue
        rows = x.get("rows") or []
        body = "".join(
            f"<tr><td class=\"num\">{int(r.get('boards') or 1)}</td>"
            f"<td><b>{r.get('name')}</b><br><span class=\"mut\">{r.get('ts_code')}</span></td>"
            f"<td class=\"num\">{float(r.get('amount_yi') or 0):.1f}亿</td>"
            f"<td>{r.get('first_time') or '—'}</td>"
            f"<td class=\"num\">{int(r.get('open_times') or 0)}</td>"
            f"<td class=\"mut\">{r.get('reason') or ''}</td></tr>"
            for r in sorted(rows, key=lambda z: (-int(z.get('boards') or 1),
                                                 str(z.get('first_time') or "")))
        )
        tier_txt = " / ".join(f"{k}板{len(v)}只" for k, v in
                              sorted((x.get("tiers") or {}).items(), key=lambda kv: -int(kv[0])))
        extra.append(
            f"<h3 style=\"margin:16px 0 6px;font-size:14px\">{x['theme']}"
            f"<span class=\"mut\" style=\"font-weight:400;font-size:12px\">"
            f" · 涨停 {x.get('limit_count')} 只 · 最高 {x.get('max_boards')} 板 · "
            f"{x.get('state')} · 龙头 {x.get('dragon') or '—'}</span></h3>"
            f"<div class=\"note\">{x.get('desc') or ''}　梯队：{tier_txt or '—'}</div>"
            f"<table><thead><tr><th>板</th><th>股票</th><th>成交额</th>"
            f"<th>首封时间</th><th>开板</th><th>涨停原因</th></tr></thead>"
            f"<tbody>{body}</tbody></table>")
    if not blocks and not extra:
        return
    block = f"{_LADDER_BEGIN}"
    # ★ 2026-11-13：`_lt` 原先只在 `if blocks` 分支里赋值，但当 blocks 为空、
    #   extra 非空时，下面 extra 分支会引用未绑定变量 → UnboundLocalError。
    #   先初始化为空串，保证任何分支组合都有定义。
    _lt = ""
    if blocks:
        _is_live2 = str((lad or {}).get("source") or "") == "intraday"
        if _is_live2:
            _lt = '　<span class="mut">⚡ 盘中实时合成（首封时间/开板次数须收盘后才有）</span>'
        elif lag:
            _lt = (f"　<span class=\"bad\">⚠ 梯队数据落后 {lag} 天"
                   f"（{os.path.basename(lp).replace('ladder_', '').replace('.json', '')}）</span>")
        else:
            _lt = ""
        block += (f"<h2>★ 可买题材 · 涨停梯队构成（{as_of}）{_lt}</h2>"
                  f"<div class=\"note\">按板数降序；「首封时间」越早越强，「开板次数」越多越弱。</div>"
                  + "".join(blocks))
    if extra:
        block += (f"<h2>★ 当日最强梯队 · 全部题材 Top 8（{as_of}）{_lt}</h2>"
                  f"<div class=\"note\">按「最高板 → 涨停家数 → 梯队评分」排序；"
                  f"含**当天不可买**的题材，仅用于看梯队结构与市场高度。</div>"
                  + "".join(extra))
    block += f"{_LADDER_END}"
    try:
        with open(hp, encoding="utf-8") as f:
            h = f.read()
    except OSError:
        return
    h = _re.sub(_LADDER_BEGIN + r".*?" + _LADDER_END, "", h, flags=_re.S)
    anchor = "<h2>三、观望"
    i = h.find(anchor)
    if i < 0:
        return
    h = h[:i] + block + "\n" + h[i:]
    with open(hp, "w", encoding="utf-8") as f:
        f.write(h)



def _inject_orders_html(ctx: dict) -> None:
    """把「今日首选 0–3 只」注入 HTML 报告（reports/pick-latest.html）。

    ★ 2026-11-04（用户反馈「首选的 3 只展示时表格渲染出问题」）：HTML 报告此前**根本没有**
      首选区块（只有推送 MD 有）⇒ 同一交付件两形态不同源。此处复用同一次
      `pick_table.render()` 算出的 `_TOPS`，保证报告与推送的首选完全一致。
    幂等：用 `<!-- TOPS:BEGIN/END -->` 包裹，重复运行先删旧块再插入。
    """
    import re as _re
    hp = _pick_html_path()
    if not os.path.exists(hp):
        return
    try:
        with open(hp, encoding="utf-8") as f:
            h = f.read()
    except OSError:
        return
    h = _re.sub(_TOPS_BEGIN + r".*?" + _TOPS_END, "", h, flags=_re.S)
    pj = ctx.get("pick_json")
    ords = []
    if pj:
        try:
            with open(os.path.join(ROOT, str(pj)), encoding="utf-8") as f:
                _d = json.load(f)
            ords = (((_d.get("action") or {}).get("orders") or {}).get("rows") or [])
        except (OSError, ValueError):
            ords = []
    if ords:
        rows = "".join(
            f'<tr><td><b>{i}. {o.get("name")}</b><br><span class="mut">{o.get("ts_code")}</span></td>'
            f'<td>{o.get("theme") or "—"}</td>'
            f'<td>次日开盘价</td>'
            f'<td>{o.get("stop_loss") or o.get("stop_price") or "不设"}</td><td>不设</td>'
            f'<td class="num">{float(o.get("risk_pct") or 0):.0f}%</td></tr>'
            for i, o in enumerate(ords, 1))
        block = (
            f'{_TOPS_BEGIN}<h2>★ 今日推荐（{len(ords)} 只 · 每题材 1 只 · 开盘价买入）</h2>'
            f'<div class="note"><b>这是回测口径</b>：每题材只买 1 只 —— 全窗口 +81.89%、'
            f'样本外 +15.91%、回撤 25.08%。同一题材买 3 只（见「可下单」清单）实测全窗口 +44.19%、'
            f'样本外 +5.23% ⇒ <b>不要全买</b>。次日开盘买、持 3 日、跌破止损价走、不设止盈。</div>'
            f'<table><thead><tr><th>推荐</th><th>题材</th><th>买入</th><th>止损价</th>'
            f'<th>止盈</th><th>止损距离</th></tr></thead><tbody>{rows}</tbody></table>{_TOPS_END}')
    else:
        # ★ 2026-11-06：0 只要显示具体原因（如"震荡市不买"），避免误读成"今天没机会"
        _sk2 = ""
        if pj:
            try:
                with open(os.path.join(ROOT, str(pj)), encoding="utf-8") as _f:
                    _d2 = json.load(_f)
                _sk2 = str((((_d2.get("action") or {}).get("orders") or {})
                            .get("skip_reason")) or "")
            except (OSError, ValueError):
                _sk2 = ""
        _why2 = _sk2 or "题材阶段或风险预算不满足（非环境过滤）"
        block = (f'{_TOPS_BEGIN}<h2>★ 今日推荐</h2>'
                 f'<div class="note bad"><b>今日不买（0 只）。</b><br>{_why2}</div>{_TOPS_END}')
    # ★★ 2026-11-06 修回归：原先按固定标题 `<h2>一、可下单推荐` 定位，
    #   而当天该标题已改为「一、可下单候选」⇒ find 返回 -1 ⇒ **静默 return**，
    #   报告里「今日推荐」整块消失（只剩警告里那句"看顶部今日推荐"在自说自话）。
    #   现改为按前缀正则定位，并保留两级兜底：第一个 <h2>；再不行就贴到 body 后。
    _m = _re.search(r"<h2>\s*一、可下单", h) or _re.search(r"<h2>", h)
    i = _m.start() if _m else h.find("<body>")
    if i < 0:
        i = 0
    h = h[:i] + block + "\n" + h[i:]
    with open(hp, "w", encoding="utf-8") as f:
        f.write(h)


def print_conclusion(ctx, analysis):
    """把结论打到 stdout（定时任务原样粘贴这一部分）。"""
    as_of = ctx["as_of"]
    # ★ 2026-10-27 修复（致命假信息防线）：本次选股 0 只时，**必须**忽略 analysis 里的任何标的。
    #   事故：`panorama_analyze.py` 在 picks 为空时会回退到内置 7 只旧快照（2026-10-21 名单 +
    #   硬编码买区），导致「可下单 0 只」的结论段却打出「首选 瑞芯微 200.00」——数字全为
    #   2026-10-22 09:57 的盘中快照，与本次运行无关。此处再兜一层，防上游缓存/回退复发。
    if not (ctx.get("picks") or []):
        if analysis:
            log(f"⚠ 结论层丢弃 {len(analysis)} 只陈旧分析标的（本次选股 0 只，analysis 不应有内容）")
        analysis = []
    rows, passed = [], []
    # ★ 2026-11-03：把「财务数据缺失」与「取值不达标」分开统计。
    #   行为不变（缺失仍 fail-closed 不通过），但报告要能回答
    #   "少买是因为公司不好，还是因为取不到数"——这两件事的处理方式完全不同。
    miss_cnt = {"B": 0, "C": 0, "D": 0}
    miss_only = 0
    for a in analysis:
        v, f, q, pk = a["valuation"], a["finance"], a["quote"], a["pick"]
        L, S = f["latest"], f["stmt"]
        ni = L.get("n_income_yi")
        if ni is None:
            ni = S.get("n_income_yi")
        m = {
            "B": L.get("roe_yearly") is None or ni is None,
            "C": S.get("ocf_yi") is None,
            "D": v.get("pe_pct_3y") is None,
        }
        for _k in "BCD":
            if m[_k]:
                miss_cnt[_k] += 1
        conds = {
            "A": in_zone(zone_of(a), q.get("close")),
            "B": (not m["B"]) and (L.get("roe_yearly") or 0) > 0 and (ni or 0) > 0,
            "C": (not m["C"]) and (S.get("ocf_yi") or 0) > 0,
            "D": (not m["D"]) and (v.get("pe_pct_3y") or 100) < 50,
        }
        n_ok = sum(conds.values())
        if n_ok < 4 and any(m.values()):
            miss_only += 1
        mark = "".join(("✅" if conds[k] else "❌") for k in "ABCD")
        rows.append((a, conds, n_ok, mark))
        if n_ok == 4:
            passed.append(a)
    passed.sort(key=lambda a: (a["quote"]["close"] - zone_of(a)["lo"]) / zone_of(a)["lo"]
                if zone_of(a).get("lo") else 9e9)

    out = []
    out.append(f"**{as_of} 选股 + 个股研究结论**")
    out.append("")
    out.append(f"选股（engine.pick，{ctx['pick_json']}）：可下单 {ctx['n_recommend']} 只、"
               f"挂单池 {ctx['n_orders']} 只。")
    src = ctx.get("theme_source") or {}
    if isinstance(src, dict) and src.get("ladder_date"):
        # ★ 2026-10-27 修：舆情必须显示**实际用到的全部日期**。
        #   盘前会合并「今日新抓」的舆情（news_dates_merged = ['T-1','T']），
        #   旧写法只打 `news_date`（主日期）⇒ 看起来像"没用今天的数据"，属于展示失实。
        _nd = src.get("news_dates_merged") or ([src["news_date"]] if src.get("news_date") else [])
        _nd_txt = "+".join(str(x) for x in _nd) if _nd else "—"
        out.append(f"题材来源：梯队 {src.get('ladder_date')} ∪ 舆情 {_nd_txt}。")
    # ★★ 2026-11-06：外盘信号的输出**只在 pick_table 一处**。
    #   原先这里也 append 一次，而 pick_table.render 的结果紧接着又被 append
    #   ⇒ 推送里同一条外盘出现两次（实测 11-06 09:17 的日志）。
    #   展示唯一来源 = 下方 _render_pick_table（它已读 pick["overnight"]）。
    #   仅当渲染失败时，才在这里补一行兜底。
    out.append("")
    # ★★ 2026-10-26 定稿（用户口径）：唯一展示形式 = `scripts/pick_table.py` 的「个股推荐总表」。
    #   把 **舆情推导 + 梯队信息 + 四条硬条件** 压进同一张表，且列名直接写判据含义
    #   （不再用 A/B/C/D 代号）。逐只 tick 与「四条件通过数」由该脚本现算，不在这里重复实现一份。
    #   ⚠ 渲染失败不得打断结论 → 只降级成一行说明，诊断走 stderr。
    try:
        from scripts.pick_table import render as _render_pick_table
        _pk_path = os.path.join(ROOT, str(ctx["pick_json"]))
        _an_path = os.path.join(PAN, "analysis.json")
        out.append(_render_pick_table(_pk_path, _an_path, None))
        # ★★ 2026-10-30（用户要求）：**每日首选与全部候选落档**
        #   `analysis.json` 每天被覆盖 ⇒ 四条件无法回溯。落 `data/live/daily_<信号日>.json`
        #   把当时的四条件/形态/价格一并固化，此后可完整复盘。
        #   失败不得打断结论（只记日志）。
        try:
            from scripts.pick_table import dump_daily as _dump_daily
            _fp = _dump_daily(_pk_path, _an_path, None)
            if _fp:
                log(f"✓ 每日档案已落：{os.path.basename(_fp)}")
        except Exception as _e2:  # noqa: BLE001
            log(f"⚠ 每日档案落盘失败（{type(_e2).__name__}: {str(_e2)[:80]}）")
        # ★ 2026-11-04：把同一份 `_TOPS` 注入 HTML，保证报告与推送首选一致。
        try:
            _inject_orders_html(ctx)
        except Exception as _e3:  # noqa: BLE001
            log(f"⚠ 推荐区块注入 HTML 失败（{type(_e3).__name__}: {str(_e3)[:60]}）")
        # ★ 2026-11-05（用户要求）：可买题材的涨停梯队构成（几板/每板有谁/封板时间/中军）
        try:
            _inject_ladder_html(ctx)
        except Exception as _e4:  # noqa: BLE001
            log(f"⚠ 梯队区块注入 HTML 失败（{type(_e4).__name__}: {str(_e4)[:60]}）")
        # ★ 2026-11-05：强势概念（指数维度）—— 补「题材池漏掉普涨型赛道」的盲区
        try:
            _inject_hot_html(ctx)
        except Exception as _e5:  # noqa: BLE001
            log(f"⚠ 强势概念区块注入失败（{type(_e5).__name__}: {str(_e5)[:60]}）")
        # ★ 2026-11-05：补充观察池（强势概念里的低吸候选，只观察不进选股）
        try:
            _inject_hotpicks_html(ctx)
        except Exception as _e6:  # noqa: BLE001
            log(f"⚠ 补充观察池注入失败（{type(_e6).__name__}: {str(_e6)[:60]}）")
        # ★ 2026-11-05 P0-2：降级横幅（放最后，才能汇总全部降级点）
        try:
            _inject_degraded_html()
        except Exception as _e7:  # noqa: BLE001
            log(f"⚠ 降级横幅注入失败（{type(_e7).__name__}）")
        # ★ 2026-10-26 用户要求：**挂单池也用同一张完整表**（题材同时属/来源/舆情/梯队/
        #   阶段/现价/买区/四条硬条件），额外加「挂单价（=买区上沿）」，并按挂单池自身
        #   顺序（2026-11-06 起 = 距 MA20 升序；旧为止损距离升序）排列。
        _n_ord = int(ctx.get("n_orders") or 0)
        if _n_ord:
            out.append("")
            out.append(f"**挂单池（可执行清单 · {_n_ord} 只 · 按距 MA20 升序）**")
            out.append("")
            out.append(_render_pick_table(_pk_path, _an_path, None, mode="orders"))
    except Exception as e:  # noqa: BLE001
        log(f"⚠ 推荐总表渲染失败（{type(e).__name__}: {str(e)[:80]}）")
        out.append(f"> ⚠ 推荐总表渲染失败（{type(e).__name__}），请查 stderr 日志")
        # 兜底：渲染失败时至少把外盘提示补上（正常路径由 pick_table 输出，不重复）
        try:
            from quant.news.overnight_global import overnight_signal as _osig
            _ov2 = _osig()
            if _ov2.get("alert") and _ov2.get("note"):
                out.append(f"> 🌐 {_ov2['note']}")
        except Exception as _e2:  # noqa: BLE001
            log(f"[overnight] 兜底取外盘失败（{type(_e2).__name__}），推送将不含外盘提示")
    out.append("")
    if _DEGRADED:
        out.insert(0, f"> 🔴 **本次运行有 {len(_DEGRADED)} 处降级**：" + "；".join(_DEGRADED)
                   + "。结论可能不完整，请核对后重跑。")
        out.insert(1, "")
    # ★ 2026-11-05（用户要求）：推送里也展示「可买题材的涨停梯队构成」。
    #   原推送只有"涨停家数/最高板"两个数字，看不出梯队长什么样（几板、谁先封、开板几次）。
    try:
        _md = _ladder_md(ctx)
        if _md:
            out.extend(_md)
            out.append("")
        # ★ 2026-11-05：强势概念（指数维度）—— 让用户看到"题材池漏了什么"
        _hot = _hot_concepts(ctx, 8)
        if _hot:
            _miss = [h for h in _hot if not h["in_pool"]]
            out.append(f"**今日强势概念（指数维度）**：Top8 中 **{len(_miss)}/{len(_hot)} 未进题材池**")
            out.append("")
            out.extend(
                f"- {h['name']} {h['avg']:+.2f}%（{h['n']}只 · 涨停{h['limit']} · 涨>5% {h['up5']}）"
                + ("" if h["in_pool"] else "　⚠ 未进池")
                for h in _hot)
            out.append("")
            # ★ 补充观察池（只观察，不进选股）
            _hp = _hot_picks(ctx, 4, 2)
            if _hp:
                out.append("**补充观察池（强势概念里的低吸候选 · 仅观察）**")
                out.append("")
                for _g in _hp:
                    for _r in _g["picks"]:
                        out.append(f"- {_r['name']}（{_r['code']}）｜{_g['concept']} "
                                   f"｜今日 {_r['pct']:+.2f}%｜现价 {_r['px']:.2f}｜MA20 {_r['ma20']:.2f}")
                out.append("")
    except Exception as _e:  # noqa: BLE001
        log(f"⚠ 梯队摘要生成失败（{type(_e).__name__}: {str(_e)[:60]}）")
    # ★ 2026-11-03：缺数据 vs 不达标要分开说。回测归因显示「财务数据缺失」那批
    #   胜率仅 45.5%、单笔 +1.0%（全样本最差）——说明这是取数缺口，不是选股结论。
    if miss_only:
        out.append(f"⚠ **{miss_only} 只**未能确认四条件是因为**财务数据缺失**（非质量判断）："
                   f"ROE/净利 {miss_cnt['B']} 只、经营现金流 {miss_cnt['C']} 只、"
                   f"PE 三分位 {miss_cnt['D']} 只。这类应优先补数，不宜当作「基本面不合格」。")
        out.append("")
    out.append("> **买区口径（唯一）**：取最近一个**已完成交易日**的官方 K 线算、盘中冻结 —— "
               "与回测「T 日收盘算价 → T+1 挂限价单」同源。盘中不再使用随实时价漂移的动态买区。")
    out.append("")
    # ★ 2026-10-27：盘中口径提示**不得依赖 analysis 是否有内容**（本次 0 只推荐时仍须交代口径），
    #   否则「可下单 0 只」的报告会连时点口径一起丢失；有分析标的时优先用其真实 bar_time。
    _synth = next((a for a in analysis if a["quote"].get("is_synth")), None)
    if _synth or ctx.get("moment") in ("auction", "intraday", "closing"):
        if _synth:
            out.append(f"> ⚠ **本次为盘中口径**：现价来自实时快照（{_synth['quote'].get('bar_time') or '—'}）合成的未完成 bar，"
                       f"PE/PB/市值按「{_synth['valuation'].get('est_base_date')} 官方值 × 价格比例」推算，"
                       f"主力资金/筹码不含盘中。**收盘后重跑同一命令会自动切回官方口径**。")
        else:
            out.append(f"> ⚠ **本次为盘中口径（{ctx.get('moment')}）**：当日官方日线尚未发布，"
                       f"题材阶段与涨停家数由实时快照合成推算；买区仍取最近一个**已完成交易日**的官方 K 线。"
                       f"**收盘后重跑同一命令会自动切回官方口径**。")
        out.append("")

    # ★ 方案 C（2026-10-23）：LLM 兜底发现的题材（只提示、未回测、不参与选股）
    _llm = ctx.get("llm_discovered") or []
    if _llm:
        out.append("**★ LLM 兜底发现（未回测，仅提示，不参与选股）**")
        for _x in _llm[:6]:
            _sugs = "、".join(
                f"{s.get('theme')}({int(round((s.get('conf') or 0) * 100))}%)"
                for s in (_x.get("suggested") or []))
            out.append(f"- `{_x.get('title') or '—'}` → {_sugs}")
        out.append("")

    # ★ 交叉验证（2026-10-23）：关键词已分类消息的 LLM 复核，只提示「分歧」的
    _cc = ctx.get("llm_crosscheck") or []
    _diff = [x for x in _cc if not x.get("agree")]
    if _diff:
        out.append("**⚠ 关键词与 LLM 判断分歧（仅提示，不改变关键词分类）**")
        for _x in _diff[:6]:
            _kw = "、".join(_x.get("keyword_themes") or [])
            _ll = "、".join(s.get("theme") for s in (_x.get("llm_suggested") or []))
            out.append(f"- `{_x.get('title') or '—'}` 关键词归「{_kw}」，LLM 认为「{_ll}」")
        out.append("")

    # ★ 盘中近似题材梯队（2026-10-23）：实时涨停名单拼的梯队（龙头/梯队/中军），只参考
    _ladder = ctx.get("live_theme_ladder") or {}
    if _ladder.get("ok") and _ladder.get("themes"):
        out.append("**盘中近似题材梯队（实时涨停名单拼合，含龙头/中军，仅参考、不参与选股）**")
        for _t in _ladder["themes"][:8]:
            _zj = _t.get("zhongjun") or {}
            _zj_txt = ""
            if _zj.get("state") and _zj.get("state") != "无中军":
                _top = _zj.get("top") or {}
                _zj_txt = f"｜{_zj['state']} {_top.get('name') or ''}"
            out.append(f"- {_t['theme']}：涨停{_t['limit_count']}家/最高{_t['max_boards']}板"
                       f"/龙头{_t.get('dragon') or '—'}{_zj_txt}")
        out.append("")

    if not passed:
        # ★ 2026-11-03（盘中实测）：必须区分两种"0 只" ——
        #   ① 可下单 0 只 ⇒ 根本没有票进入分析层，四条件**未复核**；
        #   ② 有票被分析，但没人四条全过。
        #   旧文案一律写"没有标的同时满足四项硬条件"，把 ① 说成 ② 的结论，
        #   属于"用空输入编出结论"（同一类事故见 2026-10-27 的回退硬编码名单）。
        if not analysis:
            out.append("**结论：本次无可下单标的（可下单 0 只），因此没有标的进入四条件复核 ⇒ "
                       "不建议下单。**")
            out.append("")
            out.append("> 说明：这不等于「标的都不合格」，而是**没有票进入筛选**——"
                       "上游 `engine.pick` 在阶段/路径闸门就把候选挡掉了（见上方观望清单）。")
        else:
            # ★ 2026-11-03（口径统一，方案 B）：四条件是**参考列**，不是入选闸门。
            #   旧文案「本轮没有标的同时满足四项硬条件 ⇒ 不建议下单」与名单（量价+风险预算选出）
            #   自相矛盾 —— 盘前 11-02 就是"7 只可下单、四条全过仅 1 只"。
            #   回测也证明四条件当闸门是负增量（+98.48% → +38.53%），故明确为参考。
            _n_rec = int(ctx.get("n_recommend") or 0)
            out.append(f"**结论：可下单 {_n_rec} 只（依据：量价筛选 + 风险预算），"
                       f"其中四条件四条全过 0 只。**")
            out.append("")
            out.append("> **四条件与量价形态是参考列，不参与入选** —— 名单由量价筛选与风险预算决定"
                       "（这是回测验证有效的部分）。四条件用来判断“这只票值不值得跟”，"
                       "不是“能不能进名单”。")
    else:
        # ★ 2026-11-03（方案 B）：先声明口径，再给首选——避免读者以为"名单=四条全过"。
        _n_rec2 = int(ctx.get("n_recommend") or 0)
        out.append(f"> 可下单 **{_n_rec2} 只**（依据：量价 + 风险预算）；"
                   f"四条件四条全过 **{len(passed)} 只**。四条件为**参考列，不参与入选**。")
        out.append("")
        a = passed[0]
        b, q, v, f, pk = (a["basic"], a["quote"], a["valuation"],
                          a["finance"], a["pick"])
        L, S = f["latest"], f["stmt"]
        _z = zone_of(a)
        lo, hi, close = _z["lo"], _z["hi"], q["close"]
        _take = _z.get("take") or pk.get("take")
        _stop = _z.get("stop") or pk.get("stop")
        ma20 = q.get("ma20")
        up = min(close, hi)
        split = ma20 if (ma20 and lo < ma20 < up) else max(lo, round(up * 0.99, 2))
        out.append(f"**结论：首选 {b['name']}（{a['ts_code']}）**")
        out.append(f"- **建议买入价 {split:.2f} ~ {up:.2f}**（第一档，现价附近可执行）；"
                   f"回踩 **{lo:.2f} ~ {split:.2f}** 为第二档加仓区。")
        out.append(f"- 买区（官方 T-1，唯一口径）{lo:.2f}~{hi:.2f}，现价 {close:.2f}"
                   f"{'（已在区内）' if lo <= close <= hi else f'（距上沿 {(close/hi-1)*100:+.2f}%）'}；"
                   f"止盈 {_take:.2f}。")
        out.append(f"- 基本面：{L.get('end_date')} 营收同比 {L.get('or_yoy')}%、"
                   f"净利同比 {L.get('netprofit_yoy')}%、ROE 年化 {L.get('roe_yearly')}%、"
                   f"经营现金流 {S.get('ocf_yi')} 亿、负债率 {L.get('debt_to_assets')}%。")
        out.append(f"- 估值：PE {v.get('pe_ttm')}（三年分位 {v.get('pe_pct_3y')}%）、PB {v.get('pb')}"
                   f"（分位 {v.get('pb_pct_3y')}%）、市值 {v.get('total_mv_yi')} 亿。")
        out.append(f"- 资金：20 日主力 {a['funds'].get('mf20_yi')} 亿、"
                   f"北向持股 {a['funds'].get('hk_latest')}%。")
        out.append(f"- 失效位：60 日低点 {q.get('lo60')}（跌破则结构破坏）；"
                   f"系统止损 {_stop:.2f} 是灾难刹车口径，不是技术止损。")
        if len(passed) > 1:
            names = "、".join(f"{x['basic']['name']}({x['ts_code']})" for x in passed[1:4])
            out.append(f"- 同时满足四条件的还有：{names}。")

    # ★★ 2026-10-26 折中方案（用户确认）：**四条全过、但未进挂单池**的票单独标注。
    #   背景：挂单池按「每题材 1 只 + 组内量能优先」选票，ABCD 硬条件**不参与选池**
    #   ⇒ 必然出现「4/4 的票在可下单清单里、却不在挂单池」（10-25 广联达、10-26 柯力传感/华明装备）。
    #   回测已证「把硬条件作为选池优先级」会让收益 **−34.53pp**（tp6/stop12/120 + small 取票），
    #   故**不动选池逻辑**，只把这类票显式列出来，由人自行取舍。
    #   ⚠ 读取挂单池必须是 **fail-safe**：读失败时**不输出该区块**，
    #     绝不能把「读不到池」当成「池里没有」——那样会把所有 4/4 的票误报成「未进池」
    #     （本行首版就踩了：`ROOT` 是 str，`ROOT / ...` 抛 TypeError 被 except 吞掉，
    #      结果大连电瓷明明在池里第 1 位却被列成「未进池」）。
    _pool, _drop, _pool_ok = set(), {}, False
    try:
        with open(os.path.join(ROOT, str(ctx["pick_json"])), encoding="utf-8") as _fh:
            _pj = json.load(_fh)
        _ord = (_pj.get("action") or {}).get("orders") or {}
        if _ord.get("rows") is not None:
            _pool = {str(r.get("ts_code")) for r in (_ord.get("rows") or [])}
            _drop = {str(d.get("ts_code")): str(d.get("drop_reason") or "")
                     for d in (_ord.get("dropped") or [])}
            _pool_ok = True
    except Exception as e:  # noqa: BLE001
        print(f"[conclusion] ⚠ 无法读取挂单池（{type(e).__name__}: {str(e)[:60]}）"
              f" ⇒ 跳过「四条全过未进池」区块（不误报）", file=sys.stderr)
    _out_pool = ([a for a in passed if str(a["ts_code"]) not in _pool]
                 if _pool_ok else [])
    if _out_pool:
        out.append("")
        out.append("**⚠ 四条全过、但未进挂单池（仅供人工判断，不参与选池）**")
        out.append("")
        out.append("| 标的 | 题材 · 阶段 | 现价 / 买区 | 未入选原因 |")
        out.append("|:--|:--|:--|:--|")
        for a in _out_pool:
            _z2 = zone_of(a)
            _pk2 = a.get("pick") or {}
            out.append(
                f"| {a['basic']['name']}({a['ts_code']}) "
                f"| {_pk2.get('theme') or '—'} · {_pk2.get('theme_stage') or '—'} "
                f"| {a['quote']['close']} / {_z2['lo']}~{_z2['hi']} "
                f"| {_drop.get(str(a['ts_code']), '—')} |")
        out.append("")
        out.append("> 挂单池按「每题材 1 只 + 组内量能优先」选票，**ABCD 硬条件不参与选池**。"
                   "回测显示把硬条件提升为选池优先级会让收益 **−34.53pp**"
                   "（tp6/stop12/120 + small 取票），因此保留现口径，"
                   "仅在此列出供你自行取舍 —— 它们的基本面与价位都已达标。")
    print("\n".join(out))


def should_skip_ladder(moment: str, explicit_date, as_of: str = "",
                       today: str | None = None) -> bool:
    """是否跳过「当日涨停梯队」生成（纯函数，便于离线断言）。

    auction / intraday / closing 这三个时段，官方 `limit_list_d` 的**当日**名单
    必然为 0 行（实测 17~18 点才发布）⇒ `limit_up.engine` 判「空池不落盘」并返回 3。
    这不是故障，是「官方数据本来就还没发」—— 若照跑，心跳每天盘中都会报 ALERT，
    把红当常态，真正该看的告警反而被淹掉（纪律 35 那类失效）。
    此时当天题材由 `engine.pick` 的实时叠加层推算。

    ★★ 但光看钟点不够（2026-10-25 周日 16:21 实测踩坑）：`market_moment` 是**纯钟点**
      判据，周日 16:21 同样落在 `closing`，于是周末/节假日跑会被误判成
      「今日数据未发布」而**跳过重算**。判据必须再加一条：
      **引擎本次要算的 `as_of` 就是今天** —— 否则（非交易日、盘前）目标日本来就是
      早已收盘的过去某天，官方数据早就发布，理应照跑重算（用户 2026-10-24 口径：
      要重算，用最新舆情和行情）。

    ★ `explicit_date` 非 None = 用户显式指定日期（补历史日），**必须照跑**。
    """
    if explicit_date is not None:
        return False
    if moment not in ("auction", "intraday", "closing"):
        return False
    today = today or datetime.now().strftime("%Y%m%d")
    return str(as_of) == str(today)


def main():
    """**自动化唯一入口**（2026-11-05 起 08:05 触发；08:25 另有补跑守护）：
    一次跑完六步并输出最终买入结论。

    ⓪ 涨停梯队 + 成分快照 → ① `engine.pick` 选股 → ①½ 计划书 `build_playbook`
    → ② Tushare 27 接口取数 → ③ 指标分析 → ④ 渲染 `reports/panorama-<date>.html`
    → ⑤ 四硬条件结论（打到 stdout）。
    ★ 基准日以 pick 的 `as_of` 为准（盘前 ≠ today），不要另算。
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="基准日 YYYYMMDD（默认交给 engine.pick 自动判定）")
    ap.add_argument("--skip-pick", action="store_true", help="复用最近一次选股产物，不重跑")
    ap.add_argument("--max", type=int, default=0, help="最多研究前 N 只（0=全部）")
    ap.add_argument("--zone-realtime", action="store_true",
                    help="买区/止损改按**实时数据**重算（默认 official=T-1 冻结）。"
                         "⚠️ 开启后买区会随现价漂移、止损也会移动")
    args = ap.parse_args()
    _hb_begin()

    # ---------- ⓪ 上游数据：涨停梯队 + 成分快照 ----------
    # ★ 2026-10-23 修复「一体化改造遗漏」：10-22 起 daily_panorama 只跑 engine.pick，
    #   而 engine.pick 只**读** ladder 不生成 ⇒ 梯队/成分快照自 10-22 起停更
    #   （实测 ladder 停在 20261020、落后 3 天）。这里补回每日生成。
    #   软依赖：失败只告警、不中断选股（engine.pick 会回退最近一期梯队）。
    if not args.skip_pick:
        # ★ 时段感知（2026-10-24）：auction / intraday / closing 这三个时段，官方
        #   `limit_list_d` 的**当日**名单必然为 0 行（实测 17~18 点才发布）
        #   ⇒ `limit_up.engine` 判「空池不落盘」并返回 3。
        #   这不是故障，是「官方数据本来就还没发」—— 若照跑，心跳每天盘中都会报
        #   ALERT，把红当常态，真正该看的告警反而被淹掉（纪律 35 那类失效）。
        #   因此这里刻意 skip：当天题材由 `engine.pick` 的实时叠加层推算。
        #   ⚠ 仅在**自动判定日期**时生效：显式 `--date` = 补历史日，必须照跑。
        _moment, _probe_as_of = "", ""
        if args.date is None:
            try:
                from datahub.rate_limit import get_pro as _gp
                from engine.pick import resolve_context as _rc
                _ctx0 = _rc(pro=_gp())          # 与 pick 内部同源判定，避免各算一套
                _moment = _ctx0.get("moment") or ""
                _probe_as_of = _ctx0.get("as_of") or ""
            except Exception as e:  # noqa: BLE001
                log(f"⚠ 时段探测失败（{type(e).__name__}）⇒ 按「不跳过」处理，照跑梯队")
                _moment = ""
        _intraday_skip = should_skip_ladder(_moment, args.date, _probe_as_of)

        if _intraday_skip:
            log(f"⓪ 涨停梯队：{_moment} 时段，官方当日涨停名单尚未发布 ⇒ 跳过生成"
                f"（题材由 engine.pick 的实时叠加层推算；官方数据发布后重跑可获完整梯队）")
            _hb("ladder", "skip", f"moment={_moment}：官方当日数据未发布")
        else:
            _ld_cmd = [PY, "-m", "quant.limit_up.engine"]
            if args.date:
                _ld_cmd += ["--date", args.date]
            _ok, _o, _e = run_step("涨停梯队", _ld_cmd)
            _hb("ladder", "ok" if _ok else "fail", (_e.strip() or "")[-80:])
            if not _ok:
                log("⚠ 涨停梯队生成失败（选股将回退最近一期梯队）")
                _degrade("涨停梯队生成失败：回退最近一期，梯队可能滞后")

        _ok2, _o2, _e2 = run_step("成分快照", [PY, os.path.join(ROOT, "scripts", "snapshot_members.py")])
        _hb("snapshot", "ok" if _ok2 else "fail", "")
        if not _ok2:
            log("⚠ 成分快照失败（不影响选股，仅 PIT 攒历史少一天）")

    # ---------- ① 选股 ----------
    if args.skip_pick:
        pj = latest_pick_json(args.date)
        if not pj:
            log("✗ 找不到选股产物，无法 --skip-pick")
            _hb("pick", "fail", "--skip-pick 找不到选股产物")
            return 2
        log(f"[pick] 复用 {pj}")
        _hb("pick", "ok", f"复用 {os.path.basename(pj)}")
    else:
        # ★ 2026-11-07：每日先刷新 Ridge 超额模型，再选股。
        #   训练标签只来自已经有完整 T+1→T+3 的历史样本；--date 同时封顶训练数据，
        #   防止补跑历史时用未来数据。训练失败不删除旧模型，后续 scorer 会回退 c_all3。
        # ★ 2026-11-26：特征集 prod → sel3（+ lg / lg_days / roe）。
        #   walk-forward 纯选股实测：prod +0.125%/笔、2026 −0.28%；sel3 +0.218%/笔、2026 −0.03%
        #   （胜率 41.9% → 44.6%）。组合口径 sel3 +95.9% / 回撤 20.3% vs prod +10.3%。
        # ★ 2026-11-26：训练前增量补资金流面板——sel3 特征的 lg / lg_days 直接读它。
        #   实测增量只拉缺的 1-2 天（约 1s/天）；Tushare 返回空表时脚本内部按
        #   MIN_ROWS_PER_DAY 跳过该日并保留旧数据，不会把特征写成"全市场无资金流"。
        #   失败不阻断主流程：模型仍可用已有面板（缺失值由训练折中位数填补）。
        try:
            _fl = subprocess.run(
                [PY, os.path.join(ROOT, "scripts", "fetch_alt_flow.py"), "--start", "20240102"],
                capture_output=True, text=True, timeout=240)
            if _fl.returncode != 0:
                print(f"[flow] 增量补数 rc={_fl.returncode}，沿用已有面板", file=sys.stderr)
        except (subprocess.SubprocessError, OSError) as _e:
            print(f"[flow] 增量补数异常 {type(_e).__name__}，沿用已有面板", file=sys.stderr)

        _train_cmd = [PY, os.path.join(ROOT, "scripts", "excess_model.py"),
                      "--feature-set", "sel3", "--save-model",
                      os.path.join(ROOT, "data", "models", "excess_ridge_prod.joblib")]
        if args.date:
            _train_cmd += ["--end", args.date]

        # ★ 2026-11-10：模型新鲜度门禁。
        #   训练标签是 T+3 超额 ⇒ 截止日天然滞后 3 个交易日；而全量重建特征要 854s，
        #   盘中/收盘各跑一次就是 28 分钟。这里只在「现有模型比目标截止日旧」时才重训。
        #   目标截止日 ≈ 今天 −5 自然日（覆盖 3 个交易日 + 周末），字符串比较即可。
        _skip_train = False
        _v5_model = False
        try:
            import datetime as _dt
            import joblib as _jl
            _mp = os.path.join(ROOT, "data", "models", "excess_ridge_prod.joblib")
            if os.path.exists(_mp):
                _md = _jl.load(_mp)
                _tt = str(_md.get("trained_through") or "")
                _fs = str(_md.get("feature_spec") or "")
                # v5 LGBM 由 research/selection_lab/train_v5_model.py 单独训练；
                # 每日自动流程不能再跑 sel3 Ridge 覆盖它。
                if "v5" in _fs:
                    _v5_model = True
                    _skip_train = True
                    log(f"[train] 当前为 v5 LGBM（训练至 {_tt}），跳过 sel3 Ridge 自动重训")
                else:
                    _target = (_dt.date.today() - _dt.timedelta(days=5)).strftime("%Y%m%d")
                    if _tt and _tt >= _target:
                        _skip_train = True
                        log(f"[train] 模型已训练至 {_tt}（目标 {_target}），跳过重训")
        except Exception as _e:  # noqa: BLE001
            log(f"[train] 新鲜度检查失败（{type(_e).__name__}），照常重训")

        if _skip_train:
            _hb("train", "ok", "复用现有模型")
        else:
            _tm_ok, _tm_o, _tm_e = run_step("Ridge 超额模型训练", _train_cmd)
            if not _tm_ok:
                log("⚠ 超额模型训练失败：沿用既有模型；若模型不存在则回退 c_all3")
                _degrade("Ridge 训练失败：沿用旧模型或回退 c_all3")

        cmd = [PY, "-m", "engine.pick"]
        if args.date:
            cmd += ["--date", args.date]
        # ★ 方案 C（2026-10-23）：LLM 兜底**默认开启**（engine.pick 的 llm_judge=True），
        #   无需显式传参 —— 关键词匹配不到的政策消息会用 LLM 判利好板块，落
        #   theme_meta.llm_discovered（只展示、未回测、不进选股闸门）。
        ok, _o, _e = run_step("选股 engine.pick", cmd)
        if not ok:
            log("✗ 选股失败，终止")
            _hb("pick", "fail", "engine.pick 退出码非 0")
            return 1
        # ★ 优先用 stderr 里打印的**本次**产物；解析不到才回退目录扫描。
        pj = pick_output_from_stderr(_e) or latest_pick_json(args.date)
        if not pj:
            log("✗ 选股跑完但找不到产物 JSON")
            _hb("pick", "fail", "engine.pick 跑完但无产物 JSON")
            return 2
        log(f"[pick] 本次产物 {os.path.basename(pj)}")
        _hb("pick", "ok", f"产物 {os.path.basename(pj)}")

    ctx = build_context(pj)
    global _PICK_HTML_NAME
    from engine.pick import latest_html_name as _latest_html_name
    _PICK_HTML_NAME = _latest_html_name(ctx.get("moment"))
    if not ctx["as_of"]:
        log("✗ 选股产物缺 as_of")
        _hb("pick", "fail", "选股产物缺 as_of")
        return 2
    if args.max and len(ctx["picks"]) > args.max:
        ctx["picks"] = ctx["picks"][:args.max]
    log(f"[ctx] as_of={ctx['as_of']} 推荐 {ctx['n_recommend']} 只，本次研究 {len(ctx['picks'])} 只")
    if not ctx["picks"]:
        log("⚠ 本轮无可下单推荐 ⇒ 仍出一份报告，结论为「不建议下单」")

    os.makedirs(PAN, exist_ok=True)
    with open(CTX, "w", encoding="utf-8") as f:
        json.dump(ctx, f, ensure_ascii=False, indent=1)

    # ---------- ①½ 挂单计划书（2026-10-23 修复一体化遗漏）----------
    # ★ build_playbook 读 theme_pick_<最近完成交易日> 生成挂单计划书；smoke 的
    #   「选股↔计划书」防泄漏断言依赖它。默认「最近完成交易日」⇒ 盘前/盘中/收盘后
    #   都生成最近已完成日的 playbook（盘中今天未收盘、计划书本就该用 T-1 完整数据）。
    #   软依赖：失败只告警、不中断选股/个股研究。
    _pb_cmd = [PY, os.path.join(ROOT, "scripts", "build_playbook.py")]
    _ok, _o, _e = run_step("挂单计划书", _pb_cmd)
    _hb("playbook", "ok" if _ok else "fail", (_e.strip() or "")[-80:])
    if not _ok:
        log("⚠ 挂单计划书生成失败（不影响选股与个股研究，smoke 会缺 playbook）")

    # ---------- ② 取数 ----------
    if ctx["picks"]:
        codes = [p["ts_code"] for p in ctx["picks"]]
        ok, _o, _e = run_step("Tushare 取数", [PY, os.path.join(ROOT, "scripts", "panorama", "panorama_fetch.py")] + codes)
        if not ok:
            log("⚠ 取数阶段有异常，继续用已有数据尝试出报告")
            _degrade("Tushare 取数部分失败：个股指标可能缺失（四条件会显示「—」）")
            _hb("fetch", "fail", "panorama_fetch 退出码非 0（部分接口失败）")
        else:
            _hb("fetch", "ok", f"{len(codes)} 只")
    else:
        _hb("fetch", "skip", "本轮无可下单推荐，跳过取数")

    # ---------- ③ 分析 ----------
    # ★ 2026-11-04（用户口径）：--zone-realtime ⇒ 买区/止损也按实时数据重算。
    #   `engine.pick` 内部的买区本来就是实时算的（orders），只有报告展示走 official_zone(T-1)，
    #   开启后两者统一；代价是买区跟随现价、止损随行情移动。
    os.environ["ZONE_SOURCE"] = "realtime" if args.zone_realtime else "official"
    if args.zone_realtime:
        log("⚠ 本次买区/止损按**实时数据**重算（ZONE_SOURCE=realtime）："
            "买区会随现价漂移、止损会移动；与回测口径（T-1 冻结）不同")
    ok, _o, _e = run_step("指标计算", [PY, os.path.join(ROOT, "scripts", "panorama", "panorama_analyze.py")])
    if not ok:
        log("✗ 指标计算失败，终止")
        _hb("analyze", "fail", "panorama_analyze 退出码非 0")
        return 1
    _hb("analyze", "ok", "")

    # ---------- ④ 报告 ----------
    ok, _o, _e = run_step("生成报告", [PY, os.path.join(ROOT, "scripts", "panorama", "panorama_report.py")])
    if not ok:
        log("✗ 报告生成失败，终止")
        _hb("report", "fail", "panorama_report 退出码非 0")
        return 1
    _hb("report", "ok", f"reports/panorama-{ctx['as_of']}.html")

    # ---------- ⑤ 结论 ----------
    analysis = json.load(open(os.path.join(PAN, "analysis.json"), encoding="utf-8"))["stocks"]
    print_conclusion(ctx, analysis)
    log(f"\n[✓] 完成：reports/panorama-{ctx['as_of']}.html")

    # ---------- ⑤½ 策略健康（模型通道，只提示不阻断）----------
    #   ★ 2026-11-03：分年衰减 +67.76%→+37.48%→+7.54%，样本外年化仅 4.86%；
    #     而原 strategy_health 只靠实盘台账（3 笔已平仓 < 门槛 20）⇒ 永远"样本不足"，
    #     等于没有告警。这里改读回测月度权益算「滚动 12 个月年化」，不依赖实盘样本。
    try:
        from scripts.strategy_health import model_channel
        _flag, _msg = model_channel(None)
        if _flag is not None:
            print(f"\n**策略健康**：{_msg}")
        else:
            log(f"[health] {_msg}")
    except Exception as e:  # noqa: BLE001
        log(f"⚠ 策略健康检查跳过（{type(e).__name__}: {e}）")

    # ---------- ⑥ 实盘台账结算（仅收盘后）----------
    #  盘中跑没有意义（当日 bar 未定、T+1 判断不了），故只在 closed 时段执行。
    #  软依赖：失败只告警，不影响已产出的报告。
    if ctx.get("moment") == "closed":
        ok, _o, _e = run_step("实盘台账结算", [PY, os.path.join(ROOT, "scripts", "settle_pick.py")])
        if not ok:
            log("⚠ 台账结算失败（不影响本次报告）")
            _hb("settle", "fail", "settle_pick 退出码非 0")
        else:
            _hb("settle", "ok", "")

        # ---------- ⑦ 超跌反弹信号（独立策略，T+1 卖出）----------
        #  与 engine.pick 完全分离：全市场扫描 + 当日尾盘买 + 次日开盘卖。
        #  ⚠ 2026 实测期望仅 +1.08%/笔（归因脚本 artifacts/backtest_oversold_bounce.py
        #    已于 2026-11-02 清理移除；归因结论见 旧版 README §23，数字不变），
        #    只输出候选、不并入买卖建议。
        ok, out, _e = run_step("超跌反弹扫描", [
            PY, os.path.join(ROOT, "scripts", "oversold_bounce.py"), "--scan"])
        if ok:
            _n = [ln for ln in (out or "").splitlines() if ln.startswith("[scan] 命中")]
            log(f"· 超跌反弹：{_n[0][8:] if _n else '已完成'}")
            _hb("oversold", "ok", _n[0][8:] if _n else "")
            ok2, _o2, _e2 = run_step("超跌反弹结算", [
                PY, os.path.join(ROOT, "scripts", "oversold_bounce.py"), "--settle"])
            if not ok2:
                log("⚠ 超跌反弹结算失败")
                _hb("oversold_settle", "fail", "oversold_bounce --settle 退出码非 0")
        else:
            log("⚠ 超跌反弹扫描失败（不影响主策略）")
            _hb("oversold", "fail", "oversold_bounce --scan 退出码非 0")
    else:
        log(f"· 非收盘时段（{ctx.get('moment') or 'unknown'}），跳过台账结算与超跌反弹扫描")
        _hb("settle", "skip", f"moment={ctx.get('moment')}（非 closed）")

    # ---------- ⑧ 心跳判定 ----------
    _hb_check()
    return 0


if __name__ == "__main__":
    sys.exit(main())
