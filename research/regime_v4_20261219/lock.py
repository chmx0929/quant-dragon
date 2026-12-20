"""在首次计算留出结果之前保存候选、敏感性范围、开发名次与版本。只允许校验已有文件。"""

from __future__ import annotations
import hashlib
import json
from datetime import datetime, timezone, timedelta
from copy import deepcopy
import pandas as pd
from .panel import HERE, ROOT, DATA, OUT, CACHE, SEALED, digest, cfg
from .families import shrink, pulse, overheat, active, runup, new_entry
from .refine import rule

CANDIDATES = [
    ("V4", "线上基准", "screen-0", "base"),
    ("VR", "缩量过滤和情绪延持", "pairs-589", "primary"),
    ("V", "只过滤缩量领涨", "pairs-10", "challenger"),
    ("R", "只延持情绪转强的突破", "pairs-34", "challenger"),
    ("VRH", "双规则加高板减半", "pairs-6983", "challenger"),
    ("VL", "缩量过滤加量能分位延持", "pairs-605", "challenger"),
    ("TOP", "开发期综合分最高的组合", "pairs-12037", "challenger"),
    ("X", "弱市放量增加稳健形态买点", "pairs-7", "challenger"),
    ("YR", "年初选择过滤和持有策略", "annual-11", "challenger"),
    ("ML", "逐月拟合个股岭回归并过滤后 30%", "learning-408", "challenger"),
    ("VOTE", "情绪三窗口投票", "pairs-591", "contrast"),
    ("LEVEL", "上证点位 3600", "screen-3693", "contrast"),
    ("TREND", "上证 240 日分位", "screen-9883", "contrast"),
    ("LIMIT", "涨停家数 10 日均值", "screen-27263", "contrast"),
    ("LIMITREL", "相对涨停热度", "screen-60087", "contrast"),
    ("BOARD", "最高连板 5 日均值", "screen-22236", "contrast"),
    ("BOARDREL", "相对最高板", "screen-62319", "contrast"),
    ("MATURE", "有报价历史的主板最高连板", "refine-201", "contrast"),
    ("RECENT", "前 12 次观察相对 120 次改善", "learning-2449", "contrast"),
]


def neighbors(code, s):
    """每次只改一个字段。邻域用于否证，不能从中挑出新方案冒充留出胜者。"""
    rows = {}

    def change(j, component, label):
        r = deepcopy(s)
        r["rules"][j] = component
        assert r != s
        rows[label] = r

    if code in ("V", "VR", "VRH", "VL"):
        for v in (0.85, 0.875, 0.925, 0.95):
            change(0, shrink(v), f"缩量系数{v}")
        for v in (2, 4, 5):
            change(0, shrink(short=v), f"成交短窗{v}")
        for v in (15, 25, 30):
            change(0, shrink(long=v), f"成交长窗{v}")
        change(0, shrink(unit="unit"), "按股均额")
    if code in ("R", "VR", "VRH"):
        for v in (5, 15, 20, 25):
            change(-1, pulse(v), f"情绪差{v}")
        for v in (5, 7):
            change(-1, pulse(wait=v), f"突破持有{v}")
        for v in (1, 2, 4, 5, 7):
            change(-1, pulse(lag=v), f"情绪回看{v}")
    if code in ("VRH", "TOP"):
        j, op = (1, "thin") if code == "VRH" else (0, "skip")
        for v in (10, 11, 13, 14):
            change(j, overheat(5, v, op), f"板高度{v}")
        for v in (3, 7, 10):
            change(j, overheat(v, 12, op), f"板天数{v}")
    if code == "TOP":
        for v in (10, 12, 18, 20):
            change(1, runup(v), f"股票涨幅{v}")
        for v in (20, 22, 28, 30):
            change(2, rule("hold", [8, 6], ["brok10", v, -1]), f"炸板数{v}")
        for v in (5, 15, 20):
            change(2, rule("hold", [8, 6], [f"brok{v}", 25, -1]), f"炸板天数{v}")
        for h in ([7, 6], [9, 6], [8, 5], [8, 7]):
            change(2, rule("hold", h, ["brok10", 25, -1]), f"持有{h}")
    if code == "VL":
        for v in (0.3, 0.4, 0.6, 0.7):
            change(1, active(cut=v), f"分位{v}")
        for v in (60, 120, 180):
            change(1, active(win=v), f"分位长窗{v}")
        for v in (10, 15):
            change(1, active(n=v), f"分位短窗{v}")
        for v in (5, 7):
            change(1, active(hold=v), f"突破持有{v}")
    if code == "X":
        for v in (1.0, 1.05, 1.15, 1.2):
            change(0, new_entry(11, v, key="vol10_1"), f"单日量比{v}")
        for v in (0.15, 0.2, 0.30, 0.35):
            change(0, new_entry(11, 1.1, v, key="vol10_1"), f"宽度{v}")
    if code == "YR":
        for k, settings in [
            ("strict", (False,)),
            ("scope", (0, 2)),
            ("min_gain", (0, 0.02, 0.03)),
        ]:
            for v in settings:
                rows[f"{k}={v}"] = {"switch": {**s["switch"], k: v}}
    if code == "ML":
        for v in (0.1, 0.2, 0.4, 0.5):
            change(0, rule("skip", 0, ["ridge_stock_252_1.0", v, -1]), f"过滤{v}")
        for k in (
            "ridge_stock_504_1.0",
            "ridge_stock_1008_1.0",
            "ridge_stock_252_0.1",
            "ridge_mix_252_1.0",
        ):
            change(0, rule("skip", 0, [k, 0.3, -1]), k)
    return rows


