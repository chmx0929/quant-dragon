# -*- coding: utf-8 -*-
"""生成本地数据资产清单：data/MANIFEST.json + docs/DATA_MANIFEST.md。

目的：Tushare VIP 到期后仍能逐项核对「历史到底备了什么、覆盖多少、多大、何时生成」；
     也便于发现「某类数据悄悄停止更新」。

用法：
  python scripts/gen_data_manifest.py           # 快速（不计算 sha256）
  python scripts/gen_data_manifest.py --sha     # 额外计算 sha256（大文件较慢）
"""
from __future__ import annotations
import argparse, hashlib, json, pickle, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "data" / "MANIFEST.json"
OUT_MD = ROOT / "docs" / "DATA_MANIFEST.md"


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _pkl_info(p: Path):
    """返回 (条数, 首日/首键, 末日/末键, 类型)。dict 若是「日期->值」则给日期范围。"""
    try:
        d = pickle.loads(p.read_bytes())
    except Exception:
        return 0, "", "", "读取失败"
    if not isinstance(d, dict):
        return (len(d) if hasattr(d, "__len__") else 0), "", "", "非dict"
    ks = sorted(k for k in d if isinstance(k, str))
    if not ks:
        return 0, "", "", "空"
    # 日期键（8 位数字）
    if ks[0].isdigit() and len(ks[0]) == 8:
        return len(d), ks[0], ks[-1], "按日期"
    if all(k[:8].isdigit() and k[8:9] == "_" for k in ks):
        return len(d), ks[0][:8], ks[-1][:8], "按日期与代码"
    # 形如 {名称: {"dates": [...]}} 的序列容器
    first_v = d[ks[0]]
    if isinstance(first_v, dict) and first_v.get("dates"):
        alld = []
        for v in d.values():
            if isinstance(v, dict) and v.get("dates"):
                alld.extend([str(v["dates"][0]), str(v["dates"][-1])])
        return len(d), min(alld) if alld else "", max(alld) if alld else "", "按成员序列"
    return len(d), ks[0], ks[-1], "按键"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sha", action="store_true")
    a = ap.parse_args()
    items = []

    def add(name, path, kind, note=""):
        p = ROOT / path
        if not p.exists():
            items.append({"name": name, "path": path, "exists": False, "note": note})
            return
        rec = {"name": name, "path": path, "exists": True,
               "bytes": p.stat().st_size,
               "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
               "note": note}
        if kind == "pkl":
            n, lo, hi, kind = _pkl_info(p)
            rec.update({"n": n, "first": lo, "last": hi, "kind": kind})
        if a.sha and rec["bytes"] < 800 * 1024 * 1024:
            rec["sha256_16"] = _sha(p)
        items.append(rec)

    caches = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))
    add("日线（全市场）", str(caches[-1].relative_to(ROOT)).replace(chr(92), "/") if caches else "data/backtest/cache/marketx_live.pkl", "pkl")
    add("行业ETF", "data/etf/industry_etf.pkl", "pkl")
    add("概念指数日线", "data/ths/concept_daily.pkl", "pkl")
    basics = []
    for f in (ROOT / "data" / "alt").glob("basic_*.pkl"):
        parts = f.stem.split("-")
        if len(parts) == 2 and parts[1].isdigit():
            basics.append((parts[1], f))
    if basics:
        add("市值/换手", str(max(basics)[1].relative_to(ROOT)).replace(chr(92), "/"), "pkl")
    add("集合竞价", "data/auction/auction_o.pkl", "pkl")
    add("涨停池", "data/limit/limit_list.pkl", "pkl")
    add("炸板池", "data/limit/limit_list_z.pkl", "pkl")
    add("跌停池", "data/limit/limit_list_d.pkl", "pkl")
    add("龙虎榜", "data/alt/top_list.pkl", "pkl")
    add("个股资金流", "data/alt/moneyflow.pkl", "pkl")
    add("复权因子", "data/adj/adj_factor.pkl", "pkl")
    add("ETF复权因子", "data/etf/fund_adj.pkl", "pkl")
    add("THS 指数元信息", "data/ths/ths_index.pkl", "pkl")
    add("THS 指数日线", "data/ths/idx_daily.pkl", "pkl")
    add("THS 指数成分", "data/ths/member_all.pkl", "pkl")
    add("概念成员（旧口径）", "data/ths/ths_member.pkl", "pkl")
    add("情绪分序列", "data/sentiment/series.pkl", "pkl")
    add("尾盘30分钟缓存", "data/minute/tail30_checked.pkl", "pkl")
    add("空仓替代 ETF 日线", "data/etf/cash_alt.pkl", "pkl", "513300/159509/513100/511010/511880")

    mdir = ROOT / "data" / "minute" / "by_stock"
    files = list(mdir.glob("*.parquet"))
    rec = {"name": "分钟数据（逐股票）", "path": "data/minute/by_stock/", "exists": bool(files),
           "n": len(files), "bytes": sum(f.stat().st_size for f in files),
           "note": "原始价，配 adj_factor 复权；读取用 datahub/minute_io.py"}
    mm = ROOT / "data" / "minute" / "MANIFEST.json"
    if mm.exists():
        rec["manifest"] = str(mm.relative_to(ROOT))
    items.append(rec)

    total = sum(x.get("bytes", 0) for x in items)
    OUT_JSON.write_text(json.dumps({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                    "total_bytes": total, "items": items},
                                   ensure_ascii=False, indent=1), encoding="utf-8")

    lines = ["# 数据资产清单（自动生成）", "",
             "> 生成时间 " + time.strftime("%Y-%m-%d %H:%M")
             + "；共 **" + str(len(items)) + "** 项，总量 **" + format(total / 1024 ** 3, ".2f") + " GB**。",
             "> 由 scripts/gen_data_manifest.py 生成；明细 JSON：data/MANIFEST.json。", "",
             "| 数据 | 路径 | 条数/天数 | 首日或首键 | 末日或末键 | 体积 | 最后修改 | 备注 |",
             "|---|---|---|---|---|---:|---|---|"]
    for x in items:
        if not x.get("exists"):
            lines.append("| " + x["name"] + " | " + x["path"] + " | 缺失 | | | | | " + str(x.get("note", "")) + " |")
            continue
        mb = x["bytes"] / 1024 ** 2
        size = format(mb, ".1f") + " MB" if mb < 1024 else format(mb / 1024, ".2f") + " GB"
        lines.append("| " + x["name"] + " | " + x["path"] + " | " + str(x.get("n", "")) + " | "
                     + str(x.get("first", "")) + " | " + str(x.get("last", "")) + " | " + size + " | "
                     + str(x.get("mtime", "")) + " | " + str(x.get("note", "")) + " |")
    lines += ["", "> 仅为量化研究参考，不构成投资建议。", ""]
    OUT_MD.write_text(chr(10).join(lines), encoding="utf-8")
    print("[manifest] " + str(len(items)) + " 项 / " + format(total / 1024 ** 3, ".2f") + " GB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
