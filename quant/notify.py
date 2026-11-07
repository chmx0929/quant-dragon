# -*- coding: utf-8 -*-
"""每日选股推送：配置读取 + 多渠道发送 + 本地留痕。

设计纪律
--------
- **未配置 ≠ 已推送**：渠道缺少 webhook/SendKey/SMTP 参数时，状态为
  `skipped_not_configured`，绝不写成 sent。
- **本地文件是最后的可用通道**：即使所有外部渠道都未配置，也会落盘
  `reports/push/daily_<date>.md` 与 `<date>.json`，保证结果可追溯。
- 外部渠道失败只影响该渠道状态，不阻断其它渠道；全部失败时仍保留本地文件并返回非零摘要。
- 推送内容可能含 0 只推荐（「今日不买」），这是有效信号，不得省略。
"""
from __future__ import annotations

import json
import smtplib
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email.mime.text import MIMEText
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "quant_system.toml"


def load_config(path: str | Path | None = None) -> dict:
    """读取运营配置；Python 3.11+ 用内置 tomllib，不引入第三方依赖。"""
    import tomllib
    p = Path(path) if path else CONFIG_PATH
    if not p.exists():
        raise FileNotFoundError(f"运营配置不存在：{p}")
    with p.open("rb") as fh:
        return tomllib.load(fh)


def clip(text: str, max_chars: int) -> tuple[str, bool]:
    if max_chars and len(text) > max_chars:
        return text[:max_chars] + "\n\n…（内容过长已截断，完整版见本地推送文件与报告）", True
    return text, False


def _post_json(url: str, payload: dict, timeout: int = 20) -> tuple[bool, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310（URL 来自本地配置）
        body = resp.read().decode("utf-8", errors="replace")
        return 200 <= resp.status < 300, f"HTTP {resp.status} {body[:200]}"


def _send_wecom(text: str, cfg: dict) -> dict:
    url = str(cfg.get("webhook") or "").strip()
    if not url:
        return {"channel": "wecom", "status": "skipped_not_configured",
                "detail": "config/quant_system.toml 的 notify.wecom.webhook 为空"}
    try:
        ok, detail = _post_json(url, {"msgtype": "markdown", "markdown": {"content": text}})
        # 企业微信即使 HTTP 200 也可能 errcode != 0
        if ok and '"errcode":0' not in detail.replace(" ", ""):
            return {"channel": "wecom", "status": "failed", "detail": detail}
        return {"channel": "wecom", "status": "sent" if ok else "failed", "detail": detail}
    except Exception as e:  # noqa: BLE001
        return {"channel": "wecom", "status": "failed",
                "detail": f"{type(e).__name__}: {str(e)[:160]}"}


def _send_serverchan(subject: str, text: str, cfg: dict) -> dict:
    key = str(cfg.get("sendkey") or "").strip()
    if not key:
        return {"channel": "serverchan", "status": "skipped_not_configured",
                "detail": "notify.serverchan.sendkey 为空"}
    url = f"https://sctapi.ftqq.com/{key}.send"
    try:
        data = urllib.parse.urlencode({"title": subject, "desp": text}).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
            body = resp.read().decode("utf-8", errors="replace")
            ok = 200 <= resp.status < 300 and '"code":0' in body.replace(" ", "")
            return {"channel": "serverchan", "status": "sent" if ok else "failed",
                    "detail": f"HTTP {resp.status} {body[:200]}"}
    except Exception as e:  # noqa: BLE001
        return {"channel": "serverchan", "status": "failed",
                "detail": f"{type(e).__name__}: {str(e)[:160]}"}


def _send_smtp(subject: str, text: str, cfg: dict) -> dict:
    host = str(cfg.get("host") or "").strip()
    user = str(cfg.get("username") or "").strip()
    pwd = str(cfg.get("password") or "").strip()
    to = list(cfg.get("to") or [])
    if not host or not user or not pwd or not to:
        return {"channel": "smtp", "status": "skipped_not_configured",
                "detail": "notify.smtp 需要 host/username/password/to 全部配置"}
    try:
        msg = MIMEText(text, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = str(cfg.get("from") or user)
        msg["To"] = ", ".join(to)
        if bool(cfg.get("ssl", True)):
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, int(cfg.get("port", 465)), timeout=25, context=ctx) as s:
                s.login(user, pwd)
                s.sendmail(msg["From"], to, msg.as_string())
        else:
            with smtplib.SMTP(host, int(cfg.get("port", 25)), timeout=25) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(user, pwd)
                s.sendmail(msg["From"], to, msg.as_string())
        return {"channel": "smtp", "status": "sent", "detail": f"发送至 {', '.join(to)}"}
    except Exception as e:  # noqa: BLE001
        return {"channel": "smtp", "status": "failed",
                "detail": f"{type(e).__name__}: {str(e)[:160]}"}


def send_report(subject: str, text: str, cfg: dict, date: str,
                meta: dict | None = None, channels: list[str] | None = None) -> dict:
    """按配置渠道发送，并始终写本地文件；返回可落账的完整状态。"""
    ncfg = cfg.get("notify") or {}
    out_dir = ROOT / str(ncfg.get("output_dir") or "reports/push")
    out_dir.mkdir(parents=True, exist_ok=True)
    max_chars = int(ncfg.get("max_chars") or 6000)
    clipped, truncated = clip(text, max_chars)
    chosen = channels or list(ncfg.get("channels") or ["file", "console"])
    results = []

    if "file" in chosen:
        md = out_dir / f"daily_{date}.md"
        md.write_text(f"# {subject}\n\n> 生成时间 {datetime.now().isoformat(timespec='seconds')}"
                      f"（Asia/Shanghai）\n\n{text}\n", encoding="utf-8")
        results.append({"channel": "file", "status": "sent",
                        "detail": str(md.relative_to(ROOT))})
    if "console" in chosen:
        print("\n" + "=" * 24 + f" 推送预览 {date} " + "=" * 24)
        print(clipped)
        print("=" * 66)
        results.append({"channel": "console", "status": "sent", "detail": "stdout"})
    if "wecom" in chosen:
        results.append(_send_wecom(clipped, ncfg.get("wecom") or {}))
    if "serverchan" in chosen:
        results.append(_send_serverchan(subject, clipped, ncfg.get("serverchan") or {}))
    if "smtp" in chosen:
        results.append(_send_smtp(subject, clipped, ncfg.get("smtp") or {}))

    external = [r for r in results if r["channel"] not in ("file", "console")]
    summary = {
        "date": date, "subject": subject,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "channels": results, "truncated": truncated,
        "n_sent": sum(r["status"] == "sent" for r in results),
        "n_failed": sum(r["status"] == "failed" for r in results),
        "n_skipped": sum(r["status"] == "skipped_not_configured" for r in results),
        "external_attempted": len(external),
        "external_sent": sum(r["status"] == "sent" for r in external),
        "meta": meta or {},
    }
    summary["overall"] = ("sent" if summary["n_failed"] == 0 and summary["n_sent"] > 0
                          and (not external or summary["external_sent"] > 0)
                          else ("local_only" if summary["n_sent"] > 0 and summary["n_failed"] == 0
                                else "failed"))
    (out_dir / f"daily_{date}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
