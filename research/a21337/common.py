"""隔离的全池分类实验。历史输入仅读取，产物不写入 live 或旧研究目录。"""

import json
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "artifacts/p01_business_replacement_20261215"
OLD = SRC / "discovery/reviewed/gross/strict/guarded/relearn"
TAPES = OLD / "tapes"
OUT = ROOT / "artifacts/a21337_peer_research_v2"
TAGS = ("past", "recent")


def folder(tag):
    assert tag in TAGS
    d = OUT / tag
    d.mkdir(exist_ok=True, parents=True)
    return d


def load(tag, key, mmap="r"):
    return np.load(folder(tag) / (key + ".npy"), mmap_mode=mmap, allow_pickle=False)


def save(tag, **arrays):
    for key, x in arrays.items():
        np.save(folder(tag) / (key + ".npy"), x, allow_pickle=False)


def dump(file, data):
    file.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=lambda x: x.item())
        + "\n",
        encoding="utf-8",
    )


def assets(tag):
    from research.p01.business_grid.discovery import strict

    assert tag in TAGS
    return strict.earlier() if tag == "past" else strict.recent()
