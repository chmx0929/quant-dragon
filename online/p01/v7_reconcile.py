#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P01 从成交流水推导持仓，核对持仓文件并写出报告。

命令行默认写 reports/v7_reconcile.json，--out 可指定其他报告位置。--json 还向
标准输出打印报告。没有 --fix 时不写成交或持仓文件。主流程直接调用 reconcile()，
自行管理报告输出。--check-signals 追加有信号而未登记成交的提示。

状态及退出码
------------
consistent   有流水且与持仓一致，包括已全部平仓。
empty        没有成交记录且持仓为空。不能由此确认券商实际空仓。
no_ledger    有持仓但无成交记录。默认仅报告，--fix 被拒并返回 6。
mismatch     流水与持仓不符。未请求修复或修复被拒时返回 6。

--fix 在流水可用于推导时重建持仓文件，报告仍描述修复前的核对结果。存在无效成交
或状态为 no_ledger 时拒绝重建。正常核对返回 0。文件读取等错误可能直接抛出异常。

"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from filelock import FileLock
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.v7_ledger import replay_fills

FILLS = ROOT / "data" / "live" / "v7_fills.jsonl"
POS = ROOT / "data" / "live" / "v7_positions.json"
PAPER = ROOT / "data" / "live" / "paper_v7.json"
OUT = ROOT / "reports" / "v7_reconcile.json"
IND = ROOT / "research" / "selection_lab" / "industry_map.pkl"
CACHE_GLOB = "marketx_20220104_*.pkl"


