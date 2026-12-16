#!/usr/bin/env python3
"""A21337 线上入口（迁移阶段二：研究延伸管线桥接，仅 2026-12-16 首日）。

说明：独立的生产引擎尚未完成；本版本在 2026-12-16 收盘后调用 Codex 研究延伸管线
（forward_source -> forward_panel -> forward_choices -> continuation -> anchor_extension）
生成 A21337 的首个 live 计划，并写入新飞书表。该桥接不是长期生产实现，
2026-12-17 之后仍须独立引擎替换。首次 20:00 因缺 continuity/forward_choices 失败，
修复依赖顺序后重跑成功；详见 docs/A21337_PRODUCTION.md 与 CHANGELOG 416。
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import feishu_merged as fm  # noqa: E402
from scripts import a21337_funnel_counts as fc  # noqa: E402
from scripts.feishu_projects import token as project_token  # noqa: E402

PY = sys.executable
ART = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/guarded/relearn/tapes/decisions/witness/history/anchors/accounts/extension/results"
ARCHIVE = ROOT / "data/live/a21337"
FIRST_SWITCH_DAY = "20261216"
LAST_BRIDGE_DAY = "20261216"


def _now():
    return datetime.now()


def _today():
    return _now().strftime("%Y%m%d")


def _run(cmd):
    print("+", " ".join(cmd), flush=True)
    p = subprocess.run(cmd, cwd=ROOT, text=True, encoding="utf-8", errors="replace",
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.stdout or ""
    print(out, end="" if out.endswith(chr(10)) else chr(10), flush=True)
    return p.returncode, out


def _prepare(day):
    steps = [
        [PY, "-X", "utf8", "-m", "research.p01.business_grid.discovery.forward_source", "--last", day],
        [PY, "-X", "utf8", "-m", "research.p01.business_grid.discovery.reviewed", "strict", "forward_panel", "--last", day],
        [PY, "-X", "utf8", "-m", "research.p01.business_grid.discovery.reviewed", "strict", "forward_choices", "--last", day],
        [PY, "-X", "utf8", "-m", "research.p01.business_grid.discovery.reviewed", "strict", "continuation", "--last", day],
        [PY, "-X", "utf8", "-m", "research.p01.business_grid.discovery.reviewed", "strict", "anchor_extension", "--last", day],
    ]
    for cmd in steps:
        rc, _ = _run(cmd)
        if rc != 0:
            return False
    return True


def _parse(day):
    path = ART / day / "decisions.csv"
    if not path.exists():
        return None, "缺少 " + str(path)
    import pandas as pd
    d = pd.read_csv(path, dtype={"day": str})
    q = d[(d.algo.astype(str) == "A21337") & (d.day.astype(str) == day)]
    if len(q) != 1:
        return None, "A21337 决策行数异常: " + str(len(q))
    r = q.iloc[0]
    code = "" if pd.isna(r.get("code")) else str(r.get("code")).strip()
    side = int(r.get("side")) if not pd.isna(r.get("side")) else -1
    branch = "超跌修复" if side == 54 else ("放量启动" if side == 75 else "")
    score = limit_up = None
    gate = None
    t_idx = None
    emo = ART / day / "emotion.csv"
    if emo.exists():
        e = pd.read_csv(emo, dtype={"day": str})
        qe = e[e.day.astype(str) == day]
        if len(qe):
            score = int(qe.iloc[0]["score"])
            limit_up = int(qe.iloc[0]["count"])
            t_idx = int(qe.iloc[0]["t"])
            gate = bool(score >= 50 and limit_up >= 80)
    base = allowed = overnight = None
    ef = ART / day / "eligibility.csv"
    if ef.exists():
        e2 = pd.read_csv(ef, dtype={"day": str})
        q2 = e2[e2.day.astype(str) == day]
        if len(q2):
            base = int(q2.iloc[0]["base"])
            allowed = int(q2.iloc[0]["allowed"])
            overnight = int(q2.iloc[0]["overnight"])
    n_rebound = n_volume = 0
    sf = ART / day / "selected.csv"
    if sf.exists() and t_idx is not None:
        s2 = pd.read_csv(sf)
        if "t" in s2 and "expert" in s2:
            n_rebound = int(len(s2[(s2.t == t_idx) & (s2.expert == 259)]))
            n_volume = int(len(s2[(s2.t == t_idx) & (s2.expert == 62)]))
    plan = {
        "date": day,
        "signal_day": day,
        "algo": "A21337",
        "sentiment": score,
        "limit_up": limit_up,
        "market_gate": gate,
        "pool_base": base,
        "pool_allowed": allowed,
        "pool_overnight": overnight,
        "n_rebound": n_rebound,
        "n_volume": n_volume,
        "rule": "a21337_v1",
        "source": "research_forward_extension_bridge",
        "side": side,
        "branch": branch,
        "code": code,
        "has_buy": bool(code),
        "entry_cap_pct": 5.0 if side == 54 else (0.0 if side == 75 else None),
        "hold_days": 4 if side == 54 else (10 if side == 75 else None),
        "advance": None if pd.isna(r.get("advance")) else float(r.get("advance")),
        "above20": None if pd.isna(r.get("above20")) else float(r.get("above20")),
        "first": bool(r.get("first")) if not pd.isna(r.get("first")) else None,
        "created_at": _now().isoformat(timespec="seconds"),
    }
    return plan, ""


def _save(plan, replay=False):
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    name = ("replay_" if replay else "plan_") + plan["date"] + ".json"
    p = ARCHIVE / name
    p.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    return p


def _feishu_log(note):
    try:
        token = project_token("a21337")
        tok = fm.tenant_token()
        sid = fm.ensure_tab(token, tok, "运行日志", index=8)
        rows = fm.read(sid, token, tok, ncol=4, nrow=80)
        logs = [r for r in rows if r and any(str(x).strip() for x in r)]
        if logs and str(logs[0][0]).strip() == "时间":
            logs = logs[1:]
        logs = [[datetime.now().strftime("%Y-%m-%d %H:%M"), "A21337", "run", note]] + logs
        fm.write(sid, token, tok, [["时间", "任务", "结果", "备注"]] + logs[:80], ncol=4, nrow=100)
        return True
    except Exception as exc:
        print("飞书日志写入失败:", type(exc).__name__, str(exc)[:120], flush=True)
        return False


FUNNEL_HEADER = ["基准日", "层级", "规则", "剩余股票数", "剔除股票数", "剩余候选（≤9只列代码）", "剔除候选（≤9只列代码）", "档案"]


def _load_counts(day):
    try:
        p = ARCHIVE / ("funnel_counts_" + str(day) + ".json")
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _funnel_rows(plan):
    day = plan["date"]
    counts = plan.get("funnel_counts") or _load_counts(day) or {}
    c = dict(counts.get("codes") or {})
    c["cand_union"] = sorted(set(c.get("s19_candidates") or []) | set(c.get("s20_candidates") or []))
    def cv(key, fallback=None):
        v = counts.get(key)
        return fallback if v is None else v
    def num(v):
        return "—" if v is None else str(int(v))
    def code_text(n, key):
        if n is None or int(n) <= 0 or int(n) > 9:
            return "—"
        xs = c.get(key) or []
        return "、".join(map(str, xs)) if xs else "—"
    def rem(prev, cur):
        if prev is None or cur is None:
            return None
        return max(0, int(prev) - int(cur))
    rows = []
    def add(level, rule, remain, removed, remain_key, removed_key):
        rows.append([day, level, rule, num(remain), num(removed), code_text(remain, remain_key), code_text(removed, removed_key), "a21337_v1"])
    def blank():
        rows.append(["", "", "", "", "", "", "", ""])
    advance = cv("advance", plan.get("advance"))
    branch = cv("branch", plan.get("branch"))
    if branch is None:
        branch = "超跌修复" if advance is not None and float(advance) >= 0.5 else "放量启动"
    av_txt = f"{float(advance)*100:.1f}%" if advance is not None else "—"
    act = "≥50%" if advance is not None and float(advance) >= 0.5 else "<50%"
    add("分支判断", "B0 分支判断：有有效报价和价格边界的主板非ST样本中，上涨家数 ÷ 全部有效家数 ≥50% → 超跌修复；<50% → 放量启动；恰好 50% 走超跌修复", None, None, "", "")
    add("分支判断", f"B1 当前：上涨家数占比 {av_txt}（{act}）→ {branch}", None, None, "", "")
    base = cv("base", plan.get("pool_base"))
    allowed = cv("allowed", plan.get("pool_allowed"))
    s1m_removed = cv("s1m_removed", plan.get("pool_overnight"))
    overnight = cv("overnight", None if allowed is None or s1m_removed is None else int(allowed) - int(s1m_removed))
    add("选股池", "S1 沪深主板/非ST/上市满60日", base, 0, "", "")
    add("选股池", "S1R 未来30日解禁/证监会未结案", allowed, rem(base, allowed), "", "")
    add("选股池", "S1M 次日晨间新增风险", overnight, s1m_removed, "", "s1m_removed")
    c1 = cv("c1"); c1s = cv("c1s"); c2 = cv("c2")
    add("概念层", "C1 323业务概念归属（股票：k>=0，有概念/同群归属；未含概念走势筛选）", c1, rem(overnight, c1), "c1", "c1_removed")
    add("概念层", "C1S 强同群/业务证据同伴（股票：C1 且 supports>0，至少1名有业务归属支持的同伴；非本人财报）", c1s, rem(c1, c1s), "c1s", "c1s_removed")
    add("概念层", "C2 业务证据覆盖（股票：本人财报或来源证据）", c2, rem(c1s, c2), "c2", "c2_removed")
    s19t = cv("s19_tech"); s19e = cv("s19_evidence"); s19s = cv("s19_strong"); s19c = cv("s19_candidates", plan.get("n_rebound", 0))
    s20t = cv("s20_tech"); s20e = cv("s20_evidence"); s20s = cv("s20_strong"); s20c = cv("s20_candidates", plan.get("n_volume", 0))
    blank()
    add("个股层·超跌修复", "【超跌修复分支】" + ("当前启用" if branch == "超跌修复" else "当前未启用"), None, None, "", "")
    add("个股层·超跌修复", "S19 超跌修复-技术：昨收相对第8/9/10/11日至少3个跌幅>6.25%；当日涨幅>0、收盘≥开盘、收盘位置>55%；成交额≥0.7亿；总市值≤800亿；股价>2元；价格群未弱；锁定概念5日≥3%且站上20日线", s19t, rem(c2, s19t), "s19_tech", "s19_tech_removed")
    add("个股层·超跌修复", "S19 超跌修复-证据：本人财报分项主营占比≥10%；同概念≥5家时收入排名前min(3,向上取整(公司数×10%))；只认可披露日早于T的记录", s19e, rem(s19t, s19e), "s19_evidence", "s19_evidence_removed")
    add("个股层·超跌修复", "S19 超跌修复-强同群：价格群确认≤60交易日；≥2名同概念同伴40日去市场相关性≥0.35且≥32配对日；本人指数联动或≥2名高相关同伴具财报证据且本人60/20日指数相关性≥0.15；修复分支另需≥1名财报支持同伴且本人过财报或与其相关性≥0.35；多概念按强同群→本人财报→有财报同伴数→同概念同伴数排序", s19s, rem(s19e, s19s), "s19_strong", "s19_strong_removed")
    add("个股层·超跌修复", "S19 超跌修复-排序/候选：群内领先分排序取第一名；候选合计", s19c, rem(s19s, s19c), "s19_candidates", "s19_candidates_removed")
    blank()
    add("个股层·放量启动", "【放量启动分支】" + ("当前启用" if branch == "放量启动" else "当前未启用"), None, None, "", "")
    add("个股层·放量启动", "S20 放量启动-技术：5.6%<涨幅<9.8%；成交额≥1亿且>前10日均额×1.75；收盘>前10日均价；昨收相对前10日均价涨幅<4%；股价≥3元；同伴平均上涨且≥50%上涨", s20t, rem(c2, s20t), "s20_tech", "s20_tech_removed")
    add("个股层·放量启动", "S20 放量启动-证据：本人财报分项主营占比≥10%；同概念≥5家时收入排名前min(3,向上取整(公司数×10%))；只认可披露日早于T的记录", s20e, rem(s20t, s20e), "s20_evidence", "s20_evidence_removed")
    add("个股层·放量启动", "S20 放量启动-强同群：价格群确认≤60交易日；≥2名同概念同伴40日去市场相关性≥0.35且≥32配对日；本人指数联动或≥2名高相关同伴具财报证据且本人60/20日指数相关性≥0.15；多概念按强同群→本人财报→有财报同伴数→同概念同伴数排序", s20s, rem(s20e, s20s), "s20_strong", "s20_strong_removed")
    add("个股层·放量启动", "S20 放量启动-排序/候选：趋势分排序取第一名；候选合计", s20c, rem(s20s, s20c), "s20_candidates", "s20_candidates_removed")
    final = cv("final", 1 if plan.get("has_buy") else 0)
    cand_total = (int(s19c) if s19c is not None else 0) + (int(s20c) if s20c is not None else 0)
    add("最终候选", f"最终候选（当前：{branch}） 仅候选，拟买须另查开盘计划", final, rem(cand_total, final), "final", "final_removed")
    sc = cv("sentiment", plan.get("sentiment")); lu = cv("limit_up", plan.get("limit_up"))
    gate = cv("market_gate", plan.get("market_gate"))
    gate_remain = cand_total if gate else 0
    gate_removed = 0 if gate else cand_total
    gate_keep_key = "cand_union" if gate else ""
    gate_rem_key = "" if gate else "cand_union"
    add("大盘层", "情绪分≥50" + (("（实际 " + str(sc) + "）") if sc is not None else ""), gate_remain, gate_removed, gate_keep_key, gate_rem_key)
    add("大盘层", "涨停股数≥80" + (("（实际 " + str(lu) + "）") if lu is not None else ""), gate_remain, gate_removed, gate_keep_key, gate_rem_key)
    add("大盘层", "市场门（双门）", final, rem(cand_total, final), "final", "final_removed")
    return rows


def _feishu_funnel(plan):
    token = project_token("a21337")
    tok = fm.tenant_token()
    sid = fm.ensure_tab(token, tok, "A21337选股漏斗", index=6)
    rows = [FUNNEL_HEADER] + _funnel_rows(plan)
    fm.write(sid, token, tok, rows, ncol=8, nrow=80)


def _feishu_plan(plan):
    try:
        token = project_token("a21337")
        tok = fm.tenant_token()
        replay = bool(plan.get("replay"))
        tag = "回放测试·" if replay else ""
        note = plan.get("note") or "研究延伸管线桥接；独立引擎待完成"
        # daily signal
        sid = fm.ensure_tab(token, tok, "A21337每日信号", index=5)
        rows = fm.read(sid, token, tok, ncol=9, nrow=80)
        body = [r for r in rows[1:] if r and any(str(x).strip() for x in r)] if rows else []
        body = [r for r in body if "生产引擎未就绪" not in " ".join(map(str, r))]
        gate = plan.get("market_gate")
        gtxt = "未通过" if gate is False else ("通过" if gate else "未知")
        if plan.get("sentiment") is not None and plan.get("limit_up") is not None:
            gtxt += "(" + str(plan["sentiment"]) + "/" + str(plan["limit_up"]) + ")"
        body = [r for r in body if str(r[0]).strip() != plan["date"]]
        row = [plan["date"], tag + ("有候选" if plan["has_buy"] else "无候选"), gtxt,
               plan["branch"], plan["code"], "", "", plan["side"], note]
        fm.write(sid, token, tok, [["日期", "状态", "市场门", "分支", "证券代码", "证券简称", "锁定概念", "得分", "备注"]] + body + [row], ncol=9, nrow=100)
        _feishu_funnel(plan)
        # positions
        sid = fm.ensure_tab(token, tok, "A21337持仓监控", index=7)
        fm.write(sid, token, tok, [["日期", "状态", "证券代码", "证券简称", "持仓天数", "买入价", "最新价", "备注"], [plan["date"], ("回放·" if replay else "待开盘买入") if plan["has_buy"] else ("回放·空仓" if replay else "空仓"), plan["code"], "", "", "", "", note]], ncol=8, nrow=60)
        return True
    except Exception as exc:
        print("飞书计划写入失败:", type(exc).__name__, str(exc)[:120], flush=True)
        return False


def cmd_run(args):
    day = args.date or _today()
    replay = bool(args.replay)
    if not replay and day != LAST_BRIDGE_DAY and not args.from_artifacts:
        print("A21337 桥接版仅支持 " + LAST_BRIDGE_DAY + " 首个信号；独立引擎尚未完成，暂停新增。", flush=True)
        return 1
    if replay and day == LAST_BRIDGE_DAY:
        print("A21337：20261216 为桥接首日，已按 live 运行；不使用回放模式。", flush=True)
        return 1
    if not args.from_artifacts:
        if not _prepare(day):
            print("A21337 收盘任务失败：研究延伸管线或数据未就绪；暂停新增。", flush=True)
            return 1
    plan, err = _parse(day)
    if err:
        print("A21337 收盘任务失败：" + err + "；暂停新增。", flush=True)
        return 1
    try:
        counts = fc.compute(day)
        fc.save(day, counts)
        plan["funnel_counts"] = counts
    except Exception as exc:
        print("分项计数落盘失败:", type(exc).__name__, str(exc)[:160], flush=True)
    if replay:
        plan["replay"] = True
        plan["note"] = "回放测试（非live）；" + day + " 收盘，全链路数据拉取/面板/延伸/写表验证"
    p = _save(plan, replay=replay)
    print("A21337 " + day + " 信号：" + ("有候选 " + plan["code"] + " " + plan["branch"] if plan["has_buy"] else "无候选/空仓") + "；归档 " + str(p.relative_to(ROOT)), flush=True)
    if not args.no_feishu:
        _feishu_plan(plan)
        _feishu_log(("replay " if replay else "plan saved ") + plan["date"] + (" " + plan["code"] if plan["has_buy"] else " empty"))
    return 0


def cmd_push(args):
    day = args.date or _today()
    plans = sorted(ARCHIVE.glob("plan_*.json")) if ARCHIVE.exists() else []
    if not plans:
        if day == FIRST_SWITCH_DAY:
            print("A21337 切换首晨：P01 已归档，首个 A21337 收盘计划于今日 20:00 生成；旧 P01 计划作废，不补发。", flush=True)
            return 0
        print("A21337 晨间核对失败：未找到上一交易日正式计划；暂停新增并核对持仓和既有待卖。", flush=True)
        return 1
    plan = json.loads(plans[-1].read_text(encoding="utf-8"))
    if plan["date"] >= day:
        print("A21337 晨间核对：尚未到计划核验日；仅报告已有计划。", flush=True)
        return 1
    if plan["has_buy"]:
        print("A21337 晨间核对 " + plan["date"] + "：买入计划 " + plan["code"] + "（" + plan["branch"] + "），开盘放弃线 +" + str(plan["entry_cap_pct"]) + "%；只核对计划，不自动下单。", flush=True)
    else:
        print("A21337 晨间核对 " + plan["date"] + "：无候选，空仓；不补发旧计划。", flush=True)
    if not args.no_feishu:
        _feishu_log("morning check " + plan["date"])
    return 0


def main():
    ap = argparse.ArgumentParser(description="A21337 online entry (bridge v0)")
    ap.add_argument("action", choices=["run", "push", "schedule"])
    ap.add_argument("--harness", action="store_true")
    ap.add_argument("--date", default="")
    ap.add_argument("--from-artifacts", action="store_true")
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--no-feishu", action="store_true")
    args = ap.parse_args()
    if args.action == "schedule":
        print("A21337：" + ("桥接首日（" + LAST_BRIDGE_DAY + "）；" if LAST_BRIDGE_DAY else "") + "独立生产引擎尚未完成。")
        return 0
    if args.action == "run":
        return cmd_run(args)
    return cmd_push(args)


if __name__ == "__main__":
    raise SystemExit(main())