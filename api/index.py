"""Vercel entry point for the protected retail dashboard with web-based single password login."""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.cookies
import json
import os
import urllib.parse

# Vercel's filesystem is read-only outside /tmp. Keep the report cache usable
# for warm function instances without attempting to write into the deployment.
os.environ.setdefault("POSPAL_REPORT_CACHE_DIR", "/tmp/pospal-months")

from web_dashboard_server import DashboardHandler, MAX_REQUEST_BODY_BYTES

COOKIE_NAME = "retail_bi_auth"
# Domain-separation prefix only. The effective signing key is derived per
# deployment (see _auth_secret) — no secret is baked into the repository.
_SECRET_PREFIX = b"retail-bi-dashboard-cookie-v1"


def _auth_secret(password: str) -> bytes:
    """Return the cookie-signing key for the current deployment.

    ``DASHBOARD_AUTH_SECRET`` wins when set; otherwise the key is derived from
    the access password so a single-secret deployment still works. Deriving it
    means rotating the password also invalidates every issued cookie.
    """
    configured = os.environ.get("DASHBOARD_AUTH_SECRET", "").strip()
    if configured:
        return configured.encode("utf-8")
    return _SECRET_PREFIX + b":" + password.encode("utf-8")


def _make_auth_token(password: str) -> str:
    """Derive the cookie/bearer token. Empty password yields no token at all."""
    if not password:
        return ""
    return hmac.new(
        _auth_secret(password), password.encode("utf-8"), hashlib.sha256
    ).hexdigest()


