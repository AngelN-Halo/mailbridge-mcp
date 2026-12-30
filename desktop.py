"""Dedicated local stdio process. Only the profile owner should launch this."""

import os
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit("Pass the absolute path to one private MailBridge profile")
    os.umask(0o077)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from mailbridge import setup, providers

    directory = Path(sys.argv[1]).resolve()
    config = setup.profile(directory)
    for key in list(os.environ):
        if key.startswith(("MAIL_", "ALLOW_", "MCP_", "APPLE_", "FASTMCP_", "MS_", "KEY_FILE")):
            del os.environ[key]
    allowed = {
        "MAIL_ADDRESS",
        "MAIL_PASSWORD_B64",
        "MAIL_SECRET",
        "KEY_FILE",
        "MAIL_PROVIDER",
        "MAIL_HOST",
        "APPLE_LOGIN",
        "MS_TENANT",
        "MS_CLIENT_ID",
        "MAIL_READ_ONLY",
        "DRAFT_STORAGE",
        "ALLOW_SAVE_DRAFTS",
        "ALLOW_DIRECT_SEND",
        *setup.FEATURES,
    }
    os.environ.update({k: config[k] for k in allowed if k in config})
    os.environ["AUDIT_DB"] = str(directory / "desktop.db")
    from mailbridge import store, server

    store.bind_account(providers.settings().binding)
    server.mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
