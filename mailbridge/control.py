"""Install or manage one local MailBridge profile. No provider login test."""

import argparse
import getpass
import json
import os
from pathlib import Path
import subprocess
import sys
import warnings
from . import setup, vault

ROOT = Path(__file__).resolve().parents[1]


def compose(directory, *args):
    data = setup.profile(directory)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(
            ("COMPOSE_", "DOCKER_HOST", "DOCKER_CONTEXT", "MAIL_", "MCP_", "ALLOW_")
        )
        and k not in {"ACCOUNT_FILE", "LOCAL_PORT"}
    }
    if "KEY_FILE" in data:
        env["MAIL_KEY"] = vault.read_key(data["KEY_FILE"])
    argv = [
        "docker",
        "compose",
        "-f",
        "compose.local.yaml",
        "--env-file",
        str(directory.resolve() / ".env"),
    ]
    subprocess.run(argv + list(args), cwd=ROOT, env=env, check=True)


def apply(directory):
    compose(directory, "config", "--quiet")
    compose(directory, "up", "-d", "--build", "--wait", "--wait-timeout", "90")


def client_settings(directory):
    """Client configuration containing paths only, never credentials."""
    entry = {
        "command": sys.executable,
        "args": ["-I", str(ROOT / "desktop.py"), str(directory)],
    }
    return json.dumps({"mcpServers": {"mailbridge": entry}}, indent=2)


def ask_calendar(current):
    on = "ALLOW_CALENDAR_READ" in current
    prompt = f"Also read this account's calendar? {'[Y/n]' if on else '[y/N]'} "
    answer = input(prompt).strip().lower()
    if answer not in ("", "y", "n", "yes", "no"):
        raise ValueError("Answer y or n")
    chosen = answer in ("y", "yes") or (not answer and on)
    return {"ALLOW_CALENDAR_READ"} if chosen else set()


def choose(current, provider=""):
    if provider == "microsoft":
        print("Microsoft accounts can read mail and save drafts. Nothing is ever sent.")
        features = set()
        drafts = "Allow saving drafts, formatted text and attachments? [y/N] "
        extra = "Allow reading formatted text and attachments? [y/N] "
        if input(drafts).strip().lower() in ("y", "yes"):
            features |= setup.PRESETS["assistant"]
        elif input(extra).strip().lower() in ("y", "yes"):
            features |= setup.READ_FEATURES - {"ALLOW_CALENDAR_READ"}
        return features | ask_calendar(current)
    print(
        "Read: search, headers, message text and draft inspection. No mailbox changes."
    )
    print(
        "Assistant: adds HTML, file reading and downloads, and native drafts with files."
    )
    print(
        "Organize: adds read/unread (including bulk), star, copy, move, archive and folder creation."
    )
    print(
        "Custom: individual switches including Trash and bulk moves. Direct sending stays off."
    )
    name = (
        input("Choose read / assistant / organize / custom [read]: ").strip().lower()
        or "read"
    )
    if name == "custom":
        features = set()
        for k in setup.FEATURES:
            if provider == "imap" and k == "ALLOW_CALENDAR_READ":
                continue
            answer = (
                input(
                    f"{k[6:].lower().replace('_', ' ')} {'[Y/n]' if k in current else '[y/N]'}: "
                )
                .strip()
                .lower()
            )
            if answer not in ("", "y", "n", "yes", "no"):
                raise ValueError("Answer y or n")
            if answer in ("y", "yes") or (not answer and k in current):
                features.add(k)
    elif name in setup.PRESETS:
        features = set(setup.PRESETS[name])
        if provider != "imap":
            features |= ask_calendar(current)
    else:
        raise ValueError("Unknown preset")
    setup.validate(features)
    print("Optional grants:", ", ".join(sorted(features)) or "none")
    if input("Apply these permissions? [y/N] ").strip().lower() not in ("y", "yes"):
        raise SystemExit("Cancelled; no changes.")
    return features


