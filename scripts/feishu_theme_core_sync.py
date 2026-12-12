"""默认发布盘中主题的核心票展示表，--dry-run 仅本地检查。
输入为独立的静态成员波段库及人工映射。只展示已确认波段中的角色和合格人工映射，
不产生分钟交易信号。V7 回放独立重建成员和角色，不读取飞书表格。"""

import argparse
import csv
import hashlib
import json
import pickle
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from collections import Counter, defaultdict
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.v7_universe import eligible, stock_name
from research.theme_intraday.scripts.build_core_history_full import OUTPUT, load

TAB = "核心票库"
ROLE_ORDER = ["龙头", "中军", "小弟", "弹性"]
HEADER = ["概念/板块", "角色", "代码", "名称", "最近已确认行情段", "来源", "近3期核心次数(自动)"]
LOCAL_CSV = Path(__file__).resolve().parents[1] / "research/theme_intraday/core_stock_library.csv"
LOCAL_META = Path(__file__).resolve().parents[1] / "research/theme_intraday/core_stock_library.meta.json"

REGION = [
    "北京",
    "上海",
    "深圳",
    "广东",
    "浙江",
    "江苏",
    "山东",
    "福建",
    "四川",
    "湖北",
    "湖南",
    "河南",
    "河北",
    "安徽",
    "江西",
    "陕西",
    "山西",
    "辽宁",
    "吉林",
    "黑龙江",
    "内蒙古",
    "广西",
    "云南",
    "贵州",
    "甘肃",
    "青海",
    "宁夏",
    "新疆",
    "西藏",
    "海南",
    "天津",
    "重庆",
    "香港",
    "澳门",
    "台湾",
    "雄安",
    "长三角",
    "珠三角",
    "京津冀",
    "成渝",
    "粤港澳",
    "自贸区",
    "都市圈",
    "城市群",
    "一体化",
    "沿黄",
]
CLASS = [
    "小市值",
    "微盘",
    "大盘",
    "中盘",
    "小盘",
    "超大盘",
    "低价股",
    "高价股",
    "百元股",
    "ST",
    "次新",
    "高送转",
    "破净",
    "预盈",
    "预亏",
    "扭亏",
    "壳资源",
    "举牌",
    "定增",
    "参股",
    "融资融券",
    "可转债",
    "新股",
    "同花顺漂亮",
    "基金重仓",
    "社保重仓",
    "QFII",
    "券商重仓",
    "保险重仓",
    "信托重仓",
    "汇金",
    "证金",
    "机构重仓",
    "沪股通",
    "深股通",
    "MSCI",
    "富时",
    "标普",
    "中字头",
    "一元股",
    "上证",
    "中证",
    "沪深300",
    "成份股",
    "成分股",
    "样本股",
    "全收益",
    "中国AI 50",
    "A50",
    "A500",
    "低市盈率",
    "高市盈率",
    "低市净率",
    "高市净率",
    "低估值",
    "高估值",
    "低盈利",
    "高盈利",
    "低动量",
    "高动量",
    "低波",
    "红利",
    "业绩",
    "预增",
    "预减",
    "预盈",
    "预亏",
    "扭亏",
    "中报",
    "年报",
    "减持",
    "增持",
    "回购",
    "解禁",
    "历史新高",
    "近期新高",
    "昨日",
    "涨停",
    "成交",
    "换手",
    "振幅",
    "资金",
    "龙虎榜",
    "调研",
    "股东户数",
    "质押",
    "融资融券",
    "可转债",
    "次新",
    "高送转",
    "举牌",
    "参股",
    "定增",
    "增发",
    "分拆",
    "壳资源",
    "摘帽",
    "退市",
    "高股息",
    "国家大基金",
    "股权",
    "员工持股",
]
TYPE_EXCLUDE = {"R", "S", "BB", "ST", "TH"}
INDEX_MARKERS = ["指数", "成份股", "成分股", "样本股", "全收益", "(A股)", "（A股）", "Ⅱ", "Ⅲ", "Ⅳ", "同花顺"]
REGION_EXTRA = ["横琴新区", "海峡两岸", "西部大开发", "自由贸易港", "共同富裕示范区"]
TYPE_KEEP = {"同花顺算力主题精选"}
TYPE_BY_CODE = {}