def write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_fills(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for i, ln in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        ln = ln.strip()
        if not ln:
            continue
        try:
            rows.append(json.loads(ln))
        except json.JSONDecodeError as e:
            raise SystemExit(f"[reconcile] {path.name} 第 {i} 行不是合法 JSON：{e}")
    return rows


def _read_positions(path: Path) -> list[dict] | None:
    if not path.exists():
        return None
    try:
        d = json.loads(path.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError as e:
        raise SystemExit(f"[reconcile] {path.name} 不是合法 JSON：{e}")
    return list(d.get("positions") or [])


def derive_positions(rows: list[dict]) -> list[dict]:
    return replay_fills(rows)[0]


def _sectors() -> dict[str, str]:
    try:
        import pickle
        return pickle.loads(IND.read_bytes()) if IND.exists() else {}
    except Exception:  # noqa: BLE001
        return {}


def _trading_days() -> list[str]:
    """行情缓存里的交易日序列（用于算「信号日 → 买入日」）。"""
    try:
        import pickle
        cands = sorted((ROOT / "data" / "backtest" / "cache").glob(CACHE_GLOB))
        live = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
        p = live if live.exists() else (cands[-1] if cands else None)
        return sorted(str(k) for k in pickle.loads(p.read_bytes())) if p else []
    except Exception:  # noqa: BLE001
        return []


def signal_gaps(days: list[str], fills: list[dict]) -> list[dict]:
    """「有信号但流水里没有对应买入」的清单。**只提示，不判错**。

    合法未成交包括开盘达到对应档案的放弃线、停牌等。角色版只核对有买入代码的计划。
    情绪闸门 SENT_BUY_MIN 拦截、满仓、或者就是**人没有执行**。本函数只把差异摆出来，
    让「漏执行」不再只能靠回忆。
    """
    if not PAPER.exists() or not days:
        return []
    try:
        recs = json.loads(PAPER.read_text(encoding="utf-8")).get("records") or []
    except json.JSONDecodeError:
        return []
    idx = {d: i for i, d in enumerate(days)}
    bought = {(str(f.get("date") or ""), str(f.get("code") or ""))
              for f in fills if str(f.get("side") or "").lower() == "buy"}
    gaps = []
    for r in recs:
        cands = r.get("candidates") or []
        from config import roles_online
        if r.get("rule_profile") == roles_online.RULE_PROFILE and not (r.get("entry_plan") or {}).get("buy_code"):
            continue
        if not cands or r.get("sent_blocked") or (r.get("entry_plan") or {}).get("mode") in ("full", "unverified"):
            continue
        d0 = str(r.get("date") or "")
        i = idx.get(d0)
        if i is None or i + 1 >= len(days):
            continue        # 信号日之后还没有数据 ⇒ 未到期，不算差异
        bd = days[i + 1]
        if roles_online.active(bd) and not roles_online.active(d0):
            continue  # 切换日晨不执行原计划，不能提示为漏单。
        c = str((cands[0] or {}).get("code") or "")
        if not c or (bd, c) in bought:
            continue
        gaps.append({"signal_day": d0, "buy_day": bd, "code": c,
                     "name": (cands[0] or {}).get("name"),
                     "note": "信号日首选未在买入日成交（可能：竞价放弃/高开放弃/未执行）"})
    return gaps


def _cmp(a, b, tol: float = 1e-6) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return str(a) == str(b)


def _rel(p: Path) -> str:
    """相对项目根展示路径；**不得因路径在项目外而抛异常**（审计 A5）。

    原实现直接 `fills_path.relative_to(ROOT)`：只要调用方传的是相对路径
    （`--fills artifacts/x.jsonl`）或项目外路径，就会在**已经读完文件之后**
    抛 `ValueError: ... is not in the subpath of ...` ⇒ 文档里的用法本身会崩。
    """
    try:
        return str(Path(p).resolve().relative_to(ROOT))
    except ValueError:
        return str(Path(p).resolve())


def reconcile(fills_path: Path, pos_path: Path, check_signals: bool = False) -> dict:
    rows = _read_fills(fills_path)
    file_pos = _read_positions(pos_path)
    derived, _, ledger_errors = replay_fills(rows)
    sec = _sectors()
    for lot in derived:
        lot["sector"] = sec.get(lot["code"], "")

    diffs = list(ledger_errors)
    if file_pos is None:
        if derived:
            diffs.append({"kind": "file_missing", "detail": "持仓文件不存在，但流水里有未平仓批次"})
        file_pos = []
    fmap = {str(p.get("code") or ""): p for p in file_pos}
    dmap = {str(p.get("code") or ""): p for p in derived}
    for c, lot in dmap.items():
        p = fmap.get(c)
        if p is None:
            diffs.append({"kind": "missing_in_file", "code": c, "name": lot.get("name"),
                          "detail": f"流水显示持有（{lot.get('entry_date')} @{lot.get('entry')}），"
                                    f"持仓文件里没有 ⇒ 卖出层不会判定它"})
            continue
        if not _cmp(p.get("shares"), lot.get("shares")):
            diffs.append({"kind": "shares", "code": c,
                          "detail": f"股数不一致：文件 {p.get('shares')} vs 流水 {lot.get('shares')}"})
        if not _cmp(p.get("entry"), lot.get("entry")):
            diffs.append({"kind": "entry_price", "code": c,
                          "detail": f"成本不一致：文件 {p.get('entry')} vs 流水 {lot.get('entry')}"})
        if str(p.get("entry_date") or "") != str(lot.get("entry_date") or ""):
            diffs.append({"kind": "entry_date", "code": c,
                          "detail": f"建仓日不一致：文件 {p.get('entry_date')} "
                                    f"vs 流水 {lot.get('entry_date')}（影响 T+1 判定）"})
    for c, p in fmap.items():
        if c not in dmap:
            diffs.append({"kind": "extra_in_file", "code": c,
                          "detail": "持仓文件里有、但流水里已无未平仓批次（多半是卖出了没记流水，"
                                    "或卖点判定后手工删了但没补卖出成交）"})

    status = "consistent"
    if not rows and not derived and not file_pos:
        status = "empty"
    elif not rows:
        status = "no_ledger" if file_pos else "empty"
    elif diffs:
        status = "mismatch"

    res = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "fills": {"file": _rel(fills_path), "n": len(rows)},
        "derived": derived,
        "file": file_pos,
        "diffs": diffs,
        "n_diff": len(diffs),
        "signals_unfilled": (signal_gaps(_trading_days(), rows) if check_signals else []),
        "note": ("持仓文件是**派生视图**：正确做法是先用 v7_fill.py 记成交，"
                 "再用 --fix 重建持仓；不要手工编辑持仓文件"),
    }
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="v7 持仓台账对账（流水 → 持仓）")
    ap.add_argument("--fills", default=str(FILLS))
    ap.add_argument("--positions", default=str(POS))
    ap.add_argument("--fix", action="store_true", help="用流水重建持仓文件")
    ap.add_argument("--check-signals", action="store_true", help="附带「有信号无成交」清单")
    ap.add_argument("--json", action="store_true", help="写报告并向终端输出 JSON")
    ap.add_argument("--out", default=str(OUT), help="对账报告位置，默认写 reports/v7_reconcile.json")
    a = ap.parse_args()

    if a.fix:
        Path(a.fills).parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(a.fills) + ".lock", timeout=15):
            return _run_cli(a)
    return _run_cli(a)


