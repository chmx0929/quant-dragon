#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 持仓台账对账：**从成交流水推导持仓**，再与 `v7_positions.json` 比对。

为什么需要它（2026-12-05，D5）
------------------------------
卖出层（`exit_v7` / `check_sell_v7`）的**唯一输入**是 `data/live/v7_positions.json`，
而这个文件此前**只能手工维护**：
  · 2026-12-01 实际买过恒铭达（002947），文件却是空的 ⇒ 12-04 的卖点判定**没有对象可判**，
    那天「今日无卖点」的推送是**假的**（不是没触发，是根本没人被判定）；
  · 而 `quant_v7 run` 遇到空台账只打印一句「无持仓记录」，**不阻断、不退码**，
    于是一个「零持仓」的假象可以连续多日成立而没有任何告警。
  · 同期另一条线 `v7_fill.py` 已经在记真实成交（`v7_fills.jsonl`，append-only），
    但它「顺手同步持仓」是**可选动作**（`--no-sync` 就不同步），且与持仓文件**从未对账**。

本脚本把「成交流水」当唯一事实源，持仓文件当**派生视图**：
    持仓 = 未平仓的买入批次（FIFO 配对；已全部卖出的批次自然消失）

用法
----
    python scripts/v7_reconcile.py                # 只对账，不改文件（退出码 6 = 不一致）
    python scripts/v7_reconcile.py --fix          # 用流水重建 v7_positions.json
                                                  # ★ 无流水（no_ledger）时**拒绝**：见下
    python scripts/v7_reconcile.py --json         # 机读（quant_v7 用这个）
    python scripts/v7_reconcile.py --check-signals   # 附带「有信号但无成交」清单（仅提示）

输出
----
    reports/v7_reconcile.json   {status, derived, file, diffs, signals_unfilled, ...}
    status ∈ consistent | mismatch | empty | no_ledger
      consistent  两边一致（含「都没持仓」）
      mismatch    有差异（漏登记 / 多登记 / 成本或日期不符）——**这才是会害死卖出层的那种**
      empty       流水与持仓都为空（合法，但推送里仍要显式说明）
      no_ledger   成交流水文件不存在 ⇒ 无法推导（不等于「无持仓」！）

退出码
------
    0 一致 / 已修复；2 文件损坏；6 不一致（且未 --fix）或 `--fix` 因无流水被拒

★ `--fix` 的边界（2026-12-06 审计 A6）
    `no_ledger`（有持仓、无流水）**不允许重建**：那会用一份空流水把仅存的持仓记录清空。
    此时拒绝写入、退码 6，并提示先恢复流水或人工确认。
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from filelock import FileLock
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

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


def replay_fills(rows: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """按成交日期和流水顺序回放。卖出仅消耗上一交易日及更早的 FIFO 批次。"""
    lots = defaultdict(list)
    cycles, closed, errors = {}, [], []
    ordered = sorted(rows, key=lambda r: (str(r.get("date") or ""), str(r.get("ts") or ""))
                     if isinstance(r, dict) else ("", ""))
    for r in ordered:
        try:
            code, date = str(r["code"]), str(r["date"])
            qty, price = int(r["shares"]), float(r["price"])
            if not code or not r.get("side") or float(r["shares"]) != qty:
                raise ValueError
            if datetime.strptime(date, "%Y%m%d").strftime("%Y%m%d") != date:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            errors.append({"kind": "invalid_fill", "detail": "成交记录的证券、日期、方向、股数或价格无效"})
            continue
        if qty <= 0 or not (0 < price < float("inf")):
            errors.append({"kind": "invalid_fill", "code": code, "detail": f"{date} 成交数量或价格无效"})
            continue
        if r["side"] == "buy":
            lots[code].append({"entry_date": date, "entry": price, "shares": qty})
            cycle = cycles.setdefault(code, {"code": code, "name": r.get("name") or "",
                                             "entry_date": date, "shares": 0, "cost": 0., "proceeds": 0.})
            cycle["shares"] += qty
            cycle["cost"] += qty * price
            continue
        available = sum(lot["shares"] for lot in lots[code] if lot["entry_date"] < date)
        if r["side"] != "sell" or qty > available:
            errors.append({"kind": "invalid_fill", "code": code,
                           "detail": f"{date} 申报卖出 {qty} 股，流水中 T+1 可卖 {available} 股"})
            continue
        remain = qty
        while remain:
            lot = lots[code][0]
            take = min(remain, lot["shares"])
            lot["shares"] -= take
            remain -= take
            if not lot["shares"]:
                lots[code].pop(0)
        cycle = cycles[code]
        cycle["proceeds"] += qty * price
        if not lots[code]:
            avg_in = cycle["cost"] / cycle["shares"]
            avg_out = cycle["proceeds"] / cycle["shares"]
            closed.append({**cycle, "exit_date": date, "entry": avg_in, "exit": avg_out,
                           "reason": r.get("reason"), "note": r.get("note") or "",
                           "ret_pct": (avg_out / avg_in - 1) * 100})
            del cycles[code]
    positions = []
    for code in sorted(cycles):
        remaining = lots[code]
        qty = sum(lot["shares"] for lot in remaining)
        positions.append({"code": code, "name": cycles[code]["name"],
                          "entry_date": remaining[0]["entry_date"], "shares": qty,
                          "entry": sum(lot["shares"] * lot["entry"] for lot in remaining) / qty})
    return positions, closed, errors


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

    合法未成交的原因很多：竞价走强放弃（D1）、次日开盘 ≥ 信号日收盘×1.095（放弃线）、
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
        if not cands or r.get("sent_blocked") or (r.get("entry_plan") or {}).get("mode") in ("full", "unverified"):
            continue
        d0 = str(r.get("date") or "")
        i = idx.get(d0)
        if i is None or i + 1 >= len(days):
            continue        # 信号日之后还没有数据 ⇒ 未到期，不算差异
        bd = days[i + 1]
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
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=str(OUT))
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
    #   现在：no_ledger 时拒绝写入、退码 6，并提示先恢复流水或手工确认持仓。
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
            print(f"\n✗ 未写入任何文件（status={res['status']}）—— 持仓文件保持原样")
    # ★ 审计（A6）：显式请求了 --fix 却被拒（no_ledger）必须退 6，
    #   不能返回 0 —— 否则自动化会以为「已经修好了」。
    if a.fix and not _fix_ok:
        return 6
    return 0 if (res["status"] != "mismatch" or a.fix) else 6


if __name__ == "__main__":
    raise SystemExit(main())