def excluded(name, code=""):
    typ = TYPE_BY_CODE.get(code, "")
    if name not in TYPE_KEEP and typ in TYPE_EXCLUDE:
        return True
    if name not in TYPE_KEEP and any(k in name for k in INDEX_MARKERS):
        return True
    if any(k in name for k in REGION + REGION_EXTRA):
        return True
    if name.startswith("地方国企") and "指数" in name:
        return True
    if any(k in name for k in CLASS):
        return True
    return False


manual = {
    "华为昇腾": [("龙头", "000158.SZ"), ("中军", "600839.SH"), ("小弟", "002261.SZ")],
    "DeepSeek概念": [("龙头", "000818.SZ"), ("中军", "600126.SH"), ("小弟", "600797.SH")],
    "AI视频": [("龙头", "603721.SH"), ("中军", "002555.SZ"), ("小弟", "603598.SH")],
    "低空经济": [
        ("龙头", "002085.SZ"),
        ("中军", "001696.SZ"),
        ("弹性", "600843.SH"),
        ("小弟", "000099.SZ"),
    ],
    "机器人概念": [
        ("龙头", "002050.SZ"),
        ("中军", "601689.SH"),
        ("弹性", "603728.SH"),
        ("小弟", "002896.SZ"),
    ],
    "证券": [("龙头", "601162.SH"), ("中军", "600030.SH"), ("弹性", "000750.SZ"), ("小弟", "601099.SH")],
}


def build_rows(history, master, day):
    if master["through"] < day:
        raise ValueError("证券资格过期，不能写入")
    groups = defaultdict(list)
    for x in history:
        if x.get("confirmed") and x["confirmed"] <= day and not excluded(x["theme"], x.get("code","")):
            groups[(x["theme"], x["code"])].append(x)
    names = Counter(n for n, _ in groups)
    out = []
    for (theme, index), waves in sorted(
        groups.items(), key=lambda item: (item[0][0] not in manual, item[0])
    ):
        recent = sorted(waves, key=lambda x: x["confirmed"])[-3:]
        latest = recent[-1]
        label = theme if names[theme] == 1 else f"{theme} ({index})"
        count = Counter(code for ep in recent for code in {c["code"] for c in ep["cores"]})
        choices = {}
        used = set()

        def add(role, code, source):
            if (
                role in ROLE_ORDER
                and role not in choices
                and code not in used
                and eligible(master, code, day)
            ):
                choices[role] = code, source
                used.add(code)

        for role, code in manual.get(theme, []):
            add(role, code, "视频/人工对齐")
        for wave in reversed(recent):
            for core in wave["cores"]:
                role = "小弟" if core["role"] == "前排" else core["role"]
                add(role, core["code"], "历史自动")
        for role in ROLE_ORDER:
            if role in choices:
                code, source = choices[role]
                out.append(
                    [
                        label,
                        role,
                        code,
                        stock_name(master, code, day),
                        f"{latest['start']}~{latest['peak']}",
                        source,
                        count[code],
                    ]
                )
    return out


