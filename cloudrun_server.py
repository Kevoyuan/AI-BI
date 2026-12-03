"""WeChat Cloud Hosting entry point for the retail dashboard API.

This is a thin authentication shell around :class:`DashboardHandler`: WeChat
Cloud Hosting injects identity headers (``X-WX-OPENID`` and friends) for every
request that arrives through a mini program, and this layer turns those headers
into an allowlist / shared-password check before any business data is served.

Anonymous deployment note: ``DEFAULT_APPID`` and the shared password are
placeholders. Set ``WX_APPID`` and ``DASHBOARD_AUTH_PASSWORD`` explicitly in the
cloud environment. An empty password disables the password channel entirely
rather than accepting an empty match.
"""

from __future__ import annotations

import logging
import os
import hashlib
import hmac
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse

from modules import ai_jobs
from modules.dashboard_cache import start_background_prewarm
from web_dashboard_server import DashboardHandler


# Placeholder. Override with WX_APPID in the cloud environment; leaving it as-is
# means no real mini program can match, which fails closed.
DEFAULT_APPID = "wx0000000000000000"


def _access_password() -> str:
    """Shared password for the token unlock flow.

    Empty string means the password channel is disabled — never treat an unset
    password as "matches everything".
    """
    return os.getenv("DASHBOARD_AUTH_PASSWORD", "").strip()


def _access_token(openid: str) -> str:
    """Derive a per-user bearer token so one password does not leak between users."""
    password = _access_password()
    if not password or not openid:
        return ""
    return hmac.new(
        password.encode("utf-8"),
        f"wechat:{openid}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _split_openids(value: str) -> set[str]:
    return {item.strip() for item in value.split(",") if item.strip()}


def _wechat_identity(headers) -> dict[str, str]:
    """Extract identity headers injected by WeChat Cloud Hosting.

    Both the resource-reuse headers (``X-WX-FROM-*``) and the direct headers are
    accepted so the same code works for shared and dedicated environments.
    """
    return {
        "source": headers.get("X-WX-SOURCE", ""),
        "appid": headers.get("X-WX-FROM-APPID", "")
        or headers.get("X-WX-APPID", ""),
        "openid": headers.get("X-WX-FROM-OPENID", "")
        or headers.get("X-WX-OPENID", ""),
        "env": headers.get("X-WX-ENV", ""),
    }


class WeChatCloudRunHandler(DashboardHandler):
    """Protect business data with WeChat identity and an admin allowlist."""

    def _authorize(self, path: str) -> bool:
        if path == "/healthz":
            return True

        identity = _wechat_identity(self.headers)
        expected_appid = os.getenv("WX_APPID", DEFAULT_APPID).strip()
        if not identity["source"]:
            self._send_json(
                {"error": "请通过微信小程序访问此服务"}, status=401
            )
            return False
        if expected_appid and identity["appid"] != expected_appid:
            self._send_json({"error": "小程序身份不匹配"}, status=403)
            return False
        if not identity["openid"]:
            self._send_json({"error": "未获取到微信用户身份"}, status=401)
            return False

        if path == "/api/whoami":
            # Intentionally pre-allowlist: a user needs to see their own OpenID
            # in order to ask an admin to add it.
            self._send_json(
                {
                    "appid": identity["appid"],
                    "openid": identity["openid"],
                    "env": identity["env"],
                }
            )
            return False

        if path == "/api/unlock":
            return True

        allowed = _split_openids(os.getenv("WX_ADMIN_OPENIDS", ""))
        supplied_token = self.headers.get("X-DASHBOARD-TOKEN", "")
        password_access = bool(supplied_token) and hmac.compare_digest(
            supplied_token, _access_token(identity["openid"])
        )
        allowlisted = "*" in allowed or identity["openid"] in allowed
        if not allowlisted and not password_access:
            self._send_json(
                {
                    "error": "当前微信没有经营数据访问权限",
                    "openid": identity["openid"],
                    "hint": "将此 OpenID 交给管理员加入 WX_ADMIN_OPENIDS",
                },
                status=403,
            )
            return False
        return True

    def _handle_unlock(self) -> None:
        identity = _wechat_identity(self.headers)
        body = self._read_json_body()
        if body is None:
            return
        supplied = str(body.get("password") or "")
        expected = _access_password()
        if not expected:
            self._send_json({"error": "未启用密码访问"}, status=403)
            return
        if not hmac.compare_digest(supplied, expected):
            self._send_json({"error": "访问密码错误"}, status=403)
            return
        self._send_json({"accessToken": _access_token(identity["openid"])})

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if self._authorize(path):
            super().do_GET()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if self._authorize(path):
            if path == "/api/unlock":
                self._handle_unlock()
            else:
                super().do_POST()


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    log = logging.getLogger("dashboard")
    port = int(os.getenv("PORT", "80"))

    if os.getenv("DISABLE_STARTUP_PREWARM", "").strip() not in ("1", "true"):
        # Warm the current month / today / week payloads in the background so
        # the first /api/dashboard call does not have to pay for a PosPal
        # download inside WeChat's ~15s callContainer budget.
        start_background_prewarm()
    # A replica that was killed mid-answer leaves its job record behind; the
    # job is only reachable from this process's memory, so sweep the shared
    # store at boot instead of letting orphan files accumulate.
    ai_jobs.purge_store()
    server = ThreadingHTTPServer(("0.0.0.0", port), WeChatCloudRunHandler)
    log.info("WeChat Cloud Hosting listening on :%d", port)
    server.serve_forever()


if __name__ == "__main__":
    main()
