"""导出本地小型交接包。目录仅含研究代码、文档和摘要，不携带行情库或实盘凭据。"""

from hashlib import sha256
import json
from zipfile import ZipFile, ZIP_DEFLATED
import pandas as pd

from .common import ROOT, OUT, TAGS, folder

LABELS = {
    "A21337": "A21337 原版历史模拟",
    "tuned2026": "同群全样本选参",
    "fit2026": "同群全样本选参（卖点联合搜索前）",
    "tuned_walk": "逐年重选（2024 起）",
    "walk": "逐年重选（卖点联合搜索前）",
    "sent": "情绪模型（选参截止 2024）",
    "pre": "价格模型（选参截止 2021）",
}


def export():
    results = pd.read_csv(OUT / "results.csv")
    select = results[
        results.model.isin(LABELS) & ~results.period.isin(["train", "test"])
    ].copy()
    select["model"] = select.model.map(LABELS)
    select["period"] = select.period.replace({"full": "全段"})
    select[["win", "net", "dd"]] = select[["win", "net", "dd"]] * 100
    select.columns = [
        "方案",
        "年度",
        "平仓数",
        "胜笔数",
        "胜率百分数",
        "累计收益百分数",
        "最大回撤百分数",
        "综合分",
    ]
    select.to_csv(
        OUT / "annual_comparison.csv",
        index=False,
        encoding="utf-8-sig",
        float_format="%.6f",
    )
    detail = pd.read_csv(OUT / "orders_expost_labels.csv")
    nav = pd.read_csv(OUT / "nav.csv")
    assert set(nav.model) == set(results.model)
    for model in nav.model.unique():
        z = nav[nav.model == model]
        tx = detail[detail.model == model]
        row = results[(results.model == model) & (results.period == "full")].iloc[0]
        assert z.day.is_monotonic_increasing and z.day.is_unique
        assert row.n == z.n.sum() == tx.net.notna().sum()
        assert row.w == z.w.sum() == tx.net.gt(0).sum()
        assert abs(z.nav.iloc[-1] - 1 - row.net) < 1.0e-7
    root = ROOT / "research/a21337"
    files = list(root.glob("*.py")) + [root / "README.md"]
    files += [ROOT / "engine/a21337_peer.py", ROOT / "config/a21337_labels.py"]
    files += [
        ROOT / "docs" / name
        for name in ("A21337_PEER_SEARCH.md", "A21337_PEER_VALIDATION.md")
    ]
    files += list((ROOT / "tests").glob("test_a21337_peer*.py"))
    files += list(OUT.glob("*.csv")) + list(OUT.glob("*.json"))
    for tag in TAGS:
        files += [
            folder(tag) / f
            for f in (
                "panel.json",
                "label_dict.json",
                "validation.csv",
                "last_classes.csv",
            )
        ]
    dest = OUT / "A21337_peer_search_handoff.zip"
    names = {str(p.relative_to(ROOT).as_posix()): p for p in files}
    manifest = {s: sha256(p.read_bytes()).hexdigest() for s, p in names.items()}
    with ZipFile(dest, "w", compression=ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr(
            "先读.txt",
            "请先读 docs/A21337_PEER_SEARCH.md 和 research/a21337/README.md。\n"
            "研究基线为 77d9d11。复核工具还依赖当前仓库的 online/a21337 和冻结行情，不能独立部署。\n"
            "tuned2026 为全样本事后结果，tuned_walk 为逐年重选。三种历史名称仅供解释。\n"
            "本包不含行情、账户密钥、生产入口或调度。不要直接覆盖线上任务。\n",
        )
        z.writestr("SHA256.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for key, p in names.items():
            z.write(p, key)
    with ZipFile(dest) as z:
        assert z.testzip() is None
        for key, expected in manifest.items():
            assert sha256(z.read(key)).hexdigest() == expected
    print(
        len(names),
        "files,",
        len(nav.model.unique()),
        "NAV/ledger checks,",
        dest.stat().st_size,
        "bytes",
    )


if __name__ == "__main__":
    export()
