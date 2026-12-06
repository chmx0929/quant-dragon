"""预登记的时间嵌套检验。register → select → test，各阶段独立落盘。"""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import itertools
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from research.rebuild.v7_frontier import CONTROL, GROUPS, OUT, name_of, overrides  # noqa: E402

BASE = name_of(CONTROL)
PERIODS = ("train", "2025")
FIELDS = ("net", "win", "dd", "n")
REG = OUT / "nested_registration.json"
LOCK = OUT / "nested_selection.json"
TEST = OUT / "nested_test.json"
RESULTS = OUT / "results.json"
RULE = {
    "version": 1,
    "universe": "同一冻结的11×11×11个策略，包括生产基准",
    "selection_periods": {"train": ["20220104", "20241231"], "2025": ["20250101", "20251231"]},
    "selection_fields": list(FIELDS),
    "eligibility_each_period": "净收益和扣费平仓胜率各不低于基准，日度净回撤不高于基准，平仓数至少为同期基准的2/3向上取整",
    "ranking": ["两段净收益增量百分点的较小者降序", "两段胜率增量百分点的较小者降序",
                "相较基准变更的参数个数升序", "策略全名升序"],
    "final_test": "只对已锁定组合和基准展开2026年。收益及胜率均不低于基准，回撤不增，且收益或胜率至少一项严格更高。"
                  "2026年平仓数仅报告。保留原选，无回头替换。",
    "metrics": "沿用正式结果文件的净收益、扣费平仓胜率、日度净最大回撤、按卖出日归属的平仓数；比较文件公布的精度",
}


def read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def names_and_changes():
    return {name_of(key): overrides(key) for key in itertools.product(*GROUPS)}


def publish_once(path, payload):
    """同一目录内硬链接一次性发布，避免覆盖既有预登记或锁定结果。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)
        tmp = Path(f.name)
    try:
        os.link(tmp, path)
    except FileExistsError:
        old = read(path)
        if any(v != old.get(k) for k, v in payload.items() if k != "timestamp_utc"):
            raise RuntimeError(f"已有不同的冻结产物 {path}")
    finally:
        tmp.unlink(missing_ok=True)


def registration():
    names = names_and_changes()
    if len(names) != 1331 or BASE not in names:
        raise ValueError("预登记只允许原1331个组合")
    digest = hashlib.sha256(json.dumps(names, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"rules": RULE, "baseline": BASE, "n_strategies": len(names), "parameter_grid_sha256": digest}


def stage_metrics(all_rows, names, periods):
    # 进入排序或检验的字段严格白名单，不向两个阶段暴露其余时段与全期指标。
    return {s: {p: {f: all_rows[s][p][f] for f in FIELDS} for p in periods} for s in names}


def num(value):
    return Decimal(str(value))


def select(table, changes):
    base = table[BASE]
    minimum = {p: (2*base[p]["n"]+2)//3 for p in PERIODS}
    rankings = {}
    for name, rows in table.items():
        if any(rows[p]["win"] is None or rows[p]["net"] < base[p]["net"] or rows[p]["win"] < base[p]["win"]
               or rows[p]["dd"] > base[p]["dd"] or rows[p]["n"] < minimum[p] for p in PERIODS):
            continue
        net = min(num(rows[p]["net"]) - num(base[p]["net"]) for p in PERIODS)
        win = min(num(rows[p]["win"]) - num(base[p]["win"]) for p in PERIODS)
        rankings[name] = (-net, -win, len(changes[name]), name)
    if BASE not in rankings:
        raise ValueError("基准未通过自己的入围条件")
    winner = min(rankings, key=rankings.get)
    return {"winner": winner, "overrides": changes[winner], "eligible": len(rankings),
            "minimum_closed": minimum, "min_net_edge_pp": float(-rankings[winner][0]),
            "min_win_edge_pp": float(-rankings[winner][1]), "baseline_results": base, "winner_results": table[winner]}


def test(w, b):
    checks = {"net_at_least_base": w["net"]>=b["net"], "win_at_least_base": w["win"] is not None and w["win"]>=b["win"],
              "drawdown_at_most_base": w["dd"]<=b["dd"],
              "strict_net_or_win_edge": w["net"]>b["net"] or (w["win"] is not None and w["win"]>b["win"])}
    return {"passed": all(checks.values()), "checks": checks, "winner_2026": w, "baseline_2026": b}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("register", "select", "test"))
    stage = parser.parse_args().stage
    current = registration()
    if stage == "register":
        publish_once(REG, {**current, "timestamp_utc": datetime.now(timezone.utc).isoformat()})
        print(REG)
        return
    registered = read(REG)
    if any(registered.get(k) != v for k,v in current.items()):
        raise ValueError("预登记规则或参数网格已经改变")
    # 锁定建立之后才允许 test 打开全结果文件。
    locked = read(LOCK) if stage == "test" else None
    if locked is not None and locked["registration_sha256"] != sha256(REG):
        raise ValueError("选定组合与预登记不符")
    data = read(RESULTS)["results"]
    changes = names_and_changes()
    if set(data) != set(changes):
        raise ValueError("整表必须恰含预登记的1331个组合")
    if stage == "select":
        narrow = stage_metrics(data, changes, PERIODS)
        selection_hash = hashlib.sha256(json.dumps(narrow, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        payload = {**select(narrow, changes), "selection_data_sha256": selection_hash, "registration_sha256": sha256(REG)}
        publish_once(LOCK, {**payload, "timestamp_utc": datetime.now(timezone.utc).isoformat()})
        print(read(LOCK)["winner"])
    else:
        winner = locked["winner"]
        rows = stage_metrics(data, [BASE, winner], ["2026"])
        final = {**test(rows[winner]["2026"], rows[BASE]["2026"]), "winner": winner, "lock_sha256": sha256(LOCK),
                 "source_results_sha256": sha256(RESULTS)}
        publish_once(TEST, {**final, "timestamp_utc": datetime.now(timezone.utc).isoformat()})
        print(winner, read(TEST)["passed"])


if __name__ == "__main__":
    main()
