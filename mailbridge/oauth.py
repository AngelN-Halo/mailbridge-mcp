"""Sign-in for a connection that is reachable from the internet.

A separate sign-in service, such as Authelia, checks the person. MailBridge only
accepts short-lived access tokens that service signed for this exact address, for a
listed person, through a listed app. The local client token doesn't work here.
"""

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
import jwt
from starlette.responses import JSONResponse

log = logging.getLogger("mailbridge.oauth")
NAMES = ("OAUTH_ISSUER", "OAUTH_RESOURCE", "OAUTH_USERS", "OAUTH_CLIENTS")
ALGORITHMS = {"RS256": "RSA", "PS256": "RSA", "ES256": "EC"}
URL = r"https://[a-z0-9.-]+(:\d{1,5})?(/[A-Za-z0-9_-]+)*"
CLAIMS = ["iss", "aud", "sub", "exp", "iat", "client_id"]
LEEWAY = 30
MAX_LIFE = 3600
MAX_TOKEN = 8192
MAX_REPLY = 256_000
KEYS_FRESH = 300  # look for replaced keys after this
KEYS_USABLE = 3600  # stop trusting saved keys after this
RETRY = 30  # at most one early lookup in this time


class Unavailable(Exception):
    """The sign-in service can't be reached, so nobody can be checked."""


class Refused(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    issuer: str
    resource: str
    users: frozenset
    clients: frozenset

    @property
    def path(self):
        return urlsplit(self.resource).path

    @property
    def metadata_path(self):
        return "/.well-known/oauth-protected-resource" + self.path

    @property
    def metadata_url(self):
        return self.resource.removesuffix(self.path) + self.metadata_path


def settings(env=None):
    """None when web access is off. Anything incomplete is an error."""
    env = os.environ if env is None else env
    issuer, resource, users, clients = (env.get(name, "") for name in NAMES)
    if not any((issuer, resource, users, clients)):
        return None
    if not re.fullmatch(URL + "/?", issuer):
        raise ValueError("Use the https address of your sign-in service")
    if not re.fullmatch(URL, resource) or not resource.endswith("/mcp"):
        raise ValueError("Use an https address ending in /mcp for this connection")
    for value in (users, clients):
        if not re.fullmatch(r"[A-Za-z0-9._~-]+(,[A-Za-z0-9._~-]+)*", value):
            raise ValueError("List each allowed person and app, separated by commas")
    return Settings(
        issuer, resource, frozenset(users.split(",")), frozenset(clients.split(","))
    )


def _transport():
    return None  # replaced in tests


def _clock():
    return time.monotonic()


class Verifier:
    def __init__(self, config):
        self.config = config
        self.keys = None
        self.loaded = self.tried = float("-inf")
        self.lock = asyncio.Lock()

    async def _get(self, client, url):
        async with client.stream("GET", url) as reply:
            if reply.status_code != 200:
                raise ValueError("unexpected reply")
            body = b""
            async for part in reply.aiter_bytes():
                body += part
                if len(body) > MAX_REPLY:
                    raise ValueError("reply too large")
        return httpx.Response(200, content=body).json()

    async def _load(self):
        issuer = self.config.issuer
        async with httpx.AsyncClient(
            transport=_transport(), timeout=5, follow_redirects=False
        ) as client:
            about = await self._get(
                client, issuer.rstrip("/") + "/.well-known/openid-configuration"
            )
            if about["issuer"] != issuer:
                raise ValueError("different issuer")
            if not re.fullmatch(r"https://[^\s@#]+", about["jwks_uri"]):
                raise ValueError("unsafe key address")
            rows = (await self._get(client, about["jwks_uri"]))["keys"]
        if not isinstance(rows, list):
            raise ValueError("no keys")
        keys = {}
        for row in rows:
            try:
                alg = row.get("alg") or {"RSA": "RS256", "EC": "ES256"}[row["kty"]]
                if row.get("use", "sig") != "sig" or ALGORITHMS[alg] != row["kty"]:
                    continue
                key = jwt.PyJWK(row, algorithm=alg)
                if row["kty"] == "RSA" and key.key.key_size < 2048:
                    continue
                keys[row["kid"]] = (alg, key.key)
            except (AttributeError, KeyError, TypeError, ValueError, jwt.PyJWTError):
                continue
        return keys

    async def _key(self, kid):
        async with self.lock:
            now = _clock()
            stale = now - self.loaded > KEYS_FRESH
            unknown = self.keys is None or kid not in self.keys
            if (stale or unknown) and now - self.tried >= RETRY:
                self.tried = now
                try:
                    self.keys = await self._load()
                    self.loaded = now
                except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                    log.warning("Sign-in service problem: %s", type(exc).__name__)
            if self.keys is None or now - self.loaded > KEYS_USABLE:
                raise Unavailable
            if kid not in self.keys:
                raise Refused("unknown signing key")
            return self.keys[kid]

    async def check(self, token):
        if len(token) > MAX_TOKEN:
            raise Refused("too long")
        try:
            head = jwt.get_unverified_header(token)
        except (jwt.PyJWTError, ValueError):
            raise Refused("not a signed access token") from None
        kid, typ = head.get("kid"), str(head.get("typ", "")).lower()
        # ID tokens are signed with the same keys, so the type has to match.
        if typ.removeprefix("application/") != "at+jwt" or not isinstance(kid, str):
            raise Refused("not an access token")
        if head.get("alg") not in ALGORITHMS:
            raise Refused("signature type")
        alg, key = await self._key(kid)
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=[alg],
                issuer=self.config.issuer,
                audience=self.config.resource,
                leeway=LEEWAY,
                options={"require": CLAIMS},
            )
        except (jwt.PyJWTError, TypeError, ValueError) as exc:
            raise Refused(type(exc).__name__) from None
        if claims["exp"] - claims["iat"] > MAX_LIFE:
            raise Refused("lasts longer than an hour")
        if claims["sub"] not in self.config.users:
            raise Refused("person not listed")
        client = claims["client_id"]
        if not isinstance(client, str) or client not in self.config.clients:
            raise Refused("app not listed")
        return claims


