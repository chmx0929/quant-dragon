"""用冻结的生产基准回放个股突破、放量、尾盘和流动性邻档。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "reports/v7_sector_comparison/fund_qfq/etf.json"
OUT = ROOT / "reports/v7_frontier/entry"
GRID = {
    "pct55": {"pct_b": 5.5}, "pct65": {"pct_b": 6.5},
    "vol11": {"vol_b": 1.1}, "vol13": {"vol_b": 1.3},
    "tail075": {"tail30_max": 0.75}, "tail115": {"tail30_max": 1.15},
    "amt075": {"min_amt": 75_000_000}, "amt125": {"min_amt": 125_000_000},
    "pct55_vol13": {"pct_b": 5.5, "vol_b": 1.3},
    "pct65_vol11": {"pct_b": 6.5, "vol_b": 1.1},
}


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
        tmp = Path(f.name)
    tmp.replace(path)


def replay(slug, base, folder, fingerprints):
    out = folder / (slug + ".json")
    meta = base["meta"]
    params = {**meta["params"], **GRID[slug]}
    if out.exists():
        old = read(out)
        recorded = old.get("frontier", {}).get("sha256", {})
        if (recorded.get("kernel") and all(recorded.get(k) == v for k, v in fingerprints.items() if k != "kernel")
                and old["frontier"]["overrides"] == GRID[slug] and old.get("signals") is not None):
            print(slug, "verified cached", flush=True)
            return
        raise RuntimeError(f"{out} 已有其他参数或数据版本")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        tmp = Path(tmp)
        signals = tmp / "signals.json"
        params["dump_cands"] = str(signals)
        cmd = [sys.executable, "-B", "-X", "utf8", str(ROOT / "research/rebuild/topdown_v9.py"),
               "--cache", meta["cache"], "--industry-etf-cache", meta["industry_etf_cache"],
               "--out", str(tmp / "ledger.json")]
        for key, value in params.items():
            if value is not None:
                cmd.extend(["--" + key.replace("_", "-"), str(value)])
        print(slug, "started", flush=True)
        run = subprocess.run(cmd, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace")
        if run.returncode:
            raise RuntimeError(run.stderr[-4000:])
        ledger = read(tmp / "ledger.json")
        par = ledger["meta"]["params"]
        if par != params or ledger["meta"]["industry_etf"]["sha256"] != fingerprints["industry_etf"]:
            raise ValueError(f"{slug} 回测参数或行业缓存与预登记不一致")
        if ledger["meta"]["price_bounds"]["missing"] or len(ledger["trades"]) != ledger["n"]:
            raise ValueError(f"{slug} 官方成交限价或账本不完整")
        ledger["signals"] = read(signals)
        par["dump_cands"] = "signals"
        ledger["frontier"] = {"slug": slug, "overrides": GRID[slug], "sha256": fingerprints,
                              "signal_format": "账户可产生订单的信号日，保留内核原始 [date, code] 对；每天最后一对为首选"}
        write(out, ledger)
        print(slug, ledger["n"], "closes /", len(ledger["signals"]), "signal pairs", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slugs", nargs="*", help="默认执行两个独立验收组 pct55、pct55_vol13")
    parser.add_argument("--out-dir", type=Path, default=OUT, help="使用空目录独立复算逐笔文件")
    args = parser.parse_args()
    base = read(BASE)
    meta = base["meta"]
    versions = {"baseline": file_hash(BASE), "kernel": file_hash(ROOT / "research/rebuild/topdown_v9.py"),
                "industry_etf": file_hash(ROOT / meta["industry_etf_cache"]),
                "market_cache": file_hash(Path(meta["cache"]))}
    folder = args.out_dir.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder.parent / (folder.name + "_manifest.json")
    frozen = {"grid": GRID, "train": ["20220104", "20241231"], "holdout": ["20250101", meta["end"]],
              "selection": "本轮无后续加档，两个联合档由事先指定的单因素邻档交叉验证",
              "sha256": versions, "baseline": BASE.relative_to(ROOT).as_posix()}
    if manifest.exists():
        previous = read(manifest)
        # 新增研究观察接口时，默认回放可继续以相同数据和冻结参数独立验收。
        # 各逐笔文件始终引用其实际内核 SHA，而预登记文件保留初始 SHA。
        if (any(previous.get(k) != v for k, v in frozen.items() if k != "sha256")
                or any(previous["sha256"].get(k) != v for k, v in versions.items() if k != "kernel")):
            raise ValueError("已有预登记与本轮输入不一致")
    else:
        write(manifest, {**frozen, "registered_at": datetime.now(timezone.utc).isoformat()})
    for slug in args.slugs or ("pct55", "pct55_vol13"):
        if slug not in GRID:
            parser.error("未知参数组 " + slug)
        replay(slug, base, folder, versions)


if __name__ == "__main__":
    main()
