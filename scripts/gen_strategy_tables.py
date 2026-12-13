#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成「各层买卖点」表格（README / V7_STRATEGY 共用），并校验与 config 一致。

用法：
  python scripts/gen_strategy_tables.py --check   # CI/自检：block 存在且与当前 config 一致
  python scripts/gen_strategy_tables.py --write   # 重写 README/STRATEGY 里的 marker block
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import v7_layers  # noqa: E402

BEGIN = '<!-- LAYERS:BEGIN（由 scripts/gen_strategy_tables.py 生成，勿手改） -->'
END = '<!-- LAYERS:END -->'

TARGETS = [ROOT / 'README.md', ROOT / 'docs' / 'V7_STRATEGY.md']


def _block() -> str:
    head = ('## 二·补、各层买卖点一览（大盘 / 行业板块 / 概念 / 个股）\n\n'
            '> 本表由 engine/v7_layers.py 生成，读取 config/roles_online.py 和 config/v7.py。'
            '修改参数后跑 python scripts/gen_strategy_tables.py --write 重生成。\n')
    return head + '\n' + v7_layers.markdown() + '\n'


def _replace(path: Path, block: str) -> bool:
    t = path.read_text(encoding='utf-8')
    if BEGIN in t and END in t:
        i, j = t.index(BEGIN), t.index(END) + len(END)
        new = t[:i] + BEGIN + '\n' + block + '\n' + END + t[j:]
    else:
        # 首次插入：放在「## 二、策略」之后（README）或文件末尾（STRATEGY）
        anchor = '## 二、策略（一条链，全部约束）' if path.name == 'README.md' else None
        if anchor and anchor in t:
            k = t.index(anchor)
            new = t[:k] + BEGIN + '\n' + block + '\n' + END + '\n\n' + t[k:]
        else:
            new = t + '\n' + BEGIN + '\n' + block + '\n' + END + '\n'
    if new != t:
        path.write_text(new, encoding='utf-8')
        return True
    return False


def main() -> int:
    write = '--write' in sys.argv
    bad = v7_layers.validate()
    if bad:
        print('[FAIL] 层表引用与 config 不一致：' + '；'.join(bad))
        return 2
    block = _block()
    changed = []
    for p in TARGETS:
        t = p.read_text(encoding='utf-8')
        if BEGIN not in t:
            print(f'[warn] {p.name} 缺 marker，将插入')
        if write:
            if _replace(p, block):
                changed.append(p.name)
        else:
            # check：block 必须存在且与当前生成内容一致
            if BEGIN not in t or END not in t:
                print(f'[FAIL] {p.name} 缺 LAYERS marker')
                return 2
            i, j = t.index(BEGIN), t.index(END)
            cur = t[i:j]
            if cur != BEGIN + '\n' + block + '\n':
                print(f'[FAIL] {p.name} 层表与 config 不一致（请跑 --write）')
                return 2
    if write:
        print('[layers] 已更新：', ', '.join(changed) or '无变化')
    else:
        print('[layers] 一致')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
