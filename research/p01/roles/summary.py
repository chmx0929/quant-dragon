"""从已完成的原始账户提取同起止、同费用的对照及逐段表现。不会再按全期收益选参。"""

from __future__ import annotations

import argparse
import json
import hashlib
from pathlib import Path
import pandas as pd
import numpy as np

from config import v7
from research.concept_roles.rotation.common import START, END, COST, OUT, digest, read
from . import study, labels
from .capture import DEST

# 字典键仅表示文件目录，相同文本的多个版本必须明示关联口径。
FILES = {
    "p": OUT / "p01/comparison.csv",
    "i": OUT / "diagnostics/metrics.csv",
    "j": DEST / "accounts.csv",
    "f": DEST / "frontier/accounts.csv",
    "a": DEST / "allocation/slices.csv",
    "r": DEST / "replacement/reconstructed/accounts.csv",
    "s": DEST / "replacement/followup/slices.csv",
    "c": DEST / "conditioned/evidence/accounts.csv",
    "o": DEST / "conditioned/original/accounts.csv",
}
TITLE = {
    "case": "账户",
    "name": "方案",
    "basis": "规则性质",
    "slice": "口径",
    "start": "开始",
    "end": "结束",
    "sessions": "交易日数",
    "cost": "往返成本%",
    "closed": "平仓",
    "wins": "盈利",
    "win": "净胜率%",
    "total": "累计净收益%",
    "dd": "最大回撤%",
    "cagr": "年化%",
    "mean": "笔均净收益%",
    "median": "笔收益中位数%",
    "hold": "平均持有交易日",
    "exposure": "平均仓位%",
    "missed": "受阻未买",
    "delayed": "受阻卖单累计单日数",
    "open_end": "期末持仓数",
    "peak": "回撤峰日",
    "trough": "回撤谷日",
    "origin": "明细来源",
}
PERIODS = {
    "full": "全期连续",
    "recent47": "最后47日连续",
    "reset-short": "最后47日重启",
    "reset-review": "2026空仓重启",
    "double": "双倍滑点",
    "early": "2022至2024连续",
    "late": "2025起连续",
    **{str(y): str(y) + "年连续" for y in range(2022, 2027)},
}
GRID = OUT / "同期同费对照.csv"
SLICES = OUT / "分段与压力.csv"
LOCK = OUT / "outputs.json"


