"""Sign-in checks for a connection that is reachable from the internet."""

import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from starlette.testclient import TestClient

from mailbridge import control, oauth, server, setup

ISSUER = "https://auth.example.org"
RESOURCE = "https://mail.example.org/gmail/mcp"
META = "/.well-known/oauth-protected-resource/gmail/mcp"
USER = "3f1c1f0e-0000-4000-8000-000000000001"
ENV = dict(
    OAUTH_ISSUER=ISSUER,
    OAUTH_RESOURCE=RESOURCE,
    OAUTH_USERS=USER,
    OAUTH_CLIENTS="claude,chatgpt",
)
BODY = {"id": 1, "jsonrpc": "2.0", "method": "tools/list", "params": {}}
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def public(key, kid="one", **extra):
    algorithm = jwt.algorithms.RSAAlgorithm
    return {
        **json.loads(algorithm.to_jwk(key.public_key())),
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        **extra,
    }


class Provider:
    """A pretend sign-in service."""

    def __init__(self):
        self.keys = [public(KEY)]
        self.issuer = ISSUER
        self.jwks_uri = ISSUER + "/jwks.json"
        self.down = False
        self.calls = []

    def __call__(self, request):
        self.calls.append(request.url.path)
        if self.down:
            raise httpx.ConnectError("down")
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200, json=dict(issuer=self.issuer, jwks_uri=self.jwks_uri)
            )
        if request.url.path == "/jwks.json":
            return httpx.Response(200, json=dict(keys=self.keys))
        return httpx.Response(404)


def token(key=KEY, kid="one", typ="at+jwt", alg="RS256", drop=(), **claims):
    now = int(time.time())
    body = dict(
        iss=ISSUER,
        aud=[RESOURCE],
        sub=USER,
        client_id="claude",
        iat=now,
        exp=now + 600,
    )
    body.update(claims)
    for name in drop:
        body.pop(name)
    return jwt.encode(body, key, algorithm=alg, headers=dict(kid=kid, typ=typ))


@pytest.fixture
def web(monkeypatch, tmp_path):
    provider = Provider()
    monkeypatch.setenv("AUDIT_DB", str(tmp_path / "db"))
    monkeypatch.setenv("MCP_BEARER_TOKEN", "s" * 48)
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(oauth, "_transport", lambda: httpx.MockTransport(provider))
    monkeypatch.setattr(server.mcp, "_session_manager", None)
    with TestClient(server.http_app(), base_url="https://mail.example.org") as client:
        client.provider = provider
        yield client


def call(web, value, path="/gmail/mcp", **headers):
    if value is not None:
        headers["Authorization"] = "Bearer " + value
    headers["Accept"] = "application/json, text/event-stream"
    return web.post(path, json=BODY, headers=headers)


def test_right_person_and_app_get_in(web):
    reply = call(web, token())
    assert reply.status_code == 200 and reply.json()["result"]["tools"]


def test_apps_are_told_where_to_sign_in(web):
    reply = call(web, None)
    assert reply.status_code == 401
    where = f'resource_metadata="https://mail.example.org{META}"'
    assert where in reply.headers["www-authenticate"]
    assert "error" not in reply.headers["www-authenticate"]
    info = web.get(META)
    assert info.status_code == 200
    assert info.json()["resource"] == RESOURCE
    assert info.json()["authorization_servers"] == [ISSUER]


NOW = int(time.time())


@pytest.mark.parametrize(
    "bad",
    [
        dict(key=OTHER),
        dict(iss="https://evil.example.org"),
        dict(iss=ISSUER + "/"),
        dict(aud=["https://mail.example.org/yahoo/mcp"]),
        dict(aud="https://mail.example.org/gmail"),
        dict(aud="claude"),
        dict(sub="someone-else"),
        dict(client_id="unknown-app"),
        dict(client_id=["claude"]),
        dict(typ="JWT"),
        dict(exp=NOW - 120, iat=NOW - 700),
        dict(iat=NOW + 600, exp=NOW + 900),
        dict(nbf=NOW + 600),
        dict(exp=NOW + 86400 * 30),
        dict(drop=["exp"]),
        dict(drop=["iat"]),
        dict(drop=["aud"]),
        dict(drop=["sub"]),
        dict(drop=["iss"]),
        dict(drop=["client_id"]),
    ],
    ids=lambda b: "-".join(f"{k}" for k in b),
)
def test_everything_else_is_refused(web, bad):
    reply = call(web, token(**bad))
    assert reply.status_code == 401
    assert 'error="invalid_token"' in reply.headers["www-authenticate"]


def test_unsigned_and_shared_secret_tokens_are_refused(web):
    now = int(time.time())
    body = dict(iss=ISSUER, aud=RESOURCE, sub=USER, client_id="claude")
    body.update(iat=now, exp=now + 600)
    head = dict(kid="one", typ="at+jwt")
    assert call(web, jwt.encode(body, None, "none", headers=head)).status_code == 401
    fake = jwt.encode(body, "x" * 64, "HS256", headers=head)
    assert call(web, fake).status_code == 401


@pytest.mark.parametrize("junk", ["", "x", "a.b.c", "é", "x" * 20000])
def test_junk_is_refused_without_a_crash(web, junk):
    headers = {"Authorization": ("Bearer " + junk).encode()}
    assert web.post("/gmail/mcp", json=BODY, headers=headers).status_code == 401


def test_two_credentials_are_refused(web):
    pair = [("Authorization", "Bearer " + token())] * 2
    assert web.post("/gmail/mcp", json=BODY, headers=pair).status_code == 401


