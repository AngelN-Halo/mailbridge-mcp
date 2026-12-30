"""Encrypt one saved sign-in. The key lives outside the profile it unlocks."""

import base64
import json
import os
from pathlib import Path

try:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:
    raise SystemExit(
        "MailBridge needs its Python packages. From the project folder, run:\n"
        "  python3 -m venv .venv\n"
        "  .venv/bin/python -m pip install -r requirements.txt\n"
        "Then use .venv/bin/python instead of python3."
    ) from None

LOCKED = "Can't unlock the saved sign-in. Set up this mailbox again"


def key_folder():
    base = os.getenv("XDG_DATA_HOME", "")
    base = Path(base) if base.startswith("/") else Path.home() / ".local/share"
    return base / "mailbridge" / "keys"


def new_key(name):
    folder = key_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    path = folder.resolve() / f"{name}.key"
    if path.exists() or path.is_symlink():
        read_key(path)  # left by an interrupted conversion; safe to reuse
        return path
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(base64.urlsafe_b64encode(AESGCM.generate_key(256)).decode() + "\n")
        f.flush()
        os.fsync(f.fileno())
    return path


def read_key(path):
    path = Path(path)
    try:
        info = path.lstat()
        if (
            not path.is_file()
            or path.is_symlink()
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError("The sign-in key file must be private to this user")
        return path.read_text().strip()
    except OSError:
        raise ValueError(f"The sign-in key file is missing. {LOCKED}") from None


def _context(env):
    """Bind the secret to its account and server, so edited settings can't redirect it."""
    from .providers import settings

    extra = [env.get(k, "") for k in ("MS_TENANT", "MS_CLIENT_ID")]
    return json.dumps(["mailbridge-v1", settings(env).binding, *extra]).encode()


def _cipher(key):
    try:
        return AESGCM(base64.b64decode(key, altchars=b"-_", validate=True))
    except ValueError:
        raise ValueError(LOCKED) from None


def lock(secret, key, env):
    nonce = os.urandom(12)
    data = _cipher(key).encrypt(nonce, secret.encode(), _context(env))
    return "v1." + base64.urlsafe_b64encode(nonce + data).decode().rstrip("=")


def unlock(value, key, env):
    try:
        version, _, text = value.partition(".")
        if version != "v1":
            raise ValueError
        raw = base64.b64decode(
            text + "=" * (-len(text) % 4), altchars=b"-_", validate=True
        )
        return _cipher(key).decrypt(raw[:12], raw[12:], _context(env)).decode()
    except (ValueError, InvalidTag):
        raise ValueError(LOCKED) from None


def current_key(env=None):
    env = os.environ if env is None else env
    return env.get("MAIL_KEY") or read_key(env.get("KEY_FILE", ""))