def _run_cli(a) -> int:
    res = reconcile(Path(a.fills), Path(a.positions), check_signals=a.check_signals)
    op = Path(a.out)
    op.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(op, res)

    # ★★ 2026-12-06 审计（A6）：`no_ledger`（有持仓、无流水）**禁止 --fix**。
    #   原实现把它和 mismatch 一样处理 ⇒ 用一份**空的**流水重建持仓，把仅存的持仓记录
    #   直接清空，并返回 0。这与本模块的核心不变量（「无流水 ≠ 无持仓」）正面冲突：
    #   流水文件丢失/改名/被清空时，一条 `--fix` 就能把唯一的事实源抹掉。
    #   现在：no_ledger 时拒绝重建持仓、退码 6，并提示先恢复流水或手工确认持仓。
    _fix_ok = res["status"] in ("mismatch", "consistent", "empty") and not any(
        d["kind"] == "invalid_fill" for d in res["diffs"])
    if a.fix and not _fix_ok:
        print(f"\n✗ 拒绝 --fix：status={res['status']}（流水缺失或有无效成交）。\n"
              f"  请先恢复 data/live/v7_fills.jsonl，或手工确认持仓后再对账。", file=sys.stderr)
    if a.fix and _fix_ok:
        data = {}
        p = Path(a.positions)
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8") or "{}") or {}
            except json.JSONDecodeError:
                data = {}
        data["positions"] = [{"code": x["code"], "name": x.get("name") or "",
                              "sector": x.get("sector") or "", "entry": x.get("entry"),
                              "entry_date": x.get("entry_date"), "shares": x.get("shares")}
                             for x in res["derived"]]
        data["updated_at"] = datetime.now().isoformat(timespec="seconds")
        data["source"] = "v7_reconcile.py（由 v7_fills.jsonl 重建）"
        p.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(p, data)
        res["fixed"] = True
        write_json_atomic(op, res)

    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        tag = {"consistent": "✓ 一致", "empty": "空（流水与持仓都为空）",
               "no_ledger": "⚠ 无成交流水（≠ 无持仓）", "mismatch": "✗ 不一致"}[res["status"]]
        print(f"=== v7 持仓对账 · {tag} ===")
        print(f"流水 {res['fills']['n']} 笔 → 推导未平仓 {len(res['derived'])} 只｜"
              f"持仓文件 {len(res['file'])} 只｜差异 {res['n_diff']} 条")
        for x in res["derived"]:
            print(f"  · 持有 {x['name'] or x['code']}（{x['code']}）{x['entry_date']} "
                  f"@{x['entry']} × {x['shares']}")
        for d in res["diffs"]:
            print(f"  ! [{d['kind']}] {d.get('code') or ''} {d['detail']}")
        for g in res["signals_unfilled"]:
            print(f"  ~ 信号未成交 {g['signal_day']} → {g['buy_day']} {g['name'] or g['code']}")
        if a.fix and _fix_ok:
            print(f"\n已用流水重建持仓文件 → {a.positions}")
        elif a.fix:
            print(f"\n✗ 未重建持仓（status={res['status']}），对账报告已写入 {op}")
    # ★ 审计（A6）：显式请求了 --fix 却被拒（no_ledger）必须退 6，
    #   不能返回 0 —— 否则自动化会以为「已经修好了」。
    if a.fix and not _fix_ok:
        return 6
    return 0 if (res["status"] != "mismatch" or a.fix) else 6


if __name__ == "__main__":
    raise SystemExit(main())
