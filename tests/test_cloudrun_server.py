"""Tests for the WeChat Cloud Hosting authentication shell."""
from email.message import Message
import sys

import pytest

sys.path.insert(0, ".")

import cloudrun_server as cloud  # noqa: E402


def _headers(**values):
    headers = Message()
    for key, value in values.items():
        headers[key.replace("_", "-")] = value
    return headers


def _handler(headers, body=None):
    handler = object.__new__(cloud.WeChatCloudRunHandler)
    handler.headers = headers
    handler.responses = []
    handler._send_json = lambda payload, status=200: handler.responses.append(
        (status, payload)
    )
    handler._read_json_body = lambda: body
    return handler


@pytest.fixture(autouse=True)
def _clear_identity_env(monkeypatch):
    monkeypatch.delenv("WX_ADMIN_OPENIDS", raising=False)
    monkeypatch.delenv("DASHBOARD_AUTH_PASSWORD", raising=False)
    monkeypatch.setenv("WX_APPID", cloud.DEFAULT_APPID)


def test_split_openids_ignores_blanks():
    assert cloud._split_openids("one, two, ,three") == {"one", "two", "three"}


def test_wechat_identity_supports_resource_reuse_headers():
    identity = cloud._wechat_identity(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_FROM_APPID="from-app",
            X_WX_APPID="owner-app",
            X_WX_FROM_OPENID="from-user",
            X_WX_OPENID="owner-user",
            X_WX_ENV="prod-env",
        )
    )
    assert identity == {
        "source": "wx-cloud",
        "appid": "from-app",
        "openid": "from-user",
        "env": "prod-env",
    }


def test_health_check_does_not_require_wechat_headers():
    handler = _handler(_headers())
    assert handler._authorize("/healthz") is True
    assert handler.responses == []


def test_non_wechat_request_is_rejected():
    handler = _handler(_headers())
    assert handler._authorize("/api/dashboard") is False
    assert handler.responses[0][0] == 401


def test_whoami_returns_openid_before_allowlist():
    handler = _handler(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_APPID=cloud.DEFAULT_APPID,
            X_WX_OPENID="manager-openid",
            X_WX_ENV="prod-env",
        )
    )
    assert handler._authorize("/api/whoami") is False
    assert handler.responses == [
        (
            200,
            {
                "appid": cloud.DEFAULT_APPID,
                "openid": "manager-openid",
                "env": "prod-env",
            },
        )
    ]


def test_allowlisted_manager_can_access_dashboard(monkeypatch):
    monkeypatch.setenv("WX_ADMIN_OPENIDS", "other,manager-openid")
    handler = _handler(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_APPID=cloud.DEFAULT_APPID,
            X_WX_OPENID="manager-openid",
        )
    )
    assert handler._authorize("/api/dashboard") is True
    assert handler.responses == []


def test_unlisted_user_is_rejected(monkeypatch):
    monkeypatch.setenv("WX_ADMIN_OPENIDS", "manager-openid")
    handler = _handler(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_APPID=cloud.DEFAULT_APPID,
            X_WX_OPENID="unknown",
        )
    )
    assert handler._authorize("/api/dashboard") is False
    assert handler.responses[0][0] == 403
    assert handler.responses[0][1]["openid"] == "unknown"


def test_password_token_allows_unlisted_user(monkeypatch):
    monkeypatch.setenv("WX_ADMIN_OPENIDS", "manager-openid")
    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "test-password")
    handler = _handler(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_APPID=cloud.DEFAULT_APPID,
            X_WX_OPENID="guest-openid",
            X_DASHBOARD_TOKEN=cloud._access_token("guest-openid"),
        )
    )
    assert handler._authorize("/api/dashboard") is True
    assert handler.responses == []


def test_unlock_endpoint_only_requires_wechat_identity(monkeypatch):
    handler = _handler(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_APPID=cloud.DEFAULT_APPID,
            X_WX_OPENID="guest-openid",
        )
    )
    assert handler._authorize("/api/unlock") is True


def test_access_token_is_empty_without_password():
    """An unset password must not yield a token that matches an empty header."""
    assert cloud._access_token("guest-openid") == ""


def test_password_token_channel_disabled_when_password_unset():
    handler = _handler(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_APPID=cloud.DEFAULT_APPID,
            X_WX_OPENID="guest-openid",
            X_DASHBOARD_TOKEN="",
        )
    )
    assert handler._authorize("/api/dashboard") is False
    assert handler.responses[0][0] == 403


def test_unlock_rejected_when_password_unset():
    handler = _handler(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_APPID=cloud.DEFAULT_APPID,
            X_WX_OPENID="guest-openid",
        ),
        body={"password": ""},
    )
    handler._handle_unlock()
    assert handler.responses == [(403, {"error": "未启用密码访问"})]


def test_unlock_rejects_wrong_password(monkeypatch):
    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "test-password")
    handler = _handler(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_APPID=cloud.DEFAULT_APPID,
            X_WX_OPENID="guest-openid",
        ),
        body={"password": "wrong"},
    )
    handler._handle_unlock()
    assert handler.responses[0][0] == 403
    assert handler.responses[0][1]["error"] == "访问密码错误"


def test_unlock_returns_token_for_correct_password(monkeypatch):
    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "test-password")
    handler = _handler(
        _headers(
            X_WX_SOURCE="wx-cloud",
            X_WX_APPID=cloud.DEFAULT_APPID,
            X_WX_OPENID="guest-openid",
        ),
        body={"password": "test-password"},
    )
    handler._handle_unlock()
    assert handler.responses[0][0] == 200
    assert handler.responses[0][1]["accessToken"] == cloud._access_token("guest-openid")


def test_default_appid_is_not_a_real_identifier():
    """Guard against a real AppID being reintroduced into the public repo."""
    assert cloud.DEFAULT_APPID == "wx" + "0" * 16