def test_the_local_token_stops_working(web):
    assert call(web, "s" * 48).status_code == 401


def test_other_addresses_do_not_exist(web):
    for path in ("/mcp", "/", "/gmail", "/yahoo/mcp", "/gmail/mcp/x", "/docs"):
        assert call(web, token(), path).status_code == 404
    other = "/.well-known/oauth-protected-resource"
    assert web.get(other).status_code == 404
    assert web.get("/health").status_code == 200


def test_token_in_the_address_is_ignored(web):
    path = "/gmail/mcp?access_token=" + token()
    assert call(web, None, path).status_code == 401


def test_browser_pages_cannot_call_it(web):
    assert call(web, token(), Origin="https://evil.example.org").status_code == 403


def test_new_signing_keys_are_picked_up_without_flooding(web):
    assert call(web, token()).status_code == 200
    fetches = web.provider.calls.count("/jwks.json")
    for i in range(20):
        assert call(web, token(kid=f"made-up-{i}")).status_code == 401
    assert web.provider.calls.count("/jwks.json") <= fetches + 1


def test_rotated_key(web, monkeypatch):
    assert call(web, token()).status_code == 200
    web.provider.keys = [public(OTHER, "two")]
    now = time.monotonic()
    monkeypatch.setattr(oauth, "_clock", lambda: now + 60)
    assert call(web, token(OTHER, "two")).status_code == 200
    assert call(web, token()).status_code == 401


def test_sign_in_service_down(web, monkeypatch):
    web.provider.down = True
    assert call(web, token()).status_code == 503
    now = time.monotonic()
    web.provider.down = False
    monkeypatch.setattr(oauth, "_clock", lambda: now + 60)
    assert call(web, token()).status_code == 200
    web.provider.down = True
    monkeypatch.setattr(oauth, "_clock", lambda: now + 120)
    assert call(web, token()).status_code == 200
    monkeypatch.setattr(oauth, "_clock", lambda: now + 7200)
    assert call(web, token()).status_code == 503


@pytest.mark.parametrize(
    "change",
    [
        dict(issuer="https://evil.example.org"),
        dict(jwks_uri="http://auth.example.org/jwks.json"),
        dict(keys="nope"),
    ],
)
def test_wrong_provider_details_are_refused(web, change):
    for k, v in change.items():
        setattr(web.provider, k, v)
    assert call(web, token()).status_code == 503


def test_weak_or_wrong_keys_are_ignored(web):
    small = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    web.provider.keys = [public(small), public(OTHER, "enc", use="enc"), "junk"]
    assert call(web, token(OTHER, "enc")).status_code == 401
    assert call(web, token(small)).status_code == 401


def test_elliptic_keys_work(web):
    key = ec.generate_private_key(ec.SECP256R1())
    row = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    web.provider.keys = [{**row, "kid": "ec", "use": "sig", "alg": "ES256"}]
    assert call(web, token(key, "ec", alg="ES256")).status_code == 200


def test_refusals_are_logged_without_the_token(web, caplog):
    value = token(client_id="unknown-app")
    call(web, value)
    assert "Sign-in refused" in caplog.text and value not in caplog.text


@pytest.mark.parametrize(
    "change",
    [
        dict(OAUTH_USERS=""),
        dict(OAUTH_CLIENTS=""),
        dict(OAUTH_ISSUER=""),
        dict(OAUTH_RESOURCE=""),
        dict(OAUTH_ISSUER="http://auth.example.org"),
        dict(OAUTH_RESOURCE="http://mail.example.org/gmail/mcp"),
        dict(OAUTH_RESOURCE="https://mail.example.org/gmail"),
        dict(OAUTH_RESOURCE="https://mail.example.org/gmail/mcp?x=1"),
        dict(OAUTH_RESOURCE="https://a@mail.example.org/gmail/mcp"),
        dict(OAUTH_USERS="*"),
        dict(OAUTH_CLIENTS="claude,,chatgpt"),
    ],
)
def test_partial_or_unsafe_settings_do_not_start(change):
    with pytest.raises(ValueError):
        oauth.settings({**ENV, **change})


def test_off_by_default():
    assert oauth.settings({}) is None


@pytest.fixture
def saved(tmp_path):
    p = tmp_path / "profile"
    setup.create(p, "demo@example.invalid", "fixture", 48121, set())
    return p


def test_profile_keeps_and_removes_web_access(saved):
    setup.web_access(saved, ISSUER, RESOURCE, [USER], ["claude"])
    assert setup.profile(saved)["OAUTH_CLIENTS"] == "claude"
    setup.configure(saved, {"ALLOW_HTML_READ"})
    assert setup.profile(saved)["OAUTH_RESOURCE"] == RESOURCE
    setup.web_access(saved)
    assert not [k for k in setup.profile(saved) if k.startswith("OAUTH_")]
    with pytest.raises(ValueError):
        setup.web_access(saved, ISSUER, RESOURCE, [], ["claude"])


def test_setup_questions(saved, monkeypatch, capsys):
    answers = iter([ISSUER, RESOURCE, USER, "claude, chatgpt", "y"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    control.choose_web_access(saved)
    assert setup.profile(saved)["OAUTH_CLIENTS"] == "claude,chatgpt"
    monkeypatch.setattr("builtins.input", lambda *_: "")
    control.choose_web_access(saved)
    assert "OAUTH_ISSUER" not in setup.profile(saved)
