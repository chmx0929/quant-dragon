"""将本轮 30 个 P01 交叉表与独立选股原始网格转成按需加载的离线参数包。"""

from __future__ import annotations

from functools import partial
import numpy as np
import pandas as pd

from .model import ROOT, digest, load_json
from .role_lab import LAB, MIX, NAMES

BASE = "research/concept_roles/rotation"
SHARED = ["research/dashboard/role_packs.py", BASE + "/rules.py"]
FIELDS = (("closed", "已结"), ("win", "胜率%"), ("total", "累计%"), ("dd", "回撤%"))
MODES = {"standard": "P01 标准门", "no_concept": "去概念门", "market": "主板替代分类"}


def parameter_labels(frame, keys, choices):
    """类别保存实际参数。不得把行号或基点编号错误显示成收益。"""
    for (col, name), options in zip(keys.items(), choices, strict=True):
        v = frame[col].to_numpy()
        if options is None:
            yield name, pd.Categorical(v)
        else:
            if np.any((v < 0) | (v >= len(options)) | (v != v.astype(int))):
                raise ValueError(f"超界参数 {col}")
            yield (
                name,
                pd.Categorical.from_codes(v.astype(int), categories=list(options)),
            )


def entries(data):
    from research.p01.roles import labels

    index = load_json(MIX + "/grid.json")
    portions = []
    seen = set()
    cols = ["pool", "buy", "sell"]
    stages = {
        "full": "全期",
        "train": "开发",
        "screen": "2025",
        "review": "2026",
        "short": "47 日",
        "stress": "双倍滑点",
    }
    metrics = [stage + "_" + k for stage in stages for k, _ in FIELDS]
    for part in index["files"]:
        item = MIX + "/" + part["file"]
        sig = (part["mode"], part["source"], part["lag"], part["age"])
        if sig in seen or item not in data or digest(item) != part["sha256"]:
            raise ValueError("P01 角色网格文件重复、缺失或变更")
        seen.add(sig)
        z = pd.read_parquet(ROOT / item, columns=[*cols, *metrics, "full_drop3"])
        if len(z) != part["n"] or z.duplicated(cols).any():
            raise ValueError("P01 角色网格行数或参数重复异常")
        z["scope"] = MODES[sig[0]]
        z["source"] = NAMES[sig[1]]
        z["age"] = f"{sig[2]}–{sig[3]}"
        portions.append(z)
    all_rows = pd.concat(portions, ignore_index=True)
    if len(seen) != 30 or len(all_rows) != index["n"] or index["n"] != 571_200:
        raise ValueError("联动试验缺失口径")
    for c, label in [("scope", "底表"), ("source", "角色库"), ("age", "距确认交易日")]:
        yield label, pd.Categorical(all_rows[c])
    yield from parameter_labels(
        all_rows,
        dict(pool="候选", buy="买点", sell="卖点"),
        [
            [f"{i} {v}" for i, v in enumerate(items)]
            for items in (labels.POOLS, labels.BUYS, labels.SELLS)
        ],
    )
    for stage, name in stages.items():
        for code, label in FIELDS:
            v = all_rows[f"{stage}_{code}"].to_numpy()
            if code == "win":
                v = np.where(all_rows[f"{stage}_closed"] > 0, v, np.nan)
            yield name + label, v if code == "closed" else 100.0 * v
    yield "全期剔除最佳三笔%", 100.0 * all_rows.full_drop3.to_numpy()


def overview(files, *, key):
    from research.concept_roles.rotation import rules

    f = load_json(LAB + "/history/nominees.json")["nominees"][key]
    z = pd.read_parquet(ROOT / files[0])
    raw = pd.read_parquet(ROOT / files[1], columns=list(rules.AXES))
    if len(z) != 2_058_000 or not np.array_equal(np.arange(len(raw)), z.row.to_numpy()):
        raise ValueError("角色全期网格的结构与回放错位")
    if raw.iloc[f["row"]].to_dict() != f["rule"]:
        raise ValueError("选出的示例与原网格编号不一致")
    yield "标记", pd.Categorical(np.where(z.row == f["row"], "事后示例", "其他"))
    yield from parameter_labels(raw, rules.LABEL, rules.APPLY)
    for src, name in NAMES.items():
        n = z[src + "_n"].to_numpy()
        yield name + "已结", n
        for code, label in (
            ("win", "胜率%"),
            ("total", "累计%"),
            ("dd", "回撤%"),
            ("last", "2026 重启%"),
        ):
            vals = 100.0 * z[src + "_" + code].to_numpy(dtype=float)
            yield name + label, np.where(n > 0, vals, np.nan) if code == "win" else vals
    yield "两库较少盈利年数", z.good
    yield "两库最差重启年度%", z.worst.to_numpy(float) * 100
    yield "原始行号", z.row