def subjects():
    yield "p", "standard", "P01 标准", "同费基线"
    yield "p", "standard.rotate", "P01 同开盘换仓", "理想化撮合"
    for kind, title in (
        ("priority", "核心优先"),
        ("require", "仅限核心"),
        ("exclude", "排除核心"),
    ):
        yield (
            "p",
            f"standard.peer.{kind}.all.1-120",
            title,
            "第7项未通过" if kind == "priority" else "池对照",
        )
    for src in ("peer", "theme"):
        suffix = "价格联动" if src == "peer" else "主题代理"
        for pool, name in ((0, "避跟随弱"), (12, "同群强优先并避跟随弱")):
            for s, method in (
                (0, "原卖点"),
                (8, "原卖点加跟随弱"),
                (39, "仅回撤与到期"),
                (19, "跟随弱替代"),
            ):
                yield (
                    "o",
                    f"orig-{src}-{pool}-4-{s}",
                    f"原涨幅与开盘条件 · {name} · {method} · {suffix}",
                    "原价格条件联动",
                )
        for n, title in (
            ("locked", "独立冻结"),
            ("coverage", "独立覆盖"),
            ("base", "独立十日行情"),
            ("safety", "独立混合回稳"),
        ):
            yield (
                "i",
                f"{n}-{src}",
                f"{title} · {suffix}",
                "第6项未通过" if n == "locked" else "事后探索",
            )
        for ident in (
            (9, 8, 19),
            (9, 0, 0),
            (0, 7, 0),
            (0, 0, 19),
            *((0, 0, k) for k in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 16)),
        ):
            p, b, s = ident
            if ident == (9, 8, 19):
                title = "前段选定联动"
            else:
                title = (
                    labels.POOLS[p] if p else labels.BUYS[b] if b else labels.SELLS[s]
                )
            yield "j", f"standard-{src}-{p}-{b}-{s}", f"{title} · {suffix}", "补充探索"
        for low, sells in (
            (550, [0, 1, 2, 3, 6, 7, 8, 19, 39]),
            (600, [0, 19, 39]),
            (500, [19]),
            (650, [19]),
        ):
            for s in sells:
                if src == "theme" and s in (0, 39):
                    continue
                name = {
                    0: "原卖点",
                    8: "原卖点加跟随弱",
                    19: "跟随弱替代",
                    39: "仅回撤与到期",
                }.get(s, labels.SELLS[s])
                label = "无联动" if s in (0, 39) else suffix
                yield (
                    "f",
                    f"lower-{src}-{low}-{s}",
                    f"{low / 100:g}% 突破上限9.5% 开盘<3% · {name} · {label}",
                    "事后探索",
                )
        for pool, gate, name in (
            (0, 4, "避跟随弱"),
            (12, 0, "同群强优先"),
            (12, 4, "同群强优先并避跟随弱"),
        ):
            for s, method in [(0, "原卖点"), (19, "跟随弱替代")]:
                for slots in (1, 3):
                    yield (
                        "c",
                        f"cond-{src}-{pool}-{gate}-{s}-{slots}",
                        f"{slots} 仓 5.5% · {name} · {method} · {suffix}",
                        "事后附加条件",
                    )
        for n, r in ((1, 60), (2, 100), (3, 100), (5, 100)):
            for k, name in (
                ("p01", "原 P01 条件"),
                ("entry", "只改买点"),
                ("linked", "5.5% 联动"),
            ):
                if src == "theme" and k != "linked":
                    continue
                label = suffix if k == "linked" else "无联动"
                yield (
                    "a",
                    f"{k}-{src}-{n}-{r}-flat-0-0",
                    f"{n} 仓 {r}% · {name} · {label}",
                    "分仓对照",
                )
        for n in (1, 3):
            for k, name in (
                ("entry", "原卖点"),
                ("linked", "跟随弱替代"),
                ("strict", "6% 跟随弱替代"),
            ):
                yield (
                    "s",
                    f"{k}-{src}-{n}-100-open",
                    f"{n} 仓同群涨1% · {name} · {suffix}",
                    "替换概念",
                )
        for gate, title in (
            ("profile", "完整重建"),
            ("trend", "无上证联动"),
            ("profile_core", "完整重建且限核心"),
        ):
            for sell, name in (
                ("weak", "跟随弱"),
                ("original", "原个股退出"),
                ("ma", "同群均线"),
            ):
                yield (
                    "r",
                    f"unclassified-{src}-550-300-{gate}-p01-{sell}",
                    f"{title} · {name} · {suffix}",
                    "替换行业与概念",
                )


def validate_windows(frame):
    """核对所有账户的分段、平仓胜率、费用与收益单位。重启和连续口径不得漏列。"""
    group = frame.groupby("slice")
    if (
        set(group.groups) != set(PERIODS)
        or (group[["start", "end", "sessions", "cost"]].nunique(dropna=False) != 1)
        .any()
        .any()
    ):
        raise ValueError("不同账户间分段日期、费用不一致")
    for key, sample in group:
        fee = (COST + (0.003 if key == "double" else 0.0)) * 100
        if not np.allclose(sample.cost, fee, atol=1e-8, rtol=0):
            raise ValueError("分段费用有误 " + key)
    n, wins = frame.closed, frame.wins
    values = frame[
        ["start", "end", "sessions", "closed", "wins", "total", "dd"]
    ].to_numpy(float)
    if (
        not np.isfinite(values).all()
        or not (
            (n >= 0) & (wins >= 0) & (wins <= n) & (n % 1 == 0) & (wins % 1 == 0)
        ).all()
        or not np.allclose(
            frame.win, 100 * wins / n.where(n > 0), atol=1e-7, rtol=0, equal_nan=True
        )
        or not frame.dd.between(0, 100 + 1e-8).all()
        or not ((frame.start <= frame.end) & (frame.sessions >= 1)).all()
    ):
        raise ValueError("平仓数、胜率、窗口或回撤范围错误")
    compare = group[["start", "end", "sessions"]].first()
    for a, b in [
        ("recent47", "reset-short"),
        ("2026", "reset-review"),
        ("full", "double"),
    ]:
        if not compare.loc[a].equals(compare.loc[b]):
            raise ValueError("相同交易窗口的对照错位")
    if compare.loc["recent47", "sessions"] != 47:
        raise ValueError("最近 47 日长度不符")