def source_hashes():
    hashes = {}
    for file in (
        "__init__",
        "panel",
        "inputs",
        "breadth",
        "engine",
        "policies",
        "development",
        "refine",
        "learning",
        "cross",
        "families",
        "switching",
        "census",
        "lock",
    ):
        p = HERE / f"{file}.py"
        hashes[file] = hashlib.sha256(
            p.read_text(encoding="utf-8").encode()
        ).hexdigest()
    for k in (
        "config/a21337.py",
        "online/a21337/model.py",
        "online/a21337/portfolio.py",
        "tests/release/simulation.py",
        "tests/release/reconcile.py",
    ):
        hashes[k] = hashlib.sha256(
            (ROOT / k).read_text(encoding="utf-8").encode()
        ).hexdigest()
    hashes["sse"] = digest(DATA / "benchmark/000001.SH.csv")
    hashes["plan"] = hashlib.sha256(
        (HERE / "PLAN.md").read_text(encoding="utf-8").encode()
    ).hexdigest()
    assert hashes["plan"] == SEALED
    return hashes


def propose():
    d = pd.read_csv(CACHE / "census.csv", float_precision="round_trip").set_index("id")
    rows = {}
    for code, name, entry, role in CANDIDATES:
        r = d.loc[entry]
        policy = json.loads(r.rule)
        rows[code] = dict(
            name=name,
            entry=entry,
            role=role,
            policy=policy,
            dev_nav_hash=r["hash"],
            rank=int(r.rank_dev),
            n=int(r.n),
            dev=round(r.dev, 10),
            logedge=round(r.logedge, 10),
            p60=r.p60,
            neighbors=neighbors(code, policy),
        )
    assert rows["TOP"]["rank"] == 1
    assert rows["VR"]["policy"] == dict(rules=[shrink(), pulse()])
    assert rows["VRH"]["policy"] == dict(rules=[shrink(), overheat(op="thin"), pulse()])
    assert rows["X"]["policy"] == dict(rules=[new_entry(11, 1.1, key="vol10_1")])
    return dict(
        fingerprint=cfg.FINGERPRINT,
        rows=len(d),
        distinct=d["hash"].nunique(),
        periods=dict(
            development=[20170103, 20231229],
            hold=[20240101, 20261204],
            direct=[20250116, 20261204],
            early=[20110101, 20161230],
        ),
        primary="VR",
        candidates=rows,
        sources=source_hashes(),
        assessment=[
            "开发期选两条低复杂度规则构成主候选，两估价逐年均有正收益差。其他候选用于竞争或拆分。对照与参数敏感性不参加优选。",
            "先以 2024 年起空仓比较两套估计的收益、胜率和回撤综合分，同时关注 2025 年起直接竞价子样本、跨年、年度贡献、漏单、晚卖、整手和相邻参数。同一历史的重叠窗口不重复计票。",
            "留出综合分与直接证据子段均有改善，并且不是单笔、单年或孤立参数驱动时优先纸面跟踪。统计与交易证据不足时保留基准。不得追调参数或自动上线。",
        ],
    )


def read_lock():
    path = OUT / "locked.json"
    proof = (OUT / "locked.sha256").read_text(encoding="utf-8").strip()
    assert (
        hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest() == proof
    )
    content = json.loads(path.read_bytes())
    current = source_hashes()
    if current != content["sources"]:
        # 修复统计模块导入和不足一年的样本前缀。按行还原并验证各个锁定原件。
        patch = json.loads((OUT / "maintenance.json").read_bytes())
        assert patch["locked"] == proof
        assert set(patch["changes"]) == {"census", "lock", "learning"}
        for name, change in patch["changes"].items():
            assert current[name] == change["after"]
            text = (HERE / f"{name}.py").read_text(encoding="utf-8")
            assert text.count(change["replacement"]) == 1
            original = text.replace(change["replacement"], change["before"])
            current[name] = hashlib.sha256(original.encode()).hexdigest()
    assert current == content["sources"]
    return content


def main():
    data = propose()
    path = OUT / "locked.json"
    if path.exists():
        old = read_lock()
        old.pop("recorded")
        # 代码逐项核验已在 read_lock 中完成，候选、参数、开发摘要仍须逐字一致。
        data["sources"] = old["sources"]
        assert data == old
    else:
        data["recorded"] = datetime.now(timezone(timedelta(hours=8))).isoformat(
            timespec="seconds"
        )
        with path.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        with (OUT / "locked.sha256").open("x", encoding="utf-8", newline="\n") as f:
            f.write(digest(path) + "\n")
    r = read_lock()
    print(
        r["recorded"],
        r["primary"],
        len(r["candidates"]),
        sum(len(c["neighbors"]) for c in r["candidates"].values()),
        digest(path),
    )


if __name__ == "__main__":
    main()
