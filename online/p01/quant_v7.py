#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P01 运行入口。正式命令为 run --harness 和 push --harness，不向券商委托。

自 2026-12-14 收盘切换，main 将生产任务送往 roles_run。该模块统一收盘角色库、
买卖点、对账、风控、归档和飞书表，Harness 只转交最终正文。旧函数保留基础档案复核、
影子组与历史命令兼容。不要从旧的 run_pick 或 cmd_push 单独生成角色计划。
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config import v7 as V7  # noqa: E402  参数单一事实源

PY = sys.executable
LIVE = ROOT / "data" / "live"
PUSH_DIR = ROOT / "reports" / "push"
CACHE_DIR = ROOT / "data" / "backtest" / "cache"
LIVE_CACHE = CACHE_DIR / "marketx_live.pkl"
ETF_PKL = ROOT / "data" / "etf" / "industry_etf.pkl"
CONCEPT_PKL = ROOT / "data" / "ths" / "concept_daily.pkl"
LOG_PATH = ROOT / "logs" / "quant_v7.jsonl"
LOCK = ROOT / "artifacts" / ".v7_run.lock"
POS_FILE = LIVE / "v7_positions.json"
EXIT_OUT = ROOT / "reports" / "exit_v7.json"
RECON_OUT = ROOT / "reports" / "v7_reconcile.json"   # ★ 2026-12-05（D5）持仓对账产物
FUNNEL_DIR = ROOT / "reports"          # 漏斗产物：reports/v7_funnel_<as_of>.json
RISK_LINE = "风险提示：以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎。"
CHILD_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


def funnel_path(as_of: str) -> Path:
    """当日漏斗产物路径（同日重跑覆盖，与 exit_v7.json 同级同类）。

    ★ 2026-12-02 晚：漏斗改为**每天必产出**，无论候选是不是 0 只。
      文件名带 as_of 而不是 HHMM —— 推送里要引用它，稳定名比时间戳好用；
      每次 run 覆盖，永远代表「本基准日最新一次」的漏斗。
    """
    return FUNNEL_DIR / f"v7_funnel_{as_of}.json"


# ---------------------------------------------------------------- 基础设施


def log_event(kind: str, payload: dict) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": datetime.now().isoformat(timespec="seconds"), "kind": kind, **payload}
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _pro():
    from datahub.rate_limit import get_pro
    return get_pro()


def expected_day(now: datetime | None = None) -> str:
    """最近一个已完成交易日（盘前 = T-1；盘后数据未就绪自动回退）。"""
    from config.settings import latest_trade_date
    d = latest_trade_date(now=now)
    if not d:
        raise RuntimeError("交易日历不可用，无法确定基准日；拒绝用旧日期静默出信号")
    return str(d)


def _trade_days(pro, start: str, end: str) -> list[str]:
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    return sorted(str(r["cal_date"]) for _, r in cal.iterrows() if int(r["is_open"]) == 1)


def _latest_marketx() -> Path | None:
    files = sorted(CACHE_DIR.glob("marketx_20220104_*.pkl"))
    return files[-1] if files else None


def _pkl_latest_date(path: Path) -> str:
    """取 ETF/概念 pkl 里所有序列的最大日期；文件缺失返回空串。"""
    if not path.exists():
        return ""
    try:
        data = pickle.loads(path.read_bytes())
    except Exception:  # noqa: BLE001
        return ""
    best = ""
    for v in data.values():
        dates = v.get("dates") or []
        if dates:
            best = max(best, max(str(x) for x in dates))
    return best


def _index_latest_date() -> str:
    """上证指数快照（`{date: {...}}` 结构，与 `_pkl_latest_date` 不同）的最新日期。"""
    p = ROOT / "data" / "index" / "sse_daily.pkl"
    if not p.exists():
        return ""
    try:
        d = pickle.loads(p.read_bytes())
    except Exception:  # noqa: BLE001
        return ""
    return max((str(k) for k in d), default="")


# ---------------------------------------------------------------- 数据刷新


def refresh_marketx(target: str, log) -> tuple[Path, dict]:
    """把全市场日线增量补到 target，写固定路径 marketx_live.pkl（不每日新增快照）。"""
    RAW_LIVE = CACHE_DIR / "marketx_live_raw.pkl"
    if LIVE_CACHE.exists():
        with LIVE_CACHE.open("rb") as fh:
            canonical = pickle.load(fh)
        if target in canonical:
            return LIVE_CACHE, canonical
        del canonical
    raw_history = sorted(CACHE_DIR.glob("marketx_raw_20220104_*.pkl"))
    base = RAW_LIVE if RAW_LIVE.exists() else (raw_history[-1] if raw_history else None)
    if base is None:
        raise RuntimeError("缺少原始行情母版，无法安全增量复权")
    mkt = {str(k): v for k, v in pickle.loads(base.read_bytes()).items()}
    have = max(mkt)
    need = []
    if have < target:
        pro = _pro()
        need = [d for d in _trade_days(pro, have, target) if d > have]
        if need:
            log(f"[data] 日线缺口 {len(need)} 天：{need[0]}~{need[-1]}")
    for i, d in enumerate(need, 1):
        try:
            dl = pro.daily(trade_date=d)
            bs = pro.daily_basic(trade_date=d, fields="ts_code,turnover_rate,circ_mv")
        except Exception as e:  # noqa: BLE001
            log(f"[data] {d} 拉取失败 {type(e).__name__}: {str(e)[:80]}")
            continue
        if dl is None or dl.empty or bs is None or bs.empty:
            log(f"[data] {d} 日线或换手率尚未完整发布")
            continue
        tor, cmv = {}, {}
        if len(bs):
            tor = {str(r["ts_code"]): float(r.get("turnover_rate") or 0) for _, r in bs.iterrows()}
            cmv = {str(r["ts_code"]): float(r.get("circ_mv") or 0) for _, r in bs.iterrows()}
        m = {}
        for _, r in dl.iterrows():
            c = str(r["ts_code"])
            m[c] = {
                "open": float(r["open"]), "high": float(r["high"]),
                "low": float(r["low"]), "close": float(r["close"]),
                "pre_close": float(r.get("pre_close") or 0),
                "pct_chg": float(r.get("pct_chg") or 0),
                "amount": float(r.get("amount") or 0),
                "turnover_rate": tor.get(c, 0.0),
                "circ_mv": cmv.get(c, 0.0),
            }
        mkt[d] = m
        log(f"[data] 日线 {i}/{len(need)} {d}（{len(m)} 只）")
    if target not in mkt or any(day not in mkt for day in need):
        raise RuntimeError("日线刷新有缺失交易日，待补齐后发布行情")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # QFQ: raw 母版先行，再生成前复权 canonical（引擎/实盘统一读 canonical）
    from datahub.pickle_io import write_pickle
    write_pickle(RAW_LIVE, mkt)
    from scripts.build_qfq_cache import build as _build_qfq
    _build_qfq(RAW_LIVE, LIVE_CACHE, refresh_factors=True)
    qfq = pickle.loads(LIVE_CACHE.read_bytes())
    log(f"[data] → {LIVE_CACHE.relative_to(ROOT)}（前复权，{len(qfq)} 天，最新 {max(qfq)}）")
    return LIVE_CACHE, qfq