def verify_remote(rows):
    """读回飞书核心票库，逐行核对与本地 rows 一致（字符串化后比较）。"""
    from scripts.feishu_projects import token as sheet_token
    from scripts.feishu_track_sheet import tenant_token

    token = sheet_token("theme")
    auth = tenant_token()
    req = urllib.request.Request(
        f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{token}/sheets/query",
        headers={"Authorization": "Bearer " + auth},
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        info = json.load(response)
    tab = next(s for s in info["data"]["sheets"] if s["title"] == TAB)
    sid = tab["sheet_id"]
    end = len(rows) + 1
    req = urllib.request.Request(
        f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{token}/values/{sid}!A1:G{end}",
        headers={"Authorization": "Bearer " + auth},
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        values = json.load(response)["data"]["valueRange"]["values"]
    expected = [HEADER] + [[str(x) for x in row] for row in rows]
    actual = [[str(x) for x in row] for row in values]
    if actual != expected:
        raise RuntimeError(f"飞书与本地行不一致: remote={len(actual)} local={len(expected)}")
    return end


def save_local(rows, through):
    """把飞书同一批 rows 落盘，CSV 与 meta 原子写入；返回摘要。"""
    payload = "\n".join([",".join(HEADER)] + [",".join(str(x) for x in row) for row in rows]) + "\n"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    tmp_csv = LOCAL_CSV.with_suffix(".csv.tmp")
    tmp_meta = LOCAL_META.with_suffix(".json.tmp")
    with tmp_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADER)
        writer.writerows(rows)
    meta = {
        "schema": HEADER,
        "through": through,
        "rows": len(rows),
        "themes": len({row[0] for row in rows}),
        "csv_sha256": digest,
        "generated_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "remote_token": __import__("scripts.feishu_projects", fromlist=["token"]).token("theme"),
        "sheet": TAB,
    }
    tmp_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_csv.replace(LOCAL_CSV)
    tmp_meta.replace(LOCAL_META)
    return {"path": str(LOCAL_CSV), "sha256": digest, "rows": len(rows), "themes": meta["themes"]}


def publish(rows):
    from scripts.feishu_projects import token as sheet_token
    from scripts.feishu_track_sheet import tenant_token

    token = sheet_token("theme")
    if not token or not rows:
        raise ValueError("缺少目标表或无数据，保留原表")
    auth = tenant_token()

    def api(method, url, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={"Authorization": "Bearer " + auth, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=60) as response:
            payload = json.load(response)
        if payload.get("code") != 0:
            raise RuntimeError(f"飞书写入失败 {payload.get('code')} {payload.get('msg')}")
        return payload["data"]

    url = f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{token}"

    def find_tab():
        info = api(
            "GET", f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{token}/sheets/query"
        )
        return next((s for s in info["sheets"] if s["title"] == TAB), None)

    tab = find_tab()
    if tab is None:
        api(
            "POST",
            url + "/sheets_batch_update",
            {"requests": [{"addSheet": {"properties": {"title": TAB, "index": 3}}}]},
        )
        tab = find_tab()
    sid = tab["sheet_id"]
    old_size = int((tab.get("grid_properties") or {}).get("row_count") or 0)
    # 新数据写完才清理多余行，始终限制在本脚本管理的七列。
    values = [HEADER, *rows]
    for i in range(0, len(values), 400):
        chunk = values[i : i + 400]
        api(
            "PUT",
            url + "/values",
            {"valueRange": {"range": f"{sid}!A{i + 1}:G{i + len(chunk)}", "values": chunk}},
        )
    for i in range(len(values), old_size, 400):
        n = min(400, old_size - i)
        api(
            "PUT",
            url + "/values",
            {
                "valueRange": {
                    "range": f"{sid}!A{i + 1}:G{i + n}",
                    "values": [[""] * 7 for _ in range(n)],
                }
            },
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args()
    if not OUTPUT.exists():
        raise SystemExit("请先运行 research/theme_intraday/scripts/build_core_history_full.py")
    data = json.loads(OUTPUT.read_bytes())
    global TYPE_BY_CODE
    meta = pickle.loads((Path(__file__).resolve().parents[1] / "data/ths/ths_index.pkl").read_bytes())
    TYPE_BY_CODE = {str(x.get("ts_code")): x.get("type") for x in meta}
    rows = build_rows(data["rows"], load("alt/v7_security_master.pkl"), data["through"])
    local = None
    if not options.dry_run:
        publish(rows)
        verify_remote(rows)
        local = save_local(rows, data["through"])
    print(
        json.dumps(
            {
                "tab": TAB,
                "rows": len(rows),
                "themes": len({r[0] for r in rows}),
                "through": data["through"],
                "dry_run": options.dry_run,
                "local": local,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