def joined():
    cache = {k: pd.read_csv(path) for k, path in FILES.items()}
    out = []
    for k, name, title, basis in subjects():
        t = cache[k]
        rows = t[t.case == name].copy()
        rows["slice"] = rows["slice"].replace({"reset47": "reset-short"})
        block = rows[rows.slice.isin(PERIODS)].copy()
        if sum(block.slice == "full") != 1 or block.slice.duplicated().any():
            raise ValueError("账户缺失或重复 " + name)
        if set(block.slice) != set(PERIODS):
            raise ValueError("账户缺少重启或分段数据 " + name)
        block["name"] = title
        block["basis"] = basis
        block["origin"] = FILES[k].relative_to(OUT).as_posix()
        out.append(block)
    frame = pd.concat(out, ignore_index=True)
    full = frame[frame.slice == "full"]
    if (
        full.case.duplicated().any()
        or not (
            (full.start == int(START))
            & (full.end == int(END))
            & (full.sessions == 1192)
            & np.isclose(full.cost, COST * 100, rtol=0, atol=1e-9)
        ).all()
    ):
        raise ValueError("日期、唯一性或成本不一致")
    validate_windows(frame)
    return frame[list(TITLE)]


def export():
    df = joined()
    for part, path in ((df[df.slice == "full"], GRID), (df, SLICES)):
        piece = part.assign(slice=part.slice.map(PERIODS)).rename(columns=TITLE)
        piece.to_csv(path, index=False, encoding="utf-8-sig", float_format="%.7f")
        print(path.name, len(piece))


def source_files():
    from . import capture
    from research.concept_roles.rotation import common

    root = common.ROOT
    sources = [
        *Path(capture.__file__).parent.glob("*.py"),
        *Path(common.__file__).parent.glob("*.py"),
        Path(capture.__file__).with_name("CONDITIONAL.md"),
        root / "research/concept_roles/intraday/backtest_minute_v7.py",
        root / "research/concept_roles/intraday/core_pool_methods.py",
        root / "research/theme_intraday/scripts/build_core_history_full.py",
        *(
            root / "research/theme_intraday" / name
            for name in (
                "library_filter.py",
                "core_filter.py",
                "role_rules.py",
                "library_table.py",
            )
        ),
        root / "research/rebuild/topdown_v9.py",
    ]
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(
            p.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for p in sorted(sources)
    }