LOGIN_HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <title>访问认证 — AI-BI</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,600;9..144,700&family=Inter+Tight:wght@400;500;600&family=JetBrains+Mono:wght@500&display=swap" />
  <style>
    :root {
      --bg: #F8F5EF;
      --panel: #FFFDF9;
      --ink: #231F1B;
      --ink-soft: #564C42;
      --muted: #857A6D;
      --gold: #98651A;
      --gold-soft: #7C5113;
      --line: #D8CFC2;
      --line-soft: #E8E1D7;
      --carmine: #A84C3A;
      --sans: "Inter Tight", -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif;
      --serif: "Fraunces", "Songti SC", Georgia, serif;
      --mono: "JetBrains Mono", monospace;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      min-height: 100dvh;
      background: radial-gradient(900px 600px at 50% 0%, #FFFDF8 0%, transparent 70%), var(--bg);
      color: var(--ink);
      font-family: var(--sans);
      display: flex;
      align-items: center;
      justify-content: center;
      padding: max(20px, env(safe-area-inset-top, 20px)) 20px max(20px, env(safe-area-inset-bottom, 20px));
    }
    .card {
      width: 100%;
      max-width: 400px;
      background: var(--panel);
      border: 1px solid rgba(200, 155, 60, 0.35);
      border-radius: 24px;
      padding: 36px 28px 32px;
      box-shadow: 0 20px 50px rgba(57, 43, 26, 0.08), 0 4px 12px rgba(57, 43, 26, 0.04);
      display: flex;
      flex-direction: column;
      align-items: center;
      text-align: center;
      position: relative;
    }
    .card::before {
      content: "";
      position: absolute;
      top: 0; left: 0; right: 0;
      height: 4px;
      border-radius: 24px 24px 0 0;
      background: linear-gradient(90deg, #a47124 0%, #7c5113 100%);
    }
    .brand-mark {
      width: 48px;
      height: 48px;
      border-radius: 50%;
      background: rgba(152, 101, 26, 0.08);
      border: 1px solid rgba(152, 101, 26, 0.2);
      display: flex;
      align-items: center;
      justify-content: center;
      color: var(--gold);
      font-size: 24px;
      margin-bottom: 14px;
    }
    .brand-kicker {
      font-family: var(--mono);
      font-size: 9.5px;
      font-weight: 600;
      color: var(--gold-soft);
      letter-spacing: 0.16em;
      text-transform: uppercase;
      margin-bottom: 6px;
    }
    h1 {
      font-family: var(--serif);
      font-size: 24px;
      font-weight: 700;
      color: var(--ink);
      margin-bottom: 6px;
      letter-spacing: -0.02em;
    }
    p.desc {
      font-size: 13.5px;
      color: var(--muted);
      line-height: 1.45;
      margin-bottom: 24px;
    }
    .error-msg {
      width: 100%;
      background: rgba(168, 76, 58, 0.08);
      border: 1px solid rgba(168, 76, 58, 0.25);
      border-radius: 12px;
      padding: 10px 14px;
      font-size: 13px;
      color: var(--carmine);
      font-weight: 500;
      margin-bottom: 18px;
      text-align: center;
    }
    form {
      width: 100%;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .input-wrap {
      position: relative;
      width: 100%;
    }
    input[type="password"] {
      width: 100%;
      height: 52px;
      background: #FFFFFF;
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 0 16px;
      font-size: 16px;
      font-family: inherit;
      color: var(--ink);
      outline: none;
      transition: border-color 0.18s, box-shadow 0.18s;
      box-shadow: inset 0 1px 3px rgba(0,0,0,0.03);
    }
    input[type="password"]:focus {
      border-color: var(--gold);
      box-shadow: 0 0 0 3px rgba(152, 101, 26, 0.15);
    }
    button[type="submit"] {
      width: 100%;
      height: 52px;
      background: linear-gradient(135deg, #a47124 0%, #7c5113 100%);
      color: #FFF9EF;
      border: none;
      border-radius: 14px;
      font-size: 15px;
      font-weight: 600;
      font-family: inherit;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      box-shadow: 0 6px 18px rgba(124, 81, 19, 0.3);
      transition: transform 0.15s, box-shadow 0.15s;
      -webkit-tap-highlight-color: transparent;
    }
    button[type="submit"]:active {
      transform: scale(0.98);
      box-shadow: 0 2px 8px rgba(124, 81, 19, 0.2);
    }
    .footer-note {
      margin-top: 24px;
      font-size: 11.5px;
      color: var(--muted);
      font-family: var(--mono);
    }
    @media (prefers-color-scheme: dark) {
      body {
        --bg: #0d0d0d;
        --panel: #181614;
        --ink: #eee9e1;
        --ink-soft: #d0c7bb;
        --muted: #aaa094;
        --line: #3a342d;
        --line-soft: #2b2722;
        background: #0d0d0d;
      }
      input[type="password"] {
        background: #24211d;
        border-color: #3a342d;
        color: #eee9e1;
      }
    }
  </style>
</head>
<body>
  <div class="card">
    <div class="brand-mark" aria-hidden="true">✦</div>
    <span class="brand-kicker">Retail · BI</span>
    <h1>门店经营看板</h1>
    <p class="desc">请输入访问密码以解锁实时数据与 AI 助手</p>
    __ERROR_PLACEHOLDER__
    <form method="POST" action="/login">
      <div class="input-wrap">
        <input type="password" name="password" placeholder="请输入访问密码" required autofocus autocomplete="current-password" />
      </div>
      <button type="submit">
        <span>解锁进入</span>
        <span aria-hidden="true">→</span>
      </button>
    </form>
    <p class="footer-note">AI-BI · 零售数据平台</p>
  </div>
</body>
</html>
"""


class handler(DashboardHandler):
    """Serve the dashboard with web-based single-password authentication."""

    def _get_password(self) -> str:
        """Access password. Empty means auth is unconfigured, which fails closed."""
        return os.environ.get("DASHBOARD_AUTH_PASSWORD", "").strip()

    def _is_authenticated(self) -> bool:
        password = self._get_password()
        if not password:
            return False
        expected_token = _make_auth_token(password)

        # 1. Check Cookie
        cookie_header = self.headers.get("Cookie", "")
        if cookie_header:
            try:
                cookies = http.cookies.SimpleCookie(cookie_header)
                if COOKIE_NAME in cookies:
                    val = cookies[COOKIE_NAME].value
                    if hmac.compare_digest(val, expected_token):
                        return True
            except Exception:
                pass

        # 2. Check Authorization Header (for API / curl scripts)
        supplied = self.headers.get("Authorization", "")
        if supplied:
            if supplied.startswith("Basic "):
                try:
                    decoded = base64.b64decode(supplied[6:].strip()).decode("utf-8", errors="ignore")
                    if ":" in decoded:
                        _, _, supplied_pass = decoded.partition(":")
                    else:
                        supplied_pass = decoded
                    if hmac.compare_digest(supplied_pass, password):
                        return True
                except Exception:
                    pass
            elif supplied.startswith("Bearer "):
                token = supplied[7:].strip()
                # Only the derived token is accepted. Comparing against the raw
                # password here would let the password double as a bearer token.
                if hmac.compare_digest(token, expected_token):
                    return True

        return False

    def _render_login_page(self, error: str = "", status: int = 200) -> None:
        err_html = f'<div class="error-msg">{error}</div>' if error else ""
        body = LOGIN_HTML_TEMPLATE.replace("__ERROR_PLACEHOLDER__", err_html).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed_path = urllib.parse.urlparse(self.path).path

        if parsed_path == "/login":
            if self._is_authenticated():
                self.send_response(303)
                self.send_header("Location", "/")
                self.end_headers()
                return
            self._render_login_page()
            return

        if parsed_path == "/logout":
            self.send_response(303)
            self.send_header("Set-Cookie", f"{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax")
            self.send_header("Location", "/login")
            self.end_headers()
            return

        if not self._is_authenticated():
            if parsed_path.startswith("/api/"):
                self._send_json({"error": "Authentication required", "loginUrl": "/login"}, status=401)
                return
            # Serve the login page directly for unauthenticated web requests
            self._render_login_page(status=200)
            return

        super().do_GET()

    def do_POST(self) -> None:
        parsed_path = urllib.parse.urlparse(self.path).path

        if parsed_path in ("/login", "/api/login"):
            raw_length = self.headers.get("Content-Length", "0") or "0"
            try:
                content_length = int(raw_length)
            except (TypeError, ValueError):
                self._send_json({"error": "invalid Content-Length"}, status=400)
                return
            if content_length < 0:
                self._send_json({"error": "invalid Content-Length"}, status=400)
                return
            if content_length > MAX_REQUEST_BODY_BYTES:
                self._send_json(
                    {"error": f"request body exceeds {MAX_REQUEST_BODY_BYTES} bytes"},
                    status=413,
                )
                return
            body_bytes = self.rfile.read(content_length) if content_length > 0 else b""
            content_type = self.headers.get("Content-Type", "")

            password_input = ""
            if "application/json" in content_type:
                try:
                    data = json.loads(body_bytes.decode("utf-8"))
                    password_input = str(data.get("password", ""))
                except Exception:
                    password_input = ""
            else:
                try:
                    params = urllib.parse.parse_qs(body_bytes.decode("utf-8"))
                    password_input = params.get("password", [""])[0]
                except Exception:
                    password_input = ""

            password = self._get_password()
            if not password:
                # Fail closed: an unset password must not authenticate an empty
                # submission.
                if "application/json" in content_type:
                    self._send_json(
                        {"error": "服务未配置访问密码"}, status=503
                    )
                else:
                    self._render_login_page(
                        error="服务未配置访问密码，请在环境中设置 DASHBOARD_AUTH_PASSWORD",
                        status=503,
                    )
                return
            if password_input and hmac.compare_digest(password_input, password):
                token = _make_auth_token(password)
                cookie_val = (
                    f"{COOKIE_NAME}={token}; Path=/; Max-Age=2592000; "
                    "HttpOnly; Secure; SameSite=Lax"
                )
                if "application/json" in content_type or self.headers.get("Accept", "").startswith("application/json"):
                    self.send_response(200)
                    self.send_header("Set-Cookie", cookie_val)
                    self._send_json({"ok": True})
                else:
                    self.send_response(303)
                    self.send_header("Set-Cookie", cookie_val)
                    self.send_header("Location", "/")
                    self.end_headers()
                return

            if "application/json" in content_type:
                self._send_json({"error": "密码错误，请重试"}, status=401)
            else:
                self._render_login_page(error="密码错误，请重新输入", status=401)
            return

        if not self._is_authenticated():
            self._send_json({"error": "Authentication required"}, status=401)
            return

        super().do_POST()