def protect(app, config):
    """Serve only this connection's own address, and only after sign-in."""
    verifier = Verifier(config)
    where = f'Bearer resource_metadata="{config.metadata_url}"'
    about = {
        "resource": config.resource,
        "authorization_servers": [config.issuer],
        "bearer_methods_supported": ["header"],
        "resource_name": "MailBridge",
    }

    def answer(status, error, **headers):
        return JSONResponse({"error": error}, status, headers=headers)

    async def decide(scope):
        """Return a reply to send, or None to let the request through."""
        if scope["path"] == config.metadata_path:
            if scope["method"] not in ("GET", "HEAD"):
                return answer(405, "Use GET")
            return JSONResponse(about)
        if scope["path"] != config.path:
            return answer(404, "Not found")
        headers = scope["headers"]
        if any(k.lower() == b"origin" for k, _ in headers):
            return answer(403, "Browser origins not supported")
        sent = [v for k, v in headers if k.lower() == b"authorization"]
        if not sent:
            return answer(401, "Sign in first", **{"WWW-Authenticate": where})
        try:
            if len(sent) != 1 or sent[0][:7].lower() != b"bearer ":
                raise Refused("credential format")
            await verifier.check(sent[0][7:].decode("latin-1"))
        except Refused as exc:
            log.warning("Sign-in refused: %s", exc)
            again = where + ', error="invalid_token"'
            return answer(401, "Sign in again", **{"WWW-Authenticate": again})
        except Unavailable:
            return answer(503, "Sign-in service unavailable", **{"Retry-After": "30"})
        return None

    async def protected(scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/health":
            if reply := await decide(scope):
                return await reply(scope, receive, send)
            scope = {**scope, "path": "/mcp", "raw_path": b"/mcp"}
        elif scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        await app(scope, receive, send)

    return protected
