# -*- coding: utf-8 -*-
"""把「各层买卖点」写入飞书新页签「策略分层」（5 列），内容取 engine/v7_layers（与 config 同源）。幂等。"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token, _api  # noqa: E402
from engine import v7_layers  # noqa: E402

TOKEN = 'YrmNs345mhKgCHtzqoscIBFDnzc'
TAB = '策略分层'
BASE = 'https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/' + TOKEN


def _meta(tok):
    st, res = _api(BASE + '/metainfo', token=tok)
    return res


def _ensure_tab(tok):
    m = _meta(tok)
    sheets = ((m.get('data') or {}).get('sheets') or [])
    for s in sheets:
        if s.get('title') == TAB:
            sid = s.get('sheet_id') or s.get('sheetId')
            return sid, False
    url = 'https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/' + TOKEN + '/sheets_batch_update'
    st, res = _api(url, {'requests': [{'addSheet': {'properties': {'title': TAB,
             'grid_properties': {'row_count': 30, 'column_count': 5}}}}]}, token=tok)
    if res.get('code') != 0:
        raise SystemExit(f'建页签失败: {res}')
    m = _meta(tok)
    for s in ((m.get('data') or {}).get('sheets') or []):
        if s.get('title') == TAB:
            sid = s.get('sheet_id') or s.get('sheetId')
            return sid, True
    raise SystemExit('页签已建但未找到')


def _write(tok, sid, values, ncols=5):
    n = max(len(values), 40)
    rows = values + [[''] * ncols for _ in range(n - len(values))]
    payload = {'valueRanges': [{'range': sid + '!A1:E' + str(n), 'values': rows}]}
    st, res = _api(BASE + '/values_batch_update', payload, token=tok)
    return res


def main() -> int:
    tok = tenant_token()
    if not tok:
        print('[fail] 拿不到 tenant token', file=sys.stderr); return 2
    sid, created = _ensure_tab(tok)
    values = [['层级', '买点', '卖点', '买点依据', '卖点依据']]
    for r in v7_layers._layers():
        values.append([r['layer'], r['buy'], r['sell'], r['buy_why'], r['sell_why']])
    values.append([])
    values.append(['执行与风控（跨层）', '规则', '依据', '', ''])
    for e in v7_layers.execution_rows():
        values.append([e['item'], e['rule'], e['why'], '', ''])
    res = _write(tok, sid, values)
    ok = res.get('code') == 0
    print(('[layers] ' + ('新建并写入' if created else '写入') + ' ok' if ok else '[layers] 写失败 ' + json.dumps(res, ensure_ascii=False)[:300]))
    print('https://my.feishu.cn/sheets/' + TOKEN)
    return 0 if ok else 3


if __name__ == '__main__':
    raise SystemExit(main())