def detail(files):
    from research.concept_roles.rotation import rules

    sel = pd.read_parquet(ROOT / files[0])
    meta = load_json(LAB + "/frozen.json")
    selected = np.arange(len(sel)) == meta["row"]
    if (
        len(sel) != 403200
        or sel.qualified.sum() != meta["pass_count"]
        or sel.loc[selected, "place"].item() != 1
        or sel.loc[selected, list(rules.AXES)].iloc[0].to_dict() != meta["rule"]
    ):
        raise ValueError("独立复核的冻结行不一致")
    yield (
        "开发和筛选",
        pd.Categorical(
            np.where(
                selected, "冻结项", np.where(sel.qualified, "达到前段门槛", "未通过")
            )
        ),
    )
    yield from parameter_labels(sel, rules.LABEL, rules.APPLY)
    for period, path in zip(["开发", "2025"], files[1:3], strict=True):
        df = pd.read_parquet(ROOT / path)
        if not df[list(rules.AXES)].equals(sel[list(rules.AXES)]):
            raise ValueError("开发与筛选的坐标错位")
        for src, field in NAMES.items():
            prefix = period + field
            n = df[src + "_closed"].to_numpy(float)
            yields = df[src + "_wins"].to_numpy(float)
            yield prefix + "已结", n
            yield (
                prefix + "胜率%",
                np.divide(100 * yields, n, out=np.full(n.shape, np.nan), where=n > 0),
            )
            yield prefix + "累计%", 100 * df[src + "_total"].to_numpy(float)
            yield prefix + "回撤%", 100 * df[src + "_dd"].to_numpy(float)
    yield "选择顺序", sel.place
    yield "原始行号", np.arange(len(sel))


def specifications():
    if not (ROOT / MIX / "grid.json").is_file():
        return {}
    sources = [MIX + "/" + v["file"] for v in load_json(MIX + "/grid.json")["files"]]
    result = {
        "role-combos": (
            "p01",
            "角色联动 · 全部底表和买卖组合",
            [
                MIX + "/grid.json",
                *sources,
                *SHARED,
                "research/p01/roles/policy.py",
                "research/p01/roles/labels.py",
            ],
            "三种底表、两库、五个身份窗口。买点 25 的涨幅下界仍为 6%，事后 5.5% 另见局部表。分段空仓重启，均为净值回放。编号与查询命令一致。",
            entries,
        ),
        "role-selection": (
            "core",
            "独立角色 · 第 6 项开发与筛选",
            [
                LAB + "/" + v
                for v in (
                    "selection.parquet",
                    "detail_train.parquet",
                    "detail_screen.parquet",
                    "frozen.json",
                )
            ]
            + SHARED,
            "只列 2022–2024 开发和 2025 筛选。前段 561 组达到两库门槛，冻结一组，后续 2026 复核失败。",
            detail,
        ),
    }
    for name, label in (("base", "基础"), ("safety", "风险过滤")):
        result["role-history-" + name] = (
            "core",
            "独立角色 · 全期" + label + "网格",
            [
                LAB + "/history/" + name + "_ratings.parquet",
                LAB + "/coarse_train.parquet",
                LAB + "/history/nominees.json",
                *SHARED,
            ],
            (
                "附加原价、跌停次数和一字跌停过滤。"
                if name == "safety"
                else "原始结构，不加困境条件。"
            )
            + "两库各 2,058,000 组，按参数并排。全期与 2026 重启分列，均含往返 0.36908%。结果和示例均为事后探索。",
            partial(overview, key=name),
        )
    return result