def choose_web_access(directory):
    """Ask for the sign-in service details. Leaving the first answer empty turns it off."""
    print(
        "Web access lets apps like Claude connect over the internet after you sign in."
    )
    print("You need your own sign-in service with MFA and an https address first.")
    issuer = input("Sign-in service address (leave empty to turn web access off): ")
    if not issuer.strip():
        setup.web_access(directory)
        print("Web access is off. The local client token works again.")
        return
    resource = input("Public address of this connection, ending in /mcp: ").strip()
    users = input("User ID (the sub value) of each allowed person: ")
    clients = input("Client ID of each allowed app, separated by commas: ")
    print("Apps you connect can read this mailbox, and mail goes to their AI provider.")
    print("The local client token stops working for this connection.")
    if input("Turn on web access? [y/N] ").strip().lower() not in ("y", "yes"):
        raise SystemExit("Cancelled; no changes.")
    people, apps = ([v.strip() for v in row.split(",")] for row in (users, clients))
    setup.web_access(directory, issuer.strip(), resource, people, apps)
    print("Web access is on.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=[
            "desktop",
            "desktop-permissions",
            "encrypt",
            "sign-in",
            "install",
            "permissions",
            "start",
            "status",
            "stop",
            "web-access",
        ],
        nargs="?",
        default="install",
    )
    parser.add_argument(
        "--profile", type=Path, default=Path.home() / ".config/mailbridge/personal"
    )
    args = parser.parse_args()
    p = args.profile.expanduser().resolve()
    if p.is_relative_to(ROOT):
        parser.error("Keep your private profile outside the source folder")
    try:
        if args.action == "encrypt":
            if setup.encrypt(p):
                print(
                    "The saved sign-in is now encrypted. Older copies and backups still hold the previous version, so replace the app password if anyone else may have one. Restart MailBridge."
                )
            else:
                print("The saved sign-in is already encrypted.")
            return
        if args.action == "sign-in":
            if not sys.stdin.isatty():
                parser.error("Use an interactive terminal")
            data = setup.profile(p)
            if data["MAIL_PROVIDER"] == "microsoft":
                from . import graph

                secret = graph.sign_in(
                    data["MAIL_ADDRESS"],
                    data["MS_CLIENT_ID"],
                    data["MS_TENANT"],
                    calendar=data["ALLOW_CALENDAR_READ"] == "true",
                    drafts=data["MAIL_READ_ONLY"] == "false",
                )
            else:
                warnings.simplefilter("error", getpass.GetPassWarning)
                secret = getpass.getpass("New password for this mailbox (hidden): ")
                if data["MAIL_PROVIDER"] in ("yahoo", "icloud", "gmail"):
                    secret = "".join(secret.split())
            if not secret or not secret.isascii() or not secret.isprintable():
                raise ValueError("Use plain keyboard characters")
            setup.replace_secret(p, secret)
            print("The new sign-in is saved and encrypted. Restart MailBridge.")
            return
        if args.action.startswith("desktop"):
            if not sys.stdin.isatty():
                parser.error("Use an interactive terminal")
            if args.action == "desktop":
                if p.exists():
                    parser.error("Profile exists; use desktop-permissions")
                warnings.simplefilter("error", getpass.GetPassWarning)
                print(
                    "Local stdio: use only trusted clients. Mail can reach your AI provider."
                )
                user, password, options = setup.prompt()
                grants = choose(set(), options["provider"])
                setup.create(p, user, password, 18121, grants, **options)
            else:
                data = setup.profile(p)
                current = {k for k in setup.FEATURES if data[k] == "true"}
                setup.configure(p, choose(current, data.get("MAIL_PROVIDER")))
            print("Restart the desktop client with these settings:")
            print(client_settings(p))
            return
        if (
            os.getenv("DOCKER_HOST")
            or os.getenv("DOCKER_CONTEXT")
            or subprocess.check_output(
                [
                    "docker",
                    "context",
                    "inspect",
                    "--format",
                    "{{.Endpoints.docker.Host}}",
                ],
                text=True,
            )
            .strip()
            .startswith("unix://")
            is False
        ):
            parser.error(
                "Use a local Unix socket Docker context without host or context overrides"
            )
        if (
            args.action in ("install", "permissions", "web-access")
            and not sys.stdin.isatty()
        ):
            parser.error("Use an interactive terminal")
        if args.action == "install":
            if p.exists():
                parser.error("Profile already exists; use start or permissions")
            warnings.simplefilter("error", getpass.GetPassWarning)
            print(
                "Mail returned to an assistant may reach its AI provider. Use only approved clients."
            )
            user, password, options = setup.prompt()
            port = int(input("Local port [18121]: ") or 18121)
            grants = choose(set(), options["provider"])
            setup.create(p, user, password, port, grants, **options)
        elif args.action == "permissions":
            data = setup.profile(p)
            current = {k for k in setup.FEATURES if data[k] == "true"}
            print("Current optional grants:", ", ".join(sorted(current)) or "none")
            setup.configure(p, choose(current, data.get("MAIL_PROVIDER")))
        elif args.action == "web-access":
            choose_web_access(p)
        elif args.action in ("status", "stop"):
            compose(p, "ps" if args.action == "status" else "stop")
            return
        apply(p)
        if web := setup.profile(p).get("OAUTH_RESOURCE"):
            print(f"Web access is on for {web}. Sign-in not tested.")
            return
        print(f"Local endpoint: http://127.0.0.1:{setup.profile(p)['LOCAL_PORT']}/mcp")
        print(
            f"Client bearer file: {p / 'client-token'} (keep private). Mailbox login not tested."
        )
    except subprocess.CalledProcessError:
        parser.error(
            "Docker command failed. A saved profile may remain. If changing permissions, stop the service until you can run start successfully."
        )
    except (OSError, ValueError, getpass.GetPassWarning) as exc:
        if type(exc).__name__ == "SignInProblem":
            parser.error(str(exc))
        parser.error(
            "Check Docker, profile ownership, account format, port and permission dependencies. Do not share credentials."
        )


if __name__ == "__main__":
    main()
