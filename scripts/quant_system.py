# -*- coding: utf-8 -*-
"""quant-dragon 每日选股与推送系统 · 统一运行入口。

把已有生产链路（行情/题材 → 低吸候选 → Ridge 排序 → 真实回测 → 风控 → 台账）
封装成可配置、可推送、可定时的完整系统。**不重写选股逻辑**，避免第二套口径。

子命令
------
  doctor                环境与配置自检（Python/依赖/策略一致性/渠道/最近产物）
  config                打印运营配置与 config/strategy.py 的对照结果
  run [--date YYYYMMDD] 完整每日流程：主流程 → 推荐 → 推送 → 记录
  push [--date YYYYMMDD] 复用已生成产物，只重新推送
  backtest [--start --end] [--quick]  干净口径滚动样本外回测（复权标签 + purge）
  schedule              输出每个交易日定时运行方式（WorkBuddy 自动化 / Windows 计划任务）

典型用法
--------
  E:/anaconda3/python.exe scripts/quant_system.py doctor
  E:/anaconda3/python.exe scripts/quant_system.py run --date 20261106
  E:/anaconda3/python.exe scripts/quant_system.py push --date 20261106 --channel file --channel console
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.notify import load_config, send_report  # noqa: E402

LOG_PATH = ROOT / "logs" / "quant_system.jsonl"
RISK_LINE = "风险提示：以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎。"


def log_event(kind: str, payload: dict) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": datetime.now().isoformat(timespec="seconds"), "kind": kind, **payload}
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def strategy_parity(cfg: dict) -> list[dict]:
    """运营配置与策略常量对照；不一致必须显式暴露，不允许两套口径并存。"""
    from config import strategy as st
    s = cfg.get("strategy") or {}
    checks = [
        ("ranking", "POOL_SORT", s.get("ranking"), st.POOL_SORT),
        ("daily_top_n", "DAILY_TOP_N", s.get("daily_top_n"), st.DAILY_TOP_N),
        ("hold_days", "SHORT_HOLD_DAYS", s.get("hold_days"), st.SHORT_HOLD_DAYS),
        ("skip_range_regime", "RANGE_SKIP_BUY", s.get("skip_range_regime"), st.RANGE_SKIP_BUY),
    ]
    return [{"key": k, "config_value": v, "strategy_value": getattr(st, name), "match": v == getattr(st, name)}
            for k, name, v, _ in checks]


def artifacts_for(date: str) -> tuple[Path | None, Path]:
    """推送读取的产物必须与 daily_panorama 完全同源。

    ★ 2026-11-07 实测踩坑：`reports/theme_pick_<date>.json` 是 build_playbook 的产物，
      **不含 `action.orders`**，直接读会把「可下单 1 只」推成「今日不买 0 只」。
      真正的选股产物是 `data/live/pick_<date>_<HHMM>.json`（含 action.orders），
      由 `daily_panorama.latest_pick_json` 按产物内 generated_at 取最新一份；
      分析数据是 `data/panorama/analysis.json`（当日覆盖）。
    """
    from scripts.daily_panorama import PAN, latest_pick_json
    pk = latest_pick_json(date)
    return (Path(pk) if pk else None), Path(PAN) / "analysis.json"


def build_push_text(date: str, cfg: dict) -> tuple[str, dict]:
    """用生产唯一展示形式 pick_table.render 生成推送正文，含依据、指标与风险提示。"""
    pk, an = artifacts_for(date)
    if pk is None or not pk.exists():
        raise FileNotFoundError(f"缺少选股产物 data/live/pick_{date}_*.json；请先运行 run 或 daily_panorama.py")
    from scripts.pick_table import render
    text = render(str(pk), str(an) if an.exists() else None, None)
    if not text:
        raise RuntimeError("推荐表渲染为空")
    brief = bool((cfg.get("notify") or {}).get("brief", True))
    if brief:
        # 候选全集长表不进推送，只保留「今日推荐 + 入选依据」。
        cut = text.find("⚠ **以下为候选全集")
        if cut > 0:
            head = text[:cut]
            # 清掉截断处残留的「---」与空引用行，避免推送里出现孤立的 ">"。
            head = re.sub(r"(\n\s*>\s*)+$", "", head)
            head = re.sub(r"(\n\s*-{3,}\s*)+$", "", head).rstrip()
            tail_at = text.find("**入选依据**")
            text = head + ("\n\n" + text[tail_at:] if tail_at > 0 else "")
    n = parse_recommend_count(text)
    try:
        from quant.excess_ridge import model_meta
        mm = model_meta()
    except Exception:  # noqa: BLE001
        mm = {}
    meta = {"date": date, "n_recommend": n, "model": mm,
            "pick_file": str(pk.relative_to(ROOT)),
            "analysis_file": str(an.relative_to(ROOT)) if an.exists() else None}
    header = [f"基准日：{date}（YYYY-MM-DD 为 {date[:4]}-{date[4:6]}-{date[6:]}）",
              f"推荐数量：{n} 只",
              f"排序模型：Ridge 预测 T+3 相对上证超额"
              + (f"（训练至 {mm.get('trained_through')}，样本 {mm.get('n_samples')}）" if mm else "（未加载）"),
              "执行口径：T+1 开盘买入、持有 3 个交易日、−8% 保护性止损、震荡市不推荐。"]
    body = "\n".join(header) + "\n\n" + text.strip() + "\n\n" + RISK_LINE + "\n"
    return body, meta


def parse_recommend_count(text: str) -> int:
    m = re.search(r"今日推荐（(\d+)\s*只", text)
    if m:
        return int(m.group(1))
    if "今日不买（0 只）" in text:
        return 0
    m = re.search(r"今日不买（(\d+)\s*只", text)
    return int(m.group(1)) if m else 0


def run_step(name: str, cmd: list[str], logfile: Path, timeout: int = 3600) -> tuple[int, str]:
    """子进程执行并完整落日志；返回退出码，不用管道吞输出。"""
    logfile.parent.mkdir(parents=True, exist_ok=True)
    print(f"[step] {name} → {' '.join(cmd)}", flush=True)
    with logfile.open("a", encoding="utf-8") as fh:
        fh.write(f"\n===== {datetime.now().isoformat(timespec='seconds')} {name} =====\n")
        fh.flush()
        proc = subprocess.run(cmd, cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT,
                              timeout=timeout, check=False)
    return proc.returncode, str(logfile)


def cmd_doctor(cfg: dict, offline: bool) -> int:
    rows = []

    def add(name, ok, detail=""):
        rows.append((name, bool(ok), detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))

    py = (cfg.get("system") or {}).get("python") or sys.executable
    add("数据 Python 存在", Path(py).exists(), py)
    add("运营配置可解析", bool(cfg), str(ROOT / "config" / "quant_system.toml"))
    for rel in ["scripts/daily_panorama.py", "engine/pick.py", "scripts/pick_table.py",
                "scripts/excess_model.py", "scripts/track_recommend.py", "quant/notify.py",
                "quant/backtest/total_return.py"]:
        add(f"模块存在 {rel}", (ROOT / rel).exists())
    parity = strategy_parity(cfg)
    bad = [p for p in parity if not p["match"]]
    add("运营配置与策略常量一致", not bad,
        "; ".join(f"{p['key']}: toml={p['config_value']} vs strategy={p['strategy_value']}" for p in bad)
        or "ranking/top_n/hold_days/noRange 全部一致")
    ncfg = cfg.get("notify") or {}
    chans = list(ncfg.get("channels") or [])
    add("至少配置本地推送渠道", "file" in chans or "console" in chans, ",".join(chans))
    for ch in ("wecom", "serverchan", "smtp"):
        if ch in chans:
            c = ncfg.get(ch) or {}
            ready = bool(c.get("webhook")) if ch == "wecom" else (
                bool(c.get("sendkey")) if ch == "serverchan" else
                all(c.get(k) for k in ("host", "username", "password")) and bool(c.get("to")))
            add(f"外部渠道 {ch} 参数完整", ready, "未配置时该渠道会跳过，不会假装成功")
    latest = sorted((ROOT / "data" / "live").glob("pick_2*.json"))
    add("存在选股产物（含 action.orders）", bool(latest), latest[-1].name if latest else "无")
    if not offline:
        try:
            import scripts.backtest_plan_portfolio as B
            pro = B.TX._pro()
            cal = pro.trade_cal(exchange="SSE", start_date="20261101", end_date="20261106")
            add("Tushare Pro 连接可用", cal is not None and len(cal) > 0,
                f"trade_cal 返回 {0 if cal is None else len(cal)} 行")
        except Exception as e:  # noqa: BLE001
            add("Tushare Pro 连接可用", False, f"{type(e).__name__}: {str(e)[:120]}")
    failed = [r for r in rows if not r[1]]
    print(f"\n合计 {len(rows)} 项，通过 {len(rows) - len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


def cmd_config(cfg: dict) -> int:
    print(json.dumps({k: v for k, v in cfg.items()}, ensure_ascii=False, indent=2, default=str))
    print("\n[策略一致性]")
    for p in strategy_parity(cfg):
        print(f"  {'OK ' if p['match'] else 'DIFF'} {p['key']}: toml={p['config_value']} "
              f"strategy.py={p['strategy_value']}")
    return 0 if all(p["match"] for p in strategy_parity(cfg)) else 1


def cmd_push(cfg: dict, date: str, channels: list[str] | None) -> int:
    text, meta = build_push_text(date, cfg)
    subject = f"【量化选股】{date} 每日推荐（{meta['n_recommend']} 只）"
    summary = send_report(subject, text, cfg, date, meta=meta, channels=channels)
    print(json.dumps({k: summary[k] for k in
                      ("date", "overall", "n_sent", "n_failed", "n_skipped", "channels")},
                     ensure_ascii=False, indent=2))
    log_event("push", {"date": date, "overall": summary["overall"],
                       "n_recommend": meta["n_recommend"], "channels": summary["channels"]})
    return 0 if summary["overall"] in ("sent", "local_only") else 3


def _latest_completed() -> str:
    """最近已完成交易日：非交易日/盘前不能拿今天当基准日。"""
    try:
        from datahub.realtime import latest_completed_trading_day
        import scripts.backtest_plan_portfolio as BP
        today = datetime.now().strftime("%Y%m%d")
        d = latest_completed_trading_day(BP.TX._pro(), today)
        return d or today
    except Exception:
        return datetime.now().strftime("%Y%m%d")


def cmd_run(cfg: dict, date: str | None, no_push: bool, channels: list[str] | None) -> int:
    start = time.time()
    explicit = date          # 用户显式 --date = 历史回跑（不合并今日舆情）
    date = date or _latest_completed()
    runlog = ROOT / "artifacts" / f"quant_system_run_{date}.log"
    py = (cfg.get("system") or {}).get("python") or sys.executable
    cmd = [py, str(ROOT / "scripts" / "daily_panorama.py")]
    if explicit:
        cmd += ["--date", explicit]
    code, _ = run_step("每日主流程 daily_panorama", cmd, runlog)
    pk, _ = artifacts_for(date)
    ok = code == 0 and pk is not None and pk.exists()
    print(f"[run] 主流程退出码 {code}，选股产物 "
          f"{pk.name if pk and pk.exists() else '缺失'}", flush=True)
    n = None
    push_summary = None
    if not no_push:
        ncfg = cfg.get("notify") or {}
        if ok:
            try:
                text, meta = build_push_text(date, cfg)
                n = meta["n_recommend"]
                subject = f"【量化选股】{date} 每日推荐（{n} 只）"
                push_summary = send_report(subject, text, cfg, date, meta=meta, channels=channels)
            except Exception as e:  # noqa: BLE001
                print(f"[run] 推送内容生成失败：{type(e).__name__}: {e}", file=sys.stderr)
                ok = False
        if not ok and ncfg.get("send_on_failure", True):
            text = (f"【运行告警】{date} 每日选股主流程未正常完成。\n\n退出码：{code}\n"
                    f"日志：{runlog}\n\n请检查 Tushare 额度、网络与产物冻结状态。\n\n{RISK_LINE}")
            push_summary = send_report(f"【量化选股】{date} 运行告警", text, cfg, date,
                                       meta={"date": date, "error": True, "exit_code": code},
                                       channels=channels)
    elapsed = round(time.time() - start, 1)
    rec = {"date": date, "exit_code": code, "pipeline_ok": ok, "n_recommend": n,
           "elapsed_sec": elapsed, "run_log": str(runlog.relative_to(ROOT)),
           "push_overall": (push_summary or {}).get("overall")}
    log_event("run", rec)
    print(json.dumps(rec, ensure_ascii=False, indent=2))
    if push_summary:
        print(f"[run] 推送状态 {push_summary['overall']}（sent={push_summary['n_sent']} "
              f"failed={push_summary['n_failed']} skipped={push_summary['n_skipped']}）")
    return 0 if ok else 1


def cmd_backtest(cfg: dict, start: str | None, end: str | None, quick: bool) -> int:
    py = (cfg.get("system") or {}).get("python") or sys.executable
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    logfile = ROOT / "artifacts" / f"quant_system_backtest_{ts}.log"
    cmd = [py, str(ROOT / "scripts" / "excess_model.py"), "--feature-set", "prod", "--seed", "7"]
    if start:
        cmd += ["--start", start]
    if end:
        cmd += ["--end", end]
    if quick:
        cmd += ["--start", start or "20250701"]
    code, _ = run_step("干净口径滚动样本外回测", cmd, logfile)
    tail = ""
    if logfile.exists():
        lines = logfile.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = "\n".join(lines[-42:])
        print(tail)
    log_event("backtest", {"start": start, "end": end, "quick": quick, "exit_code": code,
                           "log": str(logfile.relative_to(ROOT))})
    return code


def cmd_schedule(cfg: dict) -> int:
    sch = cfg.get("schedule") or {}
    py = (cfg.get("system") or {}).get("python") or sys.executable
    script = ROOT / "scripts" / "quant_system.py"
    print("每个交易日自动运行的两种方式：\n")
    print("方式 A · WorkBuddy 自动化（已在用，推荐）")
    print(f"  盘前主任务：工作日 {sch.get('run_time', '08:05')} 运行 quant_system.py run")
    print(f"  补跑守护：  工作日 {sch.get('guard_time', '08:25')} 检查并重跑")
    print("  非交易日由引擎自动回退到最近已完成交易日；节假日是否推送由 trading_days_only 控制。\n")
    print("方式 B · Windows 任务计划程序（脱离 WorkBuddy 也能跑）")
    print("  在「任务计划程序」中按下面命令创建，触发器设为每个工作日：")
    print(f'  schtasks /Create /TN "quant-dragon-daily" /SC WEEKLY /D MON,TUE,WED,THU,FRI '
          f'/ST {sch.get("run_time", "08:05")} /TR "\\"{py}\\" \\"{script}\\" run" /F')
    print("\n  收盘后复盘推送（可选，16:40）：")
    print(f'  schtasks /Create /TN "quant-dragon-close-push" /SC WEEKLY /D MON,TUE,WED,THU,FRI '
          f'/ST 16:40 /TR "\\"{py}\\" \\"{script}\\" push" /F')
    print("\n注意：schtasks 只按星期几触发，不识别法定节假日；非交易日会推送最近交易日结果，"
          "如需严格跳过节假日请使用 WorkBuddy 自动化（引擎按交易日历判定）。")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="quant-dragon 每日选股与推送系统")
    ap.add_argument("command", choices=("doctor", "config", "run", "push", "backtest", "schedule"))
    ap.add_argument("--date", default=None, help="基准日 YYYYMMDD")
    ap.add_argument("--config", default=None, help="运营配置路径（默认 config/quant_system.toml）")
    ap.add_argument("--channel", action="append", default=None,
                    help="覆盖推送渠道，可重复：file/console/wecom/serverchan/smtp")
    ap.add_argument("--no-push", action="store_true", help="只跑主流程，不推送")
    ap.add_argument("--offline", action="store_true", help="doctor 跳过联网检查")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--quick", action="store_true", help="回测只用 2025-07 之后样本")
    a = ap.parse_args()
    cfg = load_config(a.config)
    if a.command == "doctor":
        return cmd_doctor(cfg, a.offline)
    if a.command == "config":
        return cmd_config(cfg)
    if a.command == "push":
        return cmd_push(cfg, a.date or datetime.now().strftime("%Y%m%d"), a.channel)
    if a.command == "run":
        return cmd_run(cfg, a.date, a.no_push, a.channel)
    if a.command == "backtest":
        return cmd_backtest(cfg, a.start, a.end, a.quick)
    return cmd_schedule(cfg)


if __name__ == "__main__":
    sys.exit(main())