def _run_fetch(script: str, timeout: int, log) -> int:
    t0 = time.time()
    try:
        r = subprocess.run([PY, str(ROOT / "scripts" / script)], cwd=ROOT, env=CHILD_ENV,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        log(f"[data] {script} 超时 {timeout}s")
        return 1
    tail = ((r.stdout or "")[-400:] + (r.stderr or "")[-400:]).strip().replace("\n", " | ")
    log(f"[data] {script} rc={r.returncode} {time.time()-t0:.0f}s {tail[-300:]}")
    return r.returncode


def ensure_aux_data(target: str, log, allow_stale: bool) -> dict:
    """ETF / 概念日线落后时请求刷新，仍未覆盖 target 时默认中止。allow_stale 可放行。"""
    # ★ 2026-12-06（P0-3）：上证指数本地快照也要跟着推进 —— 回测/选股/卖点三处同源，
    #   缺了它就只能联网取（不可复现）。失败只告警，因为 `load_sse()` 还有 Tushare 兜底。
    idx_d = _index_latest_date()
    if idx_d < target:
        log(f"[data] 上证指数快照 {idx_d or '缺失'} < 基准日 {target} ⇒ 增量刷新")
        _run_fetch("fetch_sse_daily.py", 300, log)
        idx_d = _index_latest_date()
    etf_d = _pkl_latest_date(ETF_PKL)
    if etf_d < target:
        log(f"[data] 行业 ETF 最新 {etf_d or '缺失'} < 基准日 {target} ⇒ 刷新")
        _run_fetch("fetch_industry_etf.py", 1200, log)
        etf_d = _pkl_latest_date(ETF_PKL)
    con_d = _pkl_latest_date(CONCEPT_PKL)
    if con_d < target:
        log(f"[data] 概念指数最新 {con_d or '缺失'} < 基准日 {target} ⇒ 刷新")
        _run_fetch("fetch_ths_concepts.py", 900, log)
        con_d = _pkl_latest_date(CONCEPT_PKL)
    ok = etf_d >= target and con_d >= target
    if not ok and not allow_stale:
        raise RuntimeError(
            f"板块层数据未就绪：行业ETF {etf_d or '缺失'} / 概念 {con_d or '缺失'}，"
            f"基准日 {target}；拒绝用旧数据出信号（如需强跑加 --allow-stale，产物会标注）")
    return {"etf": etf_d, "concept": con_d, "index": idx_d, "ok": ok}


# ---------------------------------------------------------------- 选股


def run_pick(cache: Path, types: str, date: str, log,
             timeout: int = 600, funnel_out: Path | None = None,
             pick_out: Path | None = None, include_shadow: bool = False) -> tuple[int, dict | None, str]:
    cmd = [PY, str(ROOT / "scripts" / "pick_v7.py"), "--types", types, "--cache", str(cache)]
    if date:
        cmd += ["--date", date, "--end", date]
    if include_shadow:
        cmd.append("--include-shadow")
    # ★ 漏斗是诊断开关，**不参与选股判定**（带/不带输出 JSON 逐字节相同，selftest 有锁）。
    #   定时任务固定带上，保证「无论有没有选出票，当天都有漏斗可看」。
    if funnel_out is not None:
        cmd += ["--funnel-out", str(funnel_out)]
    if pick_out is not None:
        pick_out.parent.mkdir(parents=True, exist_ok=True)
        cmd += ["--out", str(pick_out)]
    try:
        r = subprocess.run(cmd, cwd=ROOT, env=CHILD_ENV, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return 1, None, f"pick_v7 超时 {timeout}s"
    txt = (r.stdout or "").strip()
    start = txt.find("{")
    rec = None
    if start >= 0:
        try:
            rec, _ = json.JSONDecoder().raw_decode(txt[start:])
        except ValueError as e:
            log(f"[pick] 输出解析失败：{e}")
    return r.returncode, rec, (r.stderr or "")[-800:]


def _load_funnel(path: Path, log) -> dict | None:
    """读取漏斗产物。

    漏斗是**诊断件**，缺失不应让当天选股失败（选股结果本身已经在 rec 里）；
    但必须留痕并让推送显式说明「未生成」，不能静默当成「没有漏斗这回事」。
    """
    if not path.exists():
        log(f"[漏斗] ⚠ 未生成 {path.relative_to(ROOT)}（推送将标注「未生成」）")
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        log(f"[漏斗] ⚠ 解析失败 {path.name}：{type(e).__name__}: {e}")
        return None


def _pickable(rec: dict) -> list[dict]:
    """按回测口径筛可执行候选：自板块低点涨幅 >= 0（v9 同规则）。

    ★ 2026-12-01 审计后：这条过滤已**下沉到策略层** `pick_v7.py`（源码里有 `if gain < 0: continue`）。
      本函数保留为**双保险 / 断言**，不再承担唯一实现：
      - 若 pick_v7 被改坏（过滤被删），这里仍能挡住 gain<0 的票进推送；
      - 反过来若两者不一致（本层删了），`selftest._v7_entry_checks` 会 FAIL。
      判据：`_pickable` 的输出必须等于 `rec["candidates"]`（策略层已过滤时不产生任何差异）。

    ★ 禁止在这里重排：`pick_v7` 已按 `config.V7.RANK`（默认行业 5 日强度）排好，
      运营壳再按 gain 重排会覆盖策略排序 —— 2026-12-01 实测把 top1 从恒铭达
      换成了北方华创（半导体 5 日 −1.56%，最弱行业），与回测口径直接冲突。
    """
    return [c for c in (rec.get("candidates") or [])
            if c.get("gain_since_low") is not None and float(c["gain_since_low"]) >= 0]


# ---------------------------------------------------------------- 产物与推送


def entry_plan(rec: dict, exit_res: dict | None, recon_res: dict | None,
               kill: dict | None = None) -> dict:
    """按档案分派账户判定。角色单仓不换仓，旧档案仍然保留条件换仓。

    ★ 2026-12-09：`kill_switch` 优先级最高 —— L1 停机时**候选照常展示但不执行**
      （保留信息，避免把「停手」误读成「今天没信号」）。
    """
    from config import roles_online
    if rec.get("rule_profile") == roles_online.RULE_PROFILE:
        from online.p01.roles_exit import plan
        return plan(rec, exit_res, recon_res, kill)
    exits = exit_res or {}
    positions = exits.get("positions") or []
    sell = {p["code"] for p in positions if p["action"] == "sell"}
    retained = {p["code"] for p in positions if p["action"] != "sell"}
    held = retained | sell
    if (kill or {}).get("block_new"):
        mode = "kill_switch"
    elif exits.get("status") not in ("ok", "empty") or (recon_res or {}).get("status") in (
            "no_ledger", "mismatch", "failed"):
        mode = "unverified"
    elif len(retained) >= V7.MAX_POS:
        mode = "full"
    elif len(held) >= V7.MAX_POS:
        mode = "rotate"
    else:
        mode = "buy"
    picks = _pickable(rec)
    return {"mode": mode, "sell_codes": sorted(sell), "hold_codes": sorted(retained),
            "buy_code": picks[0]["code"] if mode in ("buy", "rotate") and picks else None,
            "kill_level": (kill or {}).get("level")}


def write_artifacts(rec: dict, ctx: dict, run_date: str, now: datetime,
                    funnel: dict | None = None, funnel_file: str | None = None) -> dict:
    # ★ v7 快照单独放 data/live/v7/：旧链路同名模式 data/live/pick_*.json 会被
    #   旧工具（smoke / 插件 / 复盘）按「最新文件」误读，1.9KB 的 v7 结构会让它们崩。
    #   守护判据仍用 data/live/daily_<run_date>.json（本函数同时写入）。
    snap_dir = LIVE / "v7"
    if ctx.get("historical_replay"):
        snap_dir = snap_dir / "replay"
    snap_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%H%M%S%f")
    # ★ 2026-12-02 晚：漏斗信息一并进档案，守护任务可以用**程序判据**
    #   （funnel_file 存在 且 funnel_mode 非空）而不只是「文件在不在」。
    _fn_meta = {
        "funnel_file": funnel_file,
        "funnel_mode": (funnel or {}).get("mode"),
        "funnel_universe": (funnel or {}).get("universe"),
        "funnel_stages": len((funnel or {}).get("stages") or []),
        "funnel_survivors": len((funnel or {}).get("survivors") or []),
    }
    payload = {
        "system": "v7",
        "version": "v7_topdown",
        "generated_at": now.isoformat(timespec="seconds"),
        "run_date": run_date,
        **_fn_meta,
        **rec,
        "params": V7.as_backtest_args(),
        "context": ctx,
    }
    snap = snap_dir / f"pick_{rec['date']}_{stamp}.json"
    snap.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    daily = {
        "system": "v7", "run_date": run_date, "as_of": rec["date"],
        "pick_file": str(snap.relative_to(ROOT)),
        "n_candidates": rec.get("n_candidates"),
        "n_pickable": len(_pickable(rec)),
        "n_recommend": int(bool((ctx.get("entry_plan") or {}).get("buy_code"))),
        "market": rec.get("market"), "sectors_bull": rec.get("sectors_bull"),
        **_fn_meta,
        "params": V7.as_backtest_args(),
        "context": ctx,
    }
    daily_path = (snap_dir / f"daily_{rec['date']}.json" if ctx.get("historical_replay")
                  else LIVE / f"daily_{run_date}.json")
    daily_path.write_text(
        json.dumps(daily, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"snapshot": str(snap.relative_to(ROOT)), "daily": str(daily_path.relative_to(ROOT))}


def record_paper(rec: dict, ctx: dict, run_date: str) -> Path:
    """信号台账（幂等：同一基准日覆盖，不重复追加）。口径与推送完全一致（B 类 + 涨幅>=0）。"""
    path = LIVE / "paper_v7.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"records": []}
    rows = _pickable(rec)
    entry = {
        "date": rec["date"], "market": rec.get("market"),
        "rule_profile": rec.get("rule_profile"), "rule_effective_date": rec.get("rule_effective_date"),
        "sectors_bull": rec.get("sectors_bull"),
        "candidates": rows, "n_candidates": rec.get("n_candidates", len(rows)),
        "n_recommend": int(bool((ctx.get("entry_plan") or {}).get("buy_code"))),
        "all_candidates": rec.get("all_candidates", rows),
        "system": "v7", "run_date": run_date, "entry_plan": ctx.get("entry_plan"),
        "data_dates": ctx.get("data_dates") or {},
        "recorded_at": datetime.now().isoformat(timespec="seconds"),
    }
    recs = [x for x in data.get("records", []) if str(x.get("date")) != str(rec["date"])]
    recs.append(entry)
    recs.sort(key=lambda x: str(x.get("date")))
    data["records"] = recs
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def _stop_desc() -> str:
    """止损描述跟随 config：0 = 不设（实测止损降收益且升回撤）。"""
    if V7.EXEC_STOP_LOSS <= 0:
        return "不设固定止损，按 v7 卖点退出"
    return f"单笔止损 −{V7.EXEC_STOP_LOSS:.0f}%（按买入价）"


def run_reconcile(log) -> dict:
    """★ 2026-12-05（D5）：持仓台账对账 —— **在卖点判定之前**跑。

    为什么必须在这里卡一道：`exit_v7` 的唯一输入是 `v7_positions.json`，
    该文件此前只能手工维护。2026-12-01 实际买过恒铭达但文件是空的，12-04 的
    「今日无卖点」其实是「没有任何东西被判定」——而 `run` 只打印一句「持仓为空」，
    不阻断、不退码 ⇒ 零持仓假象可以连续多日成立。

    现在：用 append-only 的成交流水（`v7_fills.jsonl`）推导持仓，与文件比对；
    不一致就把差异写进产物 + 推送，并让 `run` 退码 6（推送仍会发出，
    因为「今天买什么」不该被台账问题连带丢掉，但这次运行必须被标成失败）。

    status: consistent | empty | no_ledger(有持仓文件但无流水) | mismatch | failed
    """
    try:
        from online.p01.v7_reconcile import reconcile, FILLS as _F, POS as _P
        res = reconcile(_F, _P, check_signals=True)
        RECON_OUT.parent.mkdir(parents=True, exist_ok=True)
        RECON_OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        st = res.get("status")
        if st == "mismatch":
            log(f"[对账] ✗ 持仓与成交流水不一致（{res['n_diff']} 条）→ {RECON_OUT.name}")
            for d in res["diffs"][:4]:
                log(f"        · [{d['kind']}] {d.get('code') or ''} {d['detail']}")
        elif st == "no_ledger":
            log(f"[对账] ⚠ 无成交流水（{_F.name} 缺失），但有 {len(res.get('file') or [])} 只持仓记录"
                f" ⇒ 持仓无法验证")
        else:
            log(f"[对账] ✓ {st}（推导未平仓 {len(res.get('derived') or [])} 只 / "
                f"文件 {len(res.get('file') or [])} 只）")
        if res.get("signals_unfilled"):
            log(f"[对账] ~ 有 {len(res['signals_unfilled'])} 条「信号日首选未成交」"
                f"（可能正常放弃，也可能漏执行 —— 清单见 {RECON_OUT.name}）")
        return res
    except Exception as e:  # noqa: BLE001
        log(f"[对账] ⚠ 对账异常（{type(e).__name__}: {e}），按「未验证」处理")
        return {"status": "failed", "error": f"{type(e).__name__}: {e}"}


def run_exit_check(cache: Path, target: str, log, *, persist=True) -> dict | None:
    """判定持仓卖点（规则与回测 topdown_v9 完全一致）。

    2026-12-01 之前 v7 只有买入没有卖出：持仓卖点靠人记，回测却假设「一定按
    规则卖出」。这里把回测的 6 条卖点接到实盘，失败不阻断选股（卖出判定失败
    不应该让「今天买什么」也一起丢失），但会显式记录。

    ★ 2026-12-04 修（P1-1）：返回值统一带 `status`，**失败不再与「无持仓」混为一谈**。
    此前四处 `return None` 语义完全不同（无文件 / 空仓 / 判定出错 / 异常），
    而 `build_push` 用 `if exit_res:` 一刀切 —— 判定失败时推送**整段消失**，
    读者会把它读成「今天没有卖点」，这正是本项目最忌讳的「看起来正常，其实没做」。
      status=ok      判定完成（结构同 exit_v7.judge 输出）
      status=empty   持仓文件存在但为空
      status=missing 持仓文件不存在
      status=failed  判定失败/异常，`error` 给原因
    """
    if not POS_FILE.exists():
        log("[exit] 无持仓文件 → 跳过卖点判定")
        return {"status": "missing"}
    try:
        from online.p01.exit_v7 import judge, load_previous_exit, save_exit_result
        pos = (json.loads(POS_FILE.read_text(encoding="utf-8")) or {}).get("positions") or []
        if not pos:
            log("[exit] 持仓为空 → 无卖点")
            result = {"status": "empty", "date": target, "positions": [], "n_sell": 0}
            if persist:
                save_exit_result(result)
            return result
        res = judge(target, pos, cache, previous_exit=load_previous_exit(target))
        if res.get("error"):
            log(f"[exit] ⚠ 判定失败：{res['error']}")
            return {"status": "failed", "error": res["error"]}
        EXIT_OUT.parent.mkdir(parents=True, exist_ok=True)
        res["status"] = "ok"
        if persist:
            save_exit_result(res)
        log(f"[exit] 持仓 {len(pos)} 只，触发卖点 {res['n_sell']} 只 → {EXIT_OUT.name}")
        return res
    except Exception as e:  # noqa: BLE001
        log(f"[exit] ⚠ 卖点判定异常（{type(e).__name__}: {e}），不影响选股")
        return {"status": "failed", "error": f"{type(e).__name__}: {e}"}


def _pos_desc() -> str:
    """仓位描述跟随 config，避免「1 仓」了文案还写「每只 1/3」。"""
    if V7.MAX_POS <= 1:
        return "单只满仓"
    return f"单只 1/{V7.MAX_POS} 仓"


def render_funnel(fn: dict | None) -> list[str]:
    """把漏斗产物渲染成推送用 markdown 段。

    ★ 2026-12-02 晚新增：**无论有没有选出股票都要展示**（用户要求）。
      所以这里没有「0 候选就不显示」的分支 —— 0 候选时漏斗恰恰最有价值，
      它回答的是「为什么是 0」。

    不用 markdown 表格：现有推送留痕全是「标题 + 列表」，表格在部分 IM 端不渲染。
    """
    if not fn:
        return ["", "## 漏斗（逐层通过）",
                "", "> 本次未生成漏斗产物（pick_v7 未返回或 --funnel-out 写入失败）。"]
    U = int(fn.get("universe") or 0)
    mode = fn.get("mode") or "full"
    stages = fn.get("stages") or []
    surv = len(fn.get("survivors") or [])

    if mode == "gate_blocked":
        out = ["", "## 漏斗（大盘闸门未通过 → 未进入逐票筛选）"]
        bad = [g for g in (fn.get("gates") or []) if not g.get("pass")]
        for g in bad:
            out.append(f"- ✗ **{g.get('label') or g.get('key')}** 未达标"
                       f"（实际 {g.get('value')}，门槛 {g.get('threshold')}）→ 当日直接空仓")
        if not bad:
            out.append("- ✗ 市场级闸门未通过 → 当日直接空仓")
        for s in stages:
            out.append(f"- {s['stage']} {s['label']}：{s['enter']} → **{s['passed']}**"
                       f"（剔除 {s['cut']}）")
        out.append(f"- **未评估 {fn.get('unevaluated', 0)} 只**：策略层在闸门处整段跳过，"
                   f"没有做个股筛选 —— 这是「没评估」，不是「评估后淘汰」。")
        return out

    out = ["", f"## 漏斗（全库 {U} → 候选 {surv}）"]
    if not stages:
        out.append("- 无逐层记录（全库当日无有效行情？）")
        return out
    # 找通过率最低的一层（进入 ≥50 只才算，否则小样本通过率没意义）
    cand = [s for s in stages if int(s.get("enter") or 0) >= 50]
    worst = min(cand, key=lambda s: float(s.get("pass_rate") or 0)) if cand else None
    for s in stages:
        mark = " ⚠" if (worst is not None and s["stage"] == worst["stage"]) else ""
        out.append(f"- **{s['stage']}** {s['label']}：{s['enter']} → **{s['passed']}**"
                   f"（剔除 {s['cut']}，通过 {float(s.get('pass_rate') or 0):.1f}%）{mark}")
    out.append(f"- **最终通过 {surv} 只**（全库 {surv / U * 100:.2f}%）" if U
               else f"- **最终通过 {surv} 只**")
    if worst is not None:
        out.append(f"> ⚠ 通过率最低：**{worst['stage']} {worst['label']}** —— "
                   f"{worst['enter']} 只只过 {worst['passed']} 只"
                   f"（{float(worst.get('pass_rate') or 0):.1f}%）。"
                   f"0 候选时这里是主因，不是某条参数设得太严。")
    return out


def build_push(rec: dict, ctx: dict, run_date: str, max_show: int = 3,
               exit_res: dict | None = None, funnel: dict | None = None,
               recon_res: dict | None = None, kill: dict | None = None) -> tuple[str, dict]:
    rows = _pickable(rec)
    top = rows[:1]
    watch = rows[1:max_show]
    date = rec["date"]
    params = rec.get("params") or {}
    # 晨间推送按收盘快照的参数解释卖点，避免把已关闭的大盘、板块规则写成卖出指令。
    frozen = V7.as_backtest_args() | params
    disabled = set(frozen["disable_sell_rules"].split(","))
    exit_period = rec.get("stock_exit_ma_period") or frozen["exit_ma"]
    sell_rules = [f"个股破 MA{exit_period}"]
    if "stock_dump" not in disabled:
        sell_rules.append(f"个股放量跌（成交额 > {frozen['dump_vol_mult']:g}×前5日均额）")
    for scope, label in (("stock", "个股"), ("sector", "板块")):
        periods = frozen.get(f"exit_{scope}_trend_ma")
        if periods and f"{scope}_lost_bull" not in disabled:
            sell_rules.append(f"{label}失守 MA{periods.replace(',', '/')} 多头")
    if frozen["trail_give"] > 0 and "trail_give" not in disabled:
        sell_rules.append(f"最高收盘回撤 ≥ {frozen['trail_give']:g}%")
    if frozen["max_hold"] > 0 and "max_hold" not in disabled:
        sell_rules.append(f"持有满 {frozen['max_hold']} 个交易日（买入日计 0）")
    if "market_break" not in disabled:
        sell_rules.append("上证破 MA7")
    if "sector_weak" not in disabled:
        sell_rules.append(f"板块连续 {frozen['sec_weak_days']} 日走弱")
    if "sector_dump" not in disabled:
        sell_rules.append("板块放量跌")
    if "sector_drop" not in disabled:
        sell_rules.append(f"板块日收益率低于 {frozen['exit_sec_drop']:g}%")
    lines = [
        f"基准日：**{date}**（{date[:4]}-{date[4:6]}-{date[6:]} 收盘口径，信号用于下一个交易日）"
        f"｜运行日：{run_date}",
        f"市场状态：**{rec.get('market')}**｜多头板块：{rec.get('sectors_bull')} 个",
    ]
    # ★ 2026-12-09：kill-switch 告警必须**顶格**出现在一切内容之前 ——
    #   「今天能不能下单」优先于「今天买什么」。L1 是停机线（block_new），L0/L2 只告警。
    if kill and kill.get("alerts"):
        from engine.v7_kill_switch import render as _render_kill
        lines = _render_kill(kill["alerts"], kill.get("metrics") or {}) + [""] + lines
    freeze = rec.get("rule_freeze_date")
    if freeze:
        effective = rec.get("rule_effective_date")
        replay = ctx.get("historical_replay") or (date < effective if effective else date <= freeze)
        rule_use = "历史回放，当日原计划以归档为准" if replay else "本日收盘决策"
        lines.append(f"规则冻结日 {freeze}（{rule_use}）")
    vol_b = rec.get("vol_b", params.get("vol_b"))
    limit_up_min = rec.get("limit_up_min", params.get("min_limit_up"))
    if vol_b is not None and limit_up_min is not None:
        lines.append(f"买入门槛：个股成交额 > 前 5 日均额的 {vol_b:g} 倍，"
                     f"信号日全市场涨停家数 ≥ {limit_up_min} 家")
    missing = [title for key, title in (("sent_missing", "情绪分"), ("limit_up_missing", "涨停池"))
               if rec.get(key)]
    if rec.get("tail30_missing"):
        missing.append(f"尾盘分钟线（{len(rec['tail30_missing'])} 只）")
    if missing:
        lines.append("⚠ 数据不全，受影响候选已剔除：" + "、".join(missing))
    # ★ 持仓卖点优先展示：先决定「手上的怎么办」，再谈「要不要买新的」
    # ★ 2026-12-04 修（P1-1）：`if exit_res:` 一刀切会把「判定失败」渲染成「没有卖点」。
    #   现在按 status 区分：failed 必须显式喊出来；empty/missing 说明台账为空（本身也是隐患）。
    _exit_status = (exit_res or {}).get("status")
    # ★ 2026-12-05（D5）：对账结论**放在卖点段之前**，因为「卖点是否可信」取决于台账。
    #   不一致时用⚠横幅，并说明「下面的『无卖点』可能只是没被判定到」。
    _recon = recon_res or {}
    _rst = _recon.get("status")
    if _rst in ("mismatch", "failed", "no_ledger"):
        lines += ["", "## ⚠ 持仓台账对账（**本次不可信**）"]
        if _rst == "mismatch":
            lines.append(f"- 成交流水推导的持仓与 `v7_positions.json` **不一致**"
                         f"（{_recon.get('n_diff')} 条差异）")
            for d in (_recon.get("diffs") or [])[:3]:
                lines.append(f"    - [{d.get('kind')}] {d.get('code') or ''} {d.get('detail')}")
            lines.append("- 先跑 `python scripts/v7_reconcile.py --fix` 用流水重建持仓，再重跑本日判定")
            lines.append("- **下面的卖点结论请勿直接采信**：卖出层只认得台账，漏登记的持仓不会被判定")
        elif _rst == "no_ledger":
            lines.append("- 有成交流水缺失（`data/live/v7_fills.jsonl`）：当前持仓无法验证")
            lines.append("- 若确实有持仓，请先用 `scripts/v7_fill.py add` 补记买入成交")
        else:
            lines.append(f"- 对账本身失败：{_recon.get('error') or '原因未知'}")
    elif _rst == "empty":
        lines.append("")
        lines.append("## 持仓台账")
        lines.append("- 成交流水与持仓文件**均为空**（当前确实无持仓）")
    if _exit_status == "failed":
        lines += ["", "## ⚠ 持仓卖点（**判定未完成**）",
                  f"- **判定失败**：{exit_res.get('error') or '原因未知'}",
                  "- ⚠ 不要把本节读成「今天没有卖点」：卖点根本没跑成，请手动核对持仓后再决定"]
    elif _exit_status in ("missing", "empty"):
        lines += ["", "## ⚠ 持仓卖点",
                  "- 当前**无持仓记录** → 无卖点（`data/live/v7_positions.json` 为空）",
                  "- 若实际有持仓但未登记，卖点不会被判定 —— 请先补台账"]
    elif exit_res:
        lines += ["", "## ⚠ 持仓卖点（与回测同规则）"]
        mk = exit_res.get("market") or {}
        if mk.get("ok") is False:
            action = "仅披露，不触发清仓" if "market_break" in disabled else "按规则全部清仓"
            lines.append(f"- **大盘已跌破 MA7**（上证 {mk.get('close')} < MA7 {mk.get('ma7')}），{action}")
        elif mk.get("ok") is None:
            lines.append(f"- 大盘判定不可用：{mk.get('error') or '—'}（个股/板块卖点仍有效）")
        else:
            lines.append(f"- 上证 {mk.get('close')} ≥ MA7 {mk.get('ma7')}，大盘卖点未触发")
        for p in exit_res.get("positions") or []:
            tag = {"sell": "★ 卖出", "hold": "继续持有", "nodata": "无行情"}.get(p["action"], p["action"])
            pnl = f"{p['pnl_pct']:+.2f}%" if p.get("pnl_pct") is not None else "—"
            period = p.get("stock_exit_ma_period", 7)
            average = p.get("stock_exit_ma", p.get("ma7") if period == 7 else None)
            lines.append(f"- **{p['name']}（{p['code']}，{p['sector']}）→ {tag}**"
                         f"｜浮盈 {pnl}｜收 {p.get('close')} / MA{period} {average if average is not None else '—'}")
            for r in p.get("reasons") or []:
                lines.append(f"    - {r}")
        if exit_res.get("n_sell"):
            lines.append("- 执行：**次一交易日开盘卖出**（T+1）；卖点不设价格止损，只看规则")
    # ★ 2026-12-04（P1-2）：先看仓位再谈买。MAX_POS=1 时满仓仍推「今日新增」= 靠人自己想起来不买。
    # 补推旧档案时可能只有旧买入计划，没有风控快照。新判定的 L1 仍须生效。
    plan = ctx.get("entry_plan")
    if not plan or (kill or {}).get("block_new"):
        plan = entry_plan(rec, exit_res, recon_res, kill)
    _full = plan["mode"] == "full"
    if plan["mode"] == "kill_switch":
        watch, top = rows[:max_show], []
        lines += ["", "## 🛑 已停机，今日不新开仓",
                  "Kill-Switch L1 触发（账户回撤 ≥ 停机线）⇒ 候选仅供观察，**不执行买入**；"
                  "已有持仓仍按卖点退出。复核协议见 `docs/P01_KILL_SWITCH.md` §3。"]
    elif _full or plan["mode"] == "unverified":
        watch, top = rows[:max_show], []
        lines += ["", "## 已满仓，不新增" if _full else "## 仓位待核对，候选仅供观察"]
    elif plan["mode"] == "rotate":
        lines += ["", "## 同开盘条件换仓",
                  "旧仓卖出成交并释放足额资金后，可在同一开盘买入新仓；旧仓未全部成交则保留余股，跳过新仓。"]
    else:
        lines += ["", f"## 今日新增（开盘买入 · {_pos_desc()}）"]
    if not top:
        if missing:
            lines += ["", "**本次无新增买入计划，数据不全，需核对。**"]
        elif watch:
            lines += ["", f"**有 {len(rows)} 只候选，仅供观察，不新增买入。**"]
        elif plan["mode"] == "buy":
            lines += ["", "**今日无符合条件的标的，不新增仓位。**"]
        else:
            lines += ["", "**今日无新增候选**（0 只是有效信号，不是漏报）。"]
    else:
        for k, c in enumerate(top, 1):
            nm = c.get("name") or ""
            head = f"{nm}（{c['code']}，{c['sector']}）" if nm else f"{c['code']}（{c['sector']}）"
            extra = []
            if c.get("sector_etf"):
                extra.append(f"板块 ETF：{c['sector_etf']}")
            if c.get("concepts"):
                extra.append("概念：" + "、".join(c["concepts"]))
            lines += [
                f"**{k}. {head}**｜{c['type']} 类买点",
                f"- 收盘涨幅 {c['pct']:+.2f}%｜成交额 ¥{float(c['amt_yi']):.2f} 亿"
                f"｜个股自板块低点日以来 {c['gain_since_low']*100:+.2f}%",
            ]
            if extra:
                lines.append("- " + "｜".join(extra))
            # ★ 放弃线印成「具体价格」，不再写「涨幅 ≥ 9.5% 则放弃」这种要人自己乘的句子
            #   （2026-12-01 审计：该规则此前只存在于文案里，无任何代码判定）
            _ab = c.get("abort_open_above")
            _sc = c.get("signal_close")
            if _ab is not None and _sc is not None:
                tick_note = "，向上取整到分" if rec.get("abort_open_rounding") == "ceil_cent" else ""
                _abort_txt = (f"**开盘价 ≥ {float(_ab):.2f} 元则放弃**"
                              f"（信号日收盘 {float(_sc):.2f} × "
                              f"{1 + frozen['abort_open_gap']/100:.3f}{tick_note}；除权日以当日官方参考价重算）")
            else:
                _abort_txt = f"开盘涨幅 ≥ +{frozen['abort_open_gap']:.1f}% 则放弃，不追高"
            lines += [
                f"- 执行：买入日竞价前复核主板及风险资格，按实际开盘成交回报登记；{_abort_txt}",
                "- 收盘卖点：" + "、".join(sell_rules),
                f"- 上证收盘 ≥ MA7 且前一日情绪 > {frozen['sent_hold']:g} 时暂缓常规卖点。已触发卖单继续等待成交。",
                f"- 风控：{_stop_desc()}；最多同时持有 {V7.MAX_POS} 只（{_pos_desc()}）",
            ]
    if watch:
        lines += ["", "## 备选（仅供观察，不执行）"]
        for k, c in enumerate(watch, len(top) + 1):
            nm = f"{c['name']}({c['code']})" if c.get("name") else c["code"]
            lines.append(f"{k}. {nm}｜{c['sector']}｜{c['type']} 类｜涨幅 {c['pct']:+.2f}%"
                         f"｜成交额 ¥{float(c['amt_yi']):.2f} 亿"
                         f"｜自板块低点日 {c['gain_since_low']*100:+.2f}%")
    # ★ 漏斗段：放在「今日新增 / 备选」之后、「数据口径」之前 ——
    #   读者先看结论（买不买），再看这个结论是怎么筛出来的。0 候选时同样展示。
    lines += render_funnel(funnel)
    dd = ctx.get("data_dates") or {}
    lines += [
        "",
        "## 数据口径",
        f"- 日线：{dd.get('daily') or '—'}（{dd.get('daily_cache') or 'marketx'}，增量刷新）",
        f"- 行业 ETF：{dd.get('etf') or '—'}（已观测映射优先，基金价格按份额调整）",
        f"- 概念指数：{dd.get('concept') or '—'}（ge50 概念池：成员数 ≥ "
        f"{V7.CONCEPT_POOL_MIN_MEMBERS}）",
        f"- 基准日校验：{'✅ 等于最近已完成交易日' if dd.get('aligned') else '⚠ 与最近已完成交易日不一致（见 context）'}",
        "",
        RISK_LINE,
    ]
    meta = {
        "system": "v7", "date": date, "run_date": run_date,
        "n_recommend": len(top), "n_candidates": rec.get("n_candidates"),
        "n_pickable": len(rows),
        "n_sell": (exit_res or {}).get("n_sell") if exit_res else None,
        "exit_checked": bool(exit_res),
        "market": rec.get("market"), "sectors_bull": rec.get("sectors_bull"),
        "entry_plan": plan, "codes": [c["code"] for c in top], "data_dates": dd,
        # 漏斗摘要进 meta，便于守护任务/审计脚本判断「当天到底有没有出漏斗」
        "funnel_mode": (funnel or {}).get("mode"),
        "funnel_universe": (funnel or {}).get("universe"),
        "funnel_stages": len((funnel or {}).get("stages") or []),
    }
    return "\n".join(lines), meta


# ---------------------------------------------------------------- 子命令


def param_drift() -> list[str]:
    """检查 `pick_v7.py` 的 argparse 默认值是否仍与 `config/v7.py` 一致。

    这是防「有人在脚本里另写一份默认值」的断言：2026-12-01 曾因此出现
    实盘 AB / 回测 B / 文档 +329.2% 三套口径并存。任何一处漂移都 fail-closed。
    """
    import ast

    def _val(node: ast.AST):
        """支持三种默认值：字面量 / `V7.XXX` 引用 / 其它表达式（视为漂移）。"""
        if isinstance(node, ast.Constant):
            return node.value
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id == "V7"):
            return getattr(V7, node.attr, "<config 缺该字段>")
        return "<表达式，无法静态核对>"

    src = Path(__file__).with_name("pick_v7.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    found: dict[str, object] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "add_argument":
            if node.args and isinstance(node.args[0], ast.Constant):
                key = str(node.args[0].value)
                if not key.startswith("--"):
                    continue
                for kw in node.keywords:
                    if kw.arg == "default":
                        found[key] = _val(kw.value)
    expected = {
        "--types": V7.TYPES, "--pct-b": V7.PCT_B, "--pct-max": V7.PCT_MAX,
        "--vol-b": V7.VOL_B, "--entry-ma28": V7.ENTRY_MA28,
        "--tail30-max": V7.TAIL30_MAX,
        "--min-limit-up": V7.MIN_LIMIT_UP,
        "--align-mode": V7.ALIGN_MODE, "--concept-mode": V7.CONCEPT_MODE,
        "--rank": V7.RANK, "--sector-rank": V7.SECTOR_RANK,
        "--top-sector": V7.TOP_SECTOR, "--min-sec-ret5": V7.MIN_SEC_RET5,
        "--max-pos": V7.MAX_POS, "--max-per-sec": V7.MAX_PER_SEC,
        "--max-mv": V7.MAX_MV_YI, "--min-amt": V7.MIN_AMT,
        # ★ 2026-12-02 补：这三个此前只有 argparse 默认值、config 里没有字段，
        #   本函数比对不到 ⇒ 命令行改一下零报警。现已归位到 config/v7.py。
        "--market-amt-min-yi": V7.MARKET_AMT_MIN_YI,
        "--market-ma": V7.MARKET_MA,
        "--min-list-days": V7.MIN_LIST_DAYS,
    }
    drift = []
    for k, v in expected.items():
        if k not in found:
            drift.append(f"{k}: 代码里找不到默认值（config={v!r}）")
        elif found[k] != v:
            drift.append(f"{k}: 代码={found[k]!r} ≠ config={v!r}")
    return drift


def cmd_doctor() -> int:
    print("== v7 运营入口自检 ==", flush=True)
    ok = True
    try:
        target = expected_day()
        print(f"[基准日] {target}（最近已完成交易日）", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[基准日] ✗ {e}", flush=True)
        return 2
    RAW_LIVE = CACHE_DIR / "marketx_live_raw.pkl"
    base = RAW_LIVE if RAW_LIVE.exists() else LIVE_CACHE
    if base is None:
        print("[行情] ✗ 无 marketx 缓存", flush=True)
        ok = False
    else:
        mkt = pickle.loads(base.read_bytes())
        latest = max(mkt)
        print(f"[行情] {base.name} 最新 {latest} {'✓' if latest >= target else '✗ 落后'}", flush=True)
        ok = ok and latest >= target
    etf = _pkl_latest_date(ETF_PKL)
    con = _pkl_latest_date(CONCEPT_PKL)
    print(f"[ETF] {etf or '缺失'} {'✓' if etf >= target else '✗ 落后'}", flush=True)
    print(f"[概念] {con or '缺失'} {'✓' if con >= target else '✗ 落后'}", flush=True)
    ok = ok and etf >= target and con >= target
    print(f"[脚本] pick_v7.py {'✓' if (ROOT/'scripts/pick_v7.py').exists() else '✗'}", flush=True)
    drift = param_drift()
    if drift:
        print("[参数] ✗ 代码默认值与 config/v7.py 不一致：", flush=True)
        for d in drift:
            print(f"       - {d}", flush=True)
        ok = False
    else:
        print(f"[参数] ✓ 代码默认值与 config 一致（types={V7.TYPES} pct_b={V7.PCT_B} "
              f"vol_b={V7.VOL_B} entry_ma28={V7.ENTRY_MA28} align={V7.ALIGN_MODE} "
              f"rank={V7.RANK}/{V7.SECTOR_RANK} max_pos={V7.MAX_POS}）", flush=True)
    # P01 买卖规则均已下沉为原生参数。仅研究脚本支持的规则会提示差异。
    # as_command 按时点回放，禁止预支开盘卖款。冻结研究复现另见 repro_command。
    _prof = V7.as_profile_args()
    print(f"[参数] 回测命令（内核原生参数）："
          f"{V7.as_command('data/backtest/cache/marketx_live.pkl', 'reports/v7_review_data.json', target)}", flush=True)
    if _prof:
        print("[参数] ⚠ 该命令**不等价于**当前档案：以下规则只由研究 harness 注入，"
              f"topdown_v9 的 argparse 不认识 ⇒ {sorted(_prof)}", flush=True)
        print(f"[参数] 真正复现当前档案请用：{V7.repro_command()}", flush=True)
    else:
        print("[参数] ✓ 当前档案可完全由上面的命令复现（无 harness 专有规则）", flush=True)
    try:
        from quant.notify import load_config
        cfg = load_config()
        print(f"[推送] channels={cfg.get('notify', {}).get('channels')}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[推送] ✗ {e}", flush=True)
        ok = False
    print("== 结论：", "可运行" if ok else "存在阻塞项", " ==", flush=True)
    return 0 if ok else 3


def _last_run_age_days() -> float | None:
    """运行留痕里最后一条 `kind=run` 距今多少天；无记录返回 None。

    只读文件尾部 64KB，不把上万行日志整个解析一遍。
    """
    if not LOG_PATH.exists():
        return None
    try:
        with LOG_PATH.open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 65536))
            lines = f.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("kind") != "run" or not rec.get("ts"):
            continue
        try:
            return (datetime.now() - datetime.fromisoformat(rec["ts"])).total_seconds() / 86400
        except ValueError:
            return None
    return None


def cmd_schedule() -> int:
    """打印定时任务清单。数据源 = config/v7.SCHEDULE（唯一事实源，勿在此硬编码时间）。"""
    live = V7.online_snapshot()
    print(f"线上档案 {live['profile']}（自 {live['effective_date']} 收盘信号起生效）", flush=True)
    print("定时任务清单（源：config/v7.py::SCHEDULE）：", flush=True)
    for paper, label in ((False, "线上系统 · P01"), (True, "策略研究 · 纸面观察与数据追踪")):
        tasks = [task for task in V7.SCHEDULE if bool(task.get("paper_only")) == paper]
        print(f"【{label}】{len(tasks)} 项", flush=True)
        for row in tasks:
            print(f"  {row['time']:<26} →  {row['cmd']}", flush=True)
            print(f"  {'':<26}    {row['task']}", flush=True)
            print(f"  {'':<26}    rrule: {row['rrule']}", flush=True)
    print(f"  Python：{PY}", flush=True)
    # ★★ 2026-12-08 用户告知：实际调度在 **DeepSeek harness**，不在本机 automation 平台。
    #   因此「平台任务列表」与「本机 jsonl 留痕」都**不是**调度状态的证据。旧文案把两者
    #   当证据（先说"列表为空"、再说"2 天没跑就是停跑"），在外部调度下全是误报。
    print(f"  目标调度平台：{getattr(V7, 'SCHEDULE_PLATFORM', '（未在 config 声明）')}", flush=True)
    print("⚠ 本清单只说明「应该跑什么」，**不校验任务是否仍在调度平台上** ⇒ 以对应调度器为准。",
          flush=True)
    print(f"   留痕口径：{getattr(V7, 'SCHEDULE_TELEMETRY_NOTE', '')}", flush=True)
    age = _last_run_age_days()
    if age is None:
        print(f"⚠ 本机留痕 {LOG_PATH.name} 没有任何 run 记录 —— **不等于停跑**"
              f"（外部调度若不回写本目录，留痕天然为空）。", flush=True)
    elif age > 2:
        print(f"⚠ 本机最后一次 run 在 **{age:.1f} 天前**：若任务确实在本目录执行 ⇒ 疑似停跑；"
              f"若在外部 harness 运行 ⇒ 属正常，请到 harness 侧核对。", flush=True)
    else:
        print(f"✓ 本机最后一次 run 在 {age:.1f} 天前（本机留痕正常）。", flush=True)
    return 0


def _acquire_lock() -> bool:
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    if LOCK.exists():
        try:
            age = time.time() - LOCK.stat().st_mtime
            if age < 3600:
                print(f"[run] ⚠ 已有一轮在跑（锁龄 {age:.0f}s）⇒ 跳过", flush=True)
                return False
            LOCK.unlink(missing_ok=True)
        except OSError as e:
            print(f"[run] ⚠ 清理陈旧锁失败（按继续处理）：{type(e).__name__}: {e}", flush=True)
    LOCK.write_text(json.dumps({"pid": os.getpid(), "at": datetime.now().isoformat()}), encoding="utf-8")
    return True


def cmd_run(args) -> int:
    if not _acquire_lock():
        return 0
    t0 = time.time()
    now = datetime.now()
    run_date = now.strftime("%Y%m%d")
    lines: list[str] = []

    def log(msg: str) -> None:
        print(msg, flush=True)
        lines.append(msg)

    try:
        target = args.date or expected_day(now)
        log(f"[run] 运行日 {run_date} / 基准日 {target}"
            f"{'（用户指定）' if args.date else '（最近已完成交易日）'}")

        # 1) 数据层
        if args.date:
            log("[data] 指定基准日，读取现有日线缓存。是否为历史回放另行判断")
            cache = LIVE_CACHE if LIVE_CACHE.exists() else _latest_marketx()
            if cache is None:
                raise RuntimeError("无 marketx 缓存")
            mkt = pickle.loads(cache.read_bytes())
        elif args.no_refresh:
            log("[data] --no-refresh 跳过日线刷新，辅助数据仍按需检查与更新")
            cache = LIVE_CACHE if LIVE_CACHE.exists() else _latest_marketx()
            if cache is None:
                raise RuntimeError("无 marketx 缓存")
            mkt = pickle.loads(cache.read_bytes())
        else:
            cache, mkt = refresh_marketx(target, log)
        daily_d = max(mkt)
        if target not in mkt:
            raise RuntimeError(f"日线缺少基准日 {target}（缓存最新 {daily_d}），拒绝出信号")
        aux = ensure_aux_data(target, log, allow_stale=args.allow_stale) if not args.date \
            else {"etf": _pkl_latest_date(ETF_PKL), "concept": _pkl_latest_date(CONCEPT_PKL),
                  "index": _index_latest_date(), "ok": True}
        ctx = {"data_dates": {"daily": daily_d, "etf": aux["etf"], "concept": aux["concept"],
                              "index": aux.get("index"),
                              "target": target, "daily_cache": cache.name,
                              "aligned": daily_d == target == aux.get("etf") == aux.get("concept")},
               "allow_stale": bool(args.allow_stale), "picker": "scripts/pick_v7.py"}

        # 2) 选股（★ 同时产出漏斗：无论最终候选几只、甚至大盘闸门拦下，都要有）
        # 生效收盘之前的重算写入回放目录，保留已经发出的收盘计划。
        historical = target < V7.RULE_EFFECTIVE_DATE or bool(args.date and target < daily_d)
        if args.date and not historical and target < run_date:
            try:
                historical = target != expected_day(now)
            except RuntimeError:
                historical = True
        ctx["historical_replay"] = historical
        _fn_p = funnel_path(target)
        if historical:
            _fn_p = LIVE / "v7/replay" / _fn_p.name
        if not args.date and not args.no_refresh and target == run_date:
            from engine import v7_members
            from datahub import v7_pit
            try:
                fine = v7_pit.fetch_fine(_pro(), target)
                log(f"[行业成员] {fine.name}")
            except Exception as exc:
                log(f"[行业成员] {target} 归档失败：{type(exc).__name__}: {exc}")
            try:
                proxy = v7_pit.capture_proxies()
                log(f"[行业ETF映射] {proxy.name}")
            except Exception as exc:
                log(f"[行业ETF映射] 归档失败：{type(exc).__name__}: {exc}")
            try:
                observed_file = v7_members.capture_today()
                log(f"[概念成员] {observed_file.name}")
            except Exception as exc:
                log(f"[概念成员] 本日获取失败，采用此前最近的已知成分：{type(exc).__name__}")
        code, rec, err = run_pick(cache, args.types, target, log, funnel_out=_fn_p,
                                  pick_out=_fn_p.with_name(f"candidates_{target}.json") if historical else None,
                                  include_shadow=not historical)
        if code != 0 or rec is None:
            raise RuntimeError(f"pick_v7 失败 rc={code} {err[-300:]}")
        shadow_plan = rec.pop("_shadow_signals", None)
        shadow_failed = False
        if not historical:
            try:
                from online.p01.v7_shadow_daily import observe
                observe(target, mkt, cache, shadow_plan, directory=LIVE / "v7_shadow")
                log(f"[影子账户] {target} 两组纸面观察已归档")
            except Exception as e:
                shadow_failed = True
                log(f"[影子账户] {target} 未完成：{type(e).__name__}: {e}")
        log(f"[pick] 基准日 {rec['date']} 市场 {rec['market']} 候选 {rec['n_candidates']} 只")
        funnel = _load_funnel(_fn_p, log)
        if funnel:
            log(f"[漏斗] mode={funnel.get('mode')} 层数={len(funnel.get('stages') or [])} "
                f"全库={funnel.get('universe')} 未评估={funnel.get('unevaluated')} "
                f"→ {_fn_p.relative_to(ROOT)}")

        # 2.5) 持仓卖点判定（与回测 topdown_v9 同规则；失败不阻断选股）
        # ★ 2026-12-05（D5）：**先对账再判卖** —— 空台账/漏登记会让「无卖点」变成假象，
        #   因此对账必须发生在 exit 之前，且结果要进推送与退出码。
        if ctx["historical_replay"]:
            # 旧日选股回放不能使用今天的持仓生成交易指令。
            recon_res, exit_res = {}, {"status": "missing"}
        else:
            recon_res = run_reconcile(log)
            exit_res = run_exit_check(cache, rec["date"], log,
                                      persist=recon_res.get("status") in ("consistent", "empty"))
        ctx["concept_member_observed"] = rec.get("concept_member_observed")
        ctx["concept_membership"] = rec.get("concept_membership")
        ctx["industry_membership"] = rec.get("industry_membership")
        ctx["etf_mapping_as_of"] = (rec.get("industry_etf") or {}).get("mapping_as_of")

        # 2.6) Kill-Switch（L0 告警 / L1 停机 / L2 复审告警）—— 必须在写产物与推送之前，
        #      这样「今天不新开仓」能进 entry_plan 和推送顶部，而不是事后补一句。
        #      回放历史日不判定：那天的账户状态今天无法还原，判了也是错的口径。
        kill: dict = {}
        if not ctx["historical_replay"]:
            try:
                from engine.v7_kill_switch import evaluate as _kill_eval
                kill = _kill_eval(as_of=rec["date"], mkt=mkt)
                if kill.get("alerts"):
                    log(f"[kill] {kill['level']}：" + "；".join(kill["alerts"]))
                else:
                    log(f"[kill] ok（账户回撤 {kill['metrics']['account_dd']:.2f}%，口径 {kill['basis']}）")
            except Exception as e:  # noqa: BLE001
                # 判定失败**不停机**（误停=漏信号），但必须顶格告警，绝不静默。
                kill = {"level": "unknown", "block_new": False,
                        "alerts": [f"⚠ Kill-Switch 判定失败（{type(e).__name__}: {e}）"
                                   "⇒ 本次**未停机**，请人工确认账户回撤"],
                        "metrics": {}, "basis": "error"}
                log(f"[kill] ⚠ 判定失败：{type(e).__name__}: {e} → 告警但不自动停机")
        ctx["kill_switch"] = kill
        ctx["entry_plan"] = entry_plan(rec, exit_res, recon_res, kill)
        ctx["exit_decision"] = exit_res
        ctx["reconcile_status"] = recon_res.get("status")

        # 3) 产物
        paths = write_artifacts(rec, ctx, run_date, now, funnel=funnel,
                                funnel_file=(_fn_p.relative_to(ROOT).as_posix() if funnel else None))
        log(f"[out] 快照 {paths['snapshot']} / 档案 {paths['daily']}")

        # 4) 推送
        push_summary = None
        text, meta = build_push(rec, ctx, run_date, exit_res=exit_res, funnel=funnel,
                                recon_res=recon_res, kill=ctx.get("kill_switch"))
        if not args.no_push and not historical:
            from quant.notify import load_config, send_report
            cfg = load_config()
            subject = f"【量化选股 v7】{rec['date']} 每日推荐（{meta['n_recommend']} 只）"
            push_summary = send_report(subject, text, cfg, rec["date"], meta=meta)
            log(f"[push] {push_summary['overall']}（sent={push_summary['n_sent']} "
                f"failed={push_summary['n_failed']} skipped={push_summary['n_skipped']}）")

        # 5) 台账 + 留痕
        # ★ 2026-12-05（D5）：对账不一致 ⇒ 本次运行退码 6。推送照发（信息不该连带丢失），
        #   但退出码必须让守护/自动化能看到「这次的卖点判定是建在一份不可信的台账上」。
        # ★ 2026-12-06 审计（F8）：**`no_ledger` 不再退 6**。
        #   `no_ledger` = 「有持仓文件但没成交流水」——手工维护持仓、或流水还没开始记的日子都会命中。
        #   它被算进 6 的话，守护会天天告警、把真正的 `mismatch` 淹掉。
        #   现在：6 只留给 `mismatch`（推导≠文件）与 `failed`（对账本身崩了）；
        #   `no_ledger` 保留**推送里的 ⚠ 横幅**（见 build_push），退出码 0，但 run 日志里照记 status。
        _recon_bad = (recon_res or {}).get("status") in ("mismatch", "failed")
        _rc = 6 if _recon_bad else int(shadow_failed)
        rec_log = {"date": rec["date"], "run_date": run_date, "exit_code": _rc,
                   "historical_replay": historical,
                   "n_candidates": rec.get("n_candidates"), "n_recommend": meta["n_recommend"],
                   "market": rec.get("market"), "elapsed_sec": round(time.time() - t0, 1),
                   "pick_file": paths["snapshot"],
                   "push_overall": (push_summary or {}).get("overall"),
                   "funnel_file": (_fn_p.relative_to(ROOT).as_posix() if funnel else None),
                   "funnel_mode": meta.get("funnel_mode"),
                   "reconcile": {"status": (recon_res or {}).get("status"),
                                 "n_diff": (recon_res or {}).get("n_diff"),
                                 "n_holdings": len((recon_res or {}).get("derived") or [])},
                   "data_dates": ctx["data_dates"]}
        log_event("run", rec_log)
        if not ctx["historical_replay"]:
            try:
                paper_path = record_paper(rec, ctx, run_date)
                log(f"[paper] 基准日 {rec['date']} → {paper_path.relative_to(ROOT)}")
            except Exception as e:
                log(f"[paper] 台账写入失败：{type(e).__name__}: {e}")
                _rc = _rc or 1

        print(json.dumps({"ok": True, **rec_log}, ensure_ascii=False, indent=1), flush=True)
        return _rc
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        log(f"[run] ✗ {msg}")
        log_event("run_failed", {"run_date": run_date, "error": msg,
                                 "elapsed_sec": round(time.time() - t0, 1)})
        if not args.no_push and not args.date:
            try:
                from quant.notify import load_config, send_report
                cfg = load_config()
                subject = f"【量化选股 v7】{run_date} 运行告警"
                alert = ("# v7 每日选股未正常完成\n\n"
                         f"- 运行日：{run_date}\n- 原因：{msg}\n"
                         f"- 已执行步骤：\n" + "\n".join(f"  - {x}" for x in lines[-12:]) +
                         f"\n\n{RISK_LINE}")
                send_report(subject, alert, cfg, run_date, meta={"system": "v7", "error": True})
            except Exception as e2:  # noqa: BLE001
                log(f"[push] 告警推送也失败：{type(e2).__name__}: {e2}")
        return 3 if "未就绪" in msg or "落后" in msg else 1
    finally:
        LOCK.unlink(missing_ok=True)


def _v7_snapshots() -> list[Path]:
    """只认 data/live/v7/pick_<as_of>_<时间戳>.json（与旧链路目录隔离）。"""
    return sorted((LIVE / "v7").glob("pick_*_*.json"))


def cmd_push(args) -> int:
    """按文件名取最后一份正式快照重发。可指定基准日，默认不核对上一交易日。"""
    snaps = _v7_snapshots()
    if args.date:
        snaps = [p for p in snaps if p.name.split("_")[1] == args.date]
    if not snaps:
        print(f"[push] 基准日 {args.date or '最新'} 没有 v7 快照", file=sys.stderr)
        return 3
    latest = snaps[-1]
    target = latest.name.split("_")[1]
    payload = json.loads(latest.read_text(encoding="utf-8"))
    ctx = payload.get("context") or {}
    run_date = payload.get("run_date") or datetime.now().strftime("%Y%m%d")
    # 重推也要带卖点：否则同一天「完整跑」和「补推」两版内容不一致
    # ★ 2026-12-04：失败不再折成 None（否则推送里整段消失、被读成「无卖点」）
    exit_res = ctx.get("exit_decision")
    if exit_res is None:
        # 旧档案只有候选，读取相同日期的收盘判定；禁止拿当前持仓回填。
        history = EXIT_OUT.parent / "exit_v7_history" / f"{target}.json"
        source = history if history.exists() else EXIT_OUT
        saved = json.loads(source.read_text(encoding="utf-8")) if source.exists() else {}
        exit_res = saved if saved.get("date") == target else {"status": "missing"}
    # 重推也要带漏斗：否则同一天「完整跑」和「补推」两版内容不一致
    funnel = _load_funnel(funnel_path(payload["date"]),
                          lambda m: print(m, file=sys.stderr))
    # 重推不重算账户状态：优先复用快照里的判定结果，缺失时才现算（保证同日两版一致）。
    kill = ctx.get("kill_switch")
    if kill is None:
        try:
            from engine.v7_kill_switch import evaluate as _kill_eval
            kill = _kill_eval(as_of=payload["date"])
        except Exception as e:  # noqa: BLE001
            kill = {"level": "unknown", "block_new": False, "metrics": {}, "basis": "error",
                    "alerts": [f"⚠ Kill-Switch 判定失败（{type(e).__name__}: {e}）⇒ 请人工确认"]}
    text, meta = build_push(payload, ctx, run_date, exit_res=exit_res, funnel=funnel,
                            recon_res={"status": ctx.get("reconcile_status")}, kill=kill)
    from quant.notify import load_config, send_report
    cfg = load_config()
    subject = f"【量化选股 v7】{payload['date']} 每日推荐（{meta['n_recommend']} 只）"
    s = send_report(subject, text, cfg, payload["date"], meta=meta)
    print(f"[push] {s['overall']} 来源 {latest.name}")
    log_event("push", {"date": payload["date"], "source": latest.name, "overall": s["overall"]})
    return 0


def main() -> int:
    stream_guard = True
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            stream_guard = False
    if not stream_guard:
        print("[warn] stdout/stderr 不支持 reconfigure，中文可能乱码", file=sys.stderr)
    ap = argparse.ArgumentParser(description="线上系统 · P01 每日运营入口")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="每日完整流程")
    p.add_argument("--date", default=None, help="角色任务仅接受当天收盘日。旧日复核按隔离回放执行")
    p.add_argument("--harness", action="store_true", help="由 Harness 转发唯一正文，程序同步 P01 工作簿")
    p.add_argument("--types", default=V7.TYPES,
                   help="买点类型（默认 B：只做放量突破；A=缩量贴线已实证稀释收益）")
    p.add_argument("--no-push", action="store_true", help="关闭推送，保留本地写入")
    p.add_argument("--no-refresh", action="store_true", help="旧版参数。角色单仓拒绝跳过收盘刷新")
    p.add_argument("--allow-stale", action="store_true", help="旧版参数。角色单仓拒绝放宽行情时点")
    sub.add_parser("doctor", help="数据与环境自检")
    sub.add_parser("schedule", help="打印定时任务说明")
    q = sub.add_parser("push", help="晨间仅核对上一交易日收盘归档，切换首晨只报提示")
    q.add_argument("--date", default=None, help="角色任务只允许上一交易日正式快照")
    q.add_argument("--harness", action="store_true", help="只向 Harness 返回当晨正文，同步 P01 工作簿")
    args = ap.parse_args()
    if args.cmd in ("run", "push"):
        from config import roles_online
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        if (args.harness or roles_online.active(today)
                or (args.date and roles_online.active(args.date))):
            from online.p01.roles_run import run
            return run(args)
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "doctor":
        print("角色部署档案", V7.online_snapshot()["profile"], V7.online_snapshot()["sha256"])
        print("以下为 P01 基础档案检查。角色预检见 python -m online.p01.roles_run check --help。")
        return cmd_doctor()
    if args.cmd == "schedule":
        return cmd_schedule()
    if args.cmd == "push":
        return cmd_push(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
