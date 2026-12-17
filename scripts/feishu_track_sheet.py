"""A21337 飞书租户认证。沿用本机凭据位置，无历史工作簿写入入口。"""

from __future__ import annotations

import json
from pathlib import Path
import urllib.error
import urllib.request

DSH_CFG = Path("C:/Users/chmx0/.dsh/profiles/desktop/cordis.patch.yml")


def _app_creds():
    import re

    txt = DSH_CFG.read_text(encoding="utf-8")
    pat = r"(cli_[a-z0-9]+):\s*\n\s*name:[^\n]*\n\s*appSecret:\s*(\S+)"
    m = re.search(pat, txt)
    return (m.group(1), m.group(2)) if m else (None, None)


def _api(url, payload=None, token=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except ValueError:
            return e.code, {}


def tenant_token():
    app_id, secret = _app_creds()
    if not app_id or not secret:
        raise ValueError("缺少飞书应用凭据")
    st, res = _api(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        {"app_id": app_id, "app_secret": secret},
    )
    if st != 200 or res.get("code") != 0 or not res.get("tenant_access_token"):
        raise ValueError("飞书租户认证失败")
    return res["tenant_access_token"]