def check_conditioned():
    """核对原 P01 价格边界及两个附加方案的内核、截断样本与逐笔净结果。"""
    folder = DEST / "conditioned"
    evidence = folder / "evidence"
    state = read(folder / "checks.json")
    proof = read(evidence / "checks.json")
    if (
        state["protocol"] != digest(Path(__file__).with_name("CONDITIONAL.md"))
        or len(state["cases"]) != 2
        or not proof["verified"]
        or state["counts"]["both"] != 0
    ):
        raise ValueError("附加交叉设计或复核状态不一致")
    for source in ("peer", "theme"):
        stats = state["cases"][source]
        if (
            stats["n"] != 14784
            or stats["truncated"] <= 0
            or stats["ledgers"] <= 0
            or not max(stats["ledger_error"], stats["max_error"]) < 1e-7
        ):
            raise ValueError("交叉表未通过复核 " + source)
    for name, n in proof["rows"].items():
        if len(pd.read_csv(evidence / (name + ".csv"))) != n:
            raise ValueError("附加证据行数不符 " + name)
    scores = pd.read_csv(evidence / "accounts.csv").set_index(["case", "slice"])
    raw_scores = pd.read_csv(folder / "original/accounts.csv").set_index(
        ["case", "slice"]
    )
    original = read(folder / "original/checks.json")
    if not original["verified"] or len(raw_scores) != original["rows"]["accounts"]:
        raise ValueError("保留 P01 价格条件的复核不完整")
    for name in ("trades", "days", "paired"):
        path = folder / "original/evidence" / (name + ".csv")
        if len(pd.read_csv(path)) != original["rows"][name]:
            raise ValueError("保留 P01 价格条件的证据错误 " + name)
    switches = pd.read_csv(evidence / "switches.csv")
    effects = pd.read_csv(evidence / "effects.csv")
    for source in ("peer", "theme"):
        table = switches.loc[switches.source == source].set_index("mask")
        if sorted(table.index) != list(range(128)):
            raise ValueError("开关对照不完整")
        for pool, n in ((0, 6), (12, 7)):
            base, target = table.loc[0], table.loc[2**n - 1]
            z = effects[(effects.source == source) & (effects.pool == pool)]
            gain = np.log((100 + target.total) / (100 + base.total))
            if not (
                len(z) == z.factor.nunique() == n
                and np.allclose(
                    [
                        z.log_diff.sum(),
                        z.share.sum(),
                        z.win_points.sum(),
                        z.dd_points.sum(),
                    ],
                    [gain, 100, target.win - base.win, base.dd - target.dd],
                    rtol=0,
                    atol=1e-7,
                )
            ):
                raise ValueError("归因贡献无法加回净值、胜率或回撤差异")
    for branch, pool in [("direct", 12), ("direct_filter", 0), ("direct_original", 0)]:
        for source, until, part in [
            ("peer", "20241231", "early"),
            ("peer", END, "full"),
            ("theme", END, "full"),
        ]:
            if branch == "direct_original":
                fn = f"{source}_600_{until}"
                key = f"orig-{source}-0-4-19"
                sample = raw_scores.loc[(key, part)]
            else:
                fn = f"{source}_550_{until}"
                key = f"cond-{source}-{pool}-4-19-1"
                sample = scores.loc[(key, part)]
            q = read(folder / branch / (fn + "_checked.json"))
            detail = read(folder / branch / (fn + ".json"))["trades"]
            net = (
                np.array([r["exit_px"] / r["entry_px"] for r in detail]) * (1 - COST)
                - 1
            )
            if (
                q["file"] != fn
                or not q["matched"]
                or q["closed"] != len(net)
                or sample.closed != len(net)
                or q["pending"] != 0
                or sample.open_end != 0
                or sample.end != int(until)
                or not 0 <= q["max_error"] < 1e-8
                or (net > 1e-10).sum() != sample.wins
                or not np.isclose(
                    100 * (np.prod(1 + net) - 1), sample.total, rtol=0, atol=1e-7
                )
            ):
                raise ValueError("原内核重算与单仓账户不同 " + branch + " " + fn)


def check_design():
    from research.concept_roles.rotation import grid
    from research.subjective.corelab.common import OUT as PRICES

    study.check_lock()
    if read(OUT / "design.json") != json.loads(json.dumps(grid.specifications())):
        raise ValueError("独立研究输入与设计锁不同")
    if digest(PRICES / "prices.npz") != grid.PRICE_HASH:
        raise ValueError("底表已被修改")
    rules = read(OUT / "lots_standard_20261204.json")
    if rules["params"] != v7.params_snapshot()["sha256"]:
        raise ValueError("当前 P01 已与快照不同")
    data = read(DEST / "grid.json")
    if (
        len(data["files"]) != 30
        or data["n"] != 571200
        or data["selection"] != digest(DEST / "selection.json")
    ):
        raise ValueError("缺少联动网格或版本有变化")
    for entry in data["files"]:
        if digest(DEST / entry["file"]) != entry["sha256"]:
            raise ValueError("网格发生变化 " + entry["file"])
    if not read(DEST / "audit.json")["matched"] or not all(
        r["matched"] for r in read(DEST / "frontier/direct.json")
    ):
        raise ValueError("复现或独立撮合不一致")
    if read(OUT / "review.json")["passed"] or read(OUT / "p01/audit.json")["passed"]:
        raise ValueError("否决状态与研究报告不符")
    check_conditioned()
    for path in [
        GRID,
        SLICES,
        DEST / "evidence/逐笔依据.csv",
        DEST / "evidence/每日卖点.csv",
        DEST / "resilience/scenarios.csv",
        DEST / "replacement/reconstructed/proof.json",
        DEST / "linkage/comparison.csv",
        DEST / "selection_risk/summary.csv",
        DEST / "selection_risk/checks.json",
        DEST / "selection_risk/draws.npz",
        DEST / "opportunity/paired.csv",
        DEST / "opportunity/same_day.csv",
        DEST / "opportunity/events.parquet",
        DEST / "opportunity/checks.json",
        DEST / "conditioned/checks.json",
        DEST / "conditioned/cross.csv",
        DEST / "conditioned/peer.parquet",
        DEST / "conditioned/theme.parquet",
        DEST / "conditioned/selection.csv",
        DEST / "conditioned/evidence/changes.csv",
        DEST / "conditioned/evidence/days.parquet",
        DEST / "conditioned/evidence/minutes.csv",
        DEST / "conditioned/evidence/permutation.csv",
        *(
            DEST / "conditioned/evidence" / (name + ".csv")
            for name in (
                "increment",
                "nearby",
                "scenarios",
                "auctions",
                "search",
                "decision",
                "fixed",
                "switched",
                "gate_placebo",
                "dependence",
                "limit",
                "decisions",
                "switches",
                "effects",
            )
        ),
        DEST / "conditioned/original/checks.json",
        DEST / "conditioned/original/evidence/paired.csv",
        DEST / "conditioned/original/evidence/days.parquet",
        DEST / "conditioned/draws.npz",
        DEST / "conditioned/evidence/gate_placebo.parquet",
        OUT / "robust/auction.csv",
        OUT / "display/minute.json",
        OUT / "display/core_events.json",
        OUT / "display/waves.json",
        OUT / "display/preview.csv",
        OUT / "display/checks.json",
    ]:
        if not path.is_file():
            raise FileNotFoundError(path)


def inventory():
    """覆盖汇总、全部研究账户、原始统计和验算。临时日志和编译缓存不作为输入。"""
    return {
        p.relative_to(OUT).as_posix(): digest(p)
        for p in sorted(OUT.rglob("*"))
        if p.is_file()
        and p != LOCK
        and p.suffix in (".json", ".csv", ".parquet", ".npz")
    }


def seal():
    """一次性记录本机研究产物的散列。不会替换已存在的清单。"""
    check_design()
    manifest = dict(inputs=source_files(), files=inventory())
    if LOCK.exists():
        if read(LOCK) != manifest:
            raise ValueError("旧审计清单不同。请用独立工作副本复算")
    else:
        with LOCK.open("x", encoding="utf8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    print("归档校验", len(manifest["files"]), digest(LOCK))


def check():
    check_design()
    saved = read(LOCK)
    ref = Path(__file__).with_name("reference.json")
    if ref.exists() and read(ref)["sha256"] != digest(LOCK):
        raise ValueError("本机清单与代码库留存版本不一致")
    if source_files() != saved["inputs"]:
        raise ValueError("研究代码已更新，报告对应旧版本")
    # 保留使用者另存的筛选表，校验时只要求当时已有文件。
    for rel, v in saved["files"].items():
        if digest(OUT / rel) != v:
            raise ValueError("留档内容发生变化 " + rel)
    return len(saved["files"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("export", "seal"))
    a = cli.parse_args()
    (export if a.stage == "export" else seal)()
