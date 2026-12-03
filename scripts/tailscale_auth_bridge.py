#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tailnet login bridge: set DSH auth cookie for the Tailscale hostname."""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.server
import json
import re
import socketserver
import threading
import time
from pathlib import Path

HOST = "quant-dragon.tail531a3c.ts.net"
TARGET = f"https://{HOST}/"
SECRET_FILE = Path.home() / ".dsh" / ".credentials.yaml"


def _secret() -> bytes:
    for line in SECRET_FILE.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*secret:\s*(\S+)", line)
        if m:
            s = m.group(1)
            return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    raise RuntimeError("no secret")


def _token(authority: str) -> str:
    now = int(time.time() * 1000)
    payload = {"version": 1, "authority": authority, "issuedAt": now, "expiresAt": now + 30 * 86400 * 1000}
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(hmac.new(_secret(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    name = "dsh-auth-" + base64.urlsafe_b64encode(hashlib.sha256(authority.encode()).digest()).decode().rstrip("=")
    return name + "=v1." + body + "." + sig


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        cookies = [_token(HOST), _token(HOST + ":443")]
        self.send_response(302)
        for c in cookies:
            self.send_header("Set-Cookie", c + f"; Domain=.{HOST.split('.', 1)[1]}; Path=/; Max-Age=2592000; Secure; HttpOnly; SameSite=Lax")
        self.send_header("Location", TARGET)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def log_message(self, fmt, *args):
        print("bridge", fmt % args, flush=True)


with socketserver.TCPServer(("127.0.0.1", 8766), H) as s:
    print(f"tailnet bridge http://127.0.0.1:8766/ -> {TARGET}", flush=True)
    s.serve_forever()
