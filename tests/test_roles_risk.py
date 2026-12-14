import pickle
from pathlib import Path
from online.p01 import roles_risk


def test_risk_flags_unlock_and_csrc(tmp_path, monkeypatch):
    sf = [
        {"ts_code": "000001.SZ", "ann_date": "20240102", "float_date": "20240120", "float_share": 1.0, "float_ratio": 1.5},
        {"ts_code": "000002.SZ", "ann_date": "20240102", "float_date": "20240120", "float_share": 1.0, "float_ratio": 0.2},
        {"ts_code": "000003.SZ", "ann_date": "20240111", "float_date": "20240120", "float_share": 1.0, "float_ratio": 5.0},
        {"ts_code": "000004.SZ", "ann_date": "20240102", "float_date": "20240120", "float_share": 1.0, "float_ratio": float("nan")},
    ]
    news = [
        ("20240105", "000010.SZ", "关于公司收到中国证券监督管理委员会立案告知书的公告"),
        ("20240112", "000010.SZ", "关于收到中国证券监督管理委员会行政处罚决定书的公告"),
        ("20240105", "000011.SZ", "关于公司董事收到中国证券监督管理委员会立案告知书的公告"),
        ("20240105", "000012.SZ", "关于控股股东收到中国证券监督管理委员会立案告知书的公告"),
    ]
    for name, data in (("sf", sf), ("news", news)):
        (tmp_path / name).write_bytes(pickle.dumps(data))
    state = {"share_float_as_of": "20240131", "csrc_as_of": "20240131"}
    (tmp_path / "state.json").write_text(__import__("json").dumps(state), encoding="utf-8")
    monkeypatch.setattr(roles_risk, "SHARE_FLOAT", tmp_path / "sf")
    monkeypatch.setattr(roles_risk, "CSRC_NEWS", tmp_path / "news")
    monkeypatch.setattr(roles_risk, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(roles_risk, "RISK_EFFECTIVE_DATE", "20240101")
    roles_risk._CACHE.clear()
    x = roles_risk.flags("20240110", ["000001.SZ", "000002.SZ", "000003.SZ", "000004.SZ", "000010.SZ", "000011.SZ", "000012.SZ"])
    assert x["available"] and x["active"]
    assert "000001.SZ" in x["cuts"] and "000002.SZ" not in x["cuts"]
    assert "000003.SZ" not in x["cuts"]  # 公告日晚于信号日
    assert "000004.SZ" in x["cuts"]      # 比例未披露按风险排除
    assert "000010.SZ" in x["cuts"]      # 公司立案且未结案
    assert "000011.SZ" not in x["cuts"]  # 董事个人不误杀
    assert "000012.SZ" in x["cuts"]      # 控股股东
    y = roles_risk.flags("20240115", ["000010.SZ"])
    assert "000010.SZ" not in y["cuts"]  # 处罚决定书结案
    z = roles_risk.flags("20240110", ["000001.SZ"])
    monkeypatch.setattr(roles_risk, "RISK_EFFECTIVE_DATE", "20261215")
    z = roles_risk.flags("20240110", ["000001.SZ"])
    assert z["cuts"] == {}
