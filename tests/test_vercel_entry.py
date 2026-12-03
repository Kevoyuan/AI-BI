"""Tests for the Vercel entry point's single-password authentication."""
import importlib.util
import io
import pathlib
import sys
from email.message import Message

import pytest

sys.path.insert(0, ".")

_SPEC = importlib.util.spec_from_file_location(
    "vercel_api_index",
    pathlib.Path(__file__).resolve().parent.parent / "api" / "index.py",
)
api = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(api)


def _headers(**values):
    headers = Message()
    for key, value in values.items():
        headers[key.replace("_", "-")] = value
    return headers


def _handler(headers=None, body=b"", path="/login"):
    handler = object.__new__(api.handler)
    handler.headers = headers or _headers()
    handler.path = path
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    handler.responses = []
    handler.sent_headers = []
    handler._send_json = lambda payload, status=200: handler.responses.append(
        (status, payload)
    )
    handler.send_response = lambda status: handler.responses.append((status, None))
    handler.send_header = lambda key, value: handler.sent_headers.append((key, value))
    handler.end_headers = lambda: None
    handler._render_login_page = lambda error="", status=200: handler.responses.append(
        (status, {"loginPage": error})
    )
    return handler


@pytest.fixture(autouse=True)
def _clear_auth_env(monkeypatch):
    monkeypatch.delenv("DASHBOARD_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("DASHBOARD_AUTH_SECRET", raising=False)


def test_token_is_empty_without_password():
    assert api._make_auth_token("") == ""


def test_token_changes_when_password_rotates(monkeypatch):
    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "password-a")
    first = api._make_auth_token("password-a")
    second = api._make_auth_token("password-b")
    assert first and second and first != second


def test_explicit_secret_overrides_derived_key(monkeypatch):
    monkeypatch.setenv("DASHBOARD_AUTH_SECRET", "explicit-secret")
    with_secret = api._make_auth_token("password-a")
    monkeypatch.delenv("DASHBOARD_AUTH_SECRET")
    derived = api._make_auth_token("password-a")
    assert with_secret != derived


def test_unconfigured_password_never_authenticates():
    handler = _handler()
    assert handler._is_authenticated() is False


def test_cookie_token_authenticates(monkeypatch):
    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "test-password")
    token = api._make_auth_token("test-password")
    handler = _handler(
        _headers(Cookie=f"{api.COOKIE_NAME}={token}")
    )
    assert handler._is_authenticated() is True


def test_bearer_accepts_derived_token_only(monkeypatch):
    """The raw password must not double as a bearer token."""
    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "test-password")
    token = api._make_auth_token("test-password")

    good = _handler(_headers(Authorization=f"Bearer {token}"))
    assert good._is_authenticated() is True

    bad = _handler(_headers(Authorization="Bearer test-password"))
    assert bad._is_authenticated() is False


def test_basic_auth_accepts_only_the_password(monkeypatch):
    import base64

    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "test-password")
    encoded = base64.b64encode(b"user:test-password").decode()
    handler = _handler(_headers(Authorization=f"Basic {encoded}"))
    assert handler._is_authenticated() is True

    wrong = base64.b64encode(b"user:nope").decode()
    assert _handler(_headers(Authorization=f"Basic {wrong}"))._is_authenticated() is False


def test_login_rejected_when_password_unconfigured():
    handler = _handler(
        _headers(Content_Type="application/json", Content_Length="15"),
        body=b'{"password":""}',
    )
    handler.do_POST()
    assert handler.responses[0][0] == 503


def test_successful_login_sets_hardened_cookie(monkeypatch):
    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "test-password")
    payload = b'{"password":"test-password"}'
    handler = _handler(
        _headers(Content_Type="application/json", Content_Length=str(len(payload))),
        body=payload,
    )
    handler.do_POST()

    assert handler.responses[0][0] == 200
    cookie = dict(handler.sent_headers)["Set-Cookie"]
    assert api.COOKIE_NAME in cookie
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=Lax" in cookie


def test_login_with_wrong_password_is_rejected(monkeypatch):
    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "test-password")
    payload = b'{"password":"wrong"}'
    handler = _handler(
        _headers(Content_Type="application/json", Content_Length=str(len(payload))),
        body=payload,
    )
    handler.do_POST()
    assert handler.responses[0][0] == 401


def test_oversized_login_body_is_rejected(monkeypatch):
    monkeypatch.setenv("DASHBOARD_AUTH_PASSWORD", "test-password")
    handler = _handler(
        _headers(
            Content_Type="application/json",
            Content_Length=str(api.MAX_REQUEST_BODY_BYTES + 1),
        )
    )
    handler.do_POST()
    assert handler.responses[0][0] == 413


def test_invalid_content_length_is_rejected():
    handler = _handler(_headers(Content_Type="application/json", Content_Length="abc"))
    handler.do_POST()
    assert handler.responses[0][0] == 400
