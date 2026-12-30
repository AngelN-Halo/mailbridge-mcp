# MailBridge MCP

Let your AI assistant search your email and write drafts, while you stay the one who presses Send.

MailBridge is a small server you run on your own computer. It connects an assistant that supports the [Model Context Protocol](https://modelcontextprotocol.io/) (MCP) to one mailbox over IMAP. New setups start read-only. If you allow drafting, finished messages land in your normal Drafts folder, where you can review, edit and send them from the mail app you already use.

> **Early preview (0.1.4).** MailBridge has read mail and saved formatted drafts on real Yahoo, iCloud, Gmail, Mail-in-a-Box and Microsoft 365 accounts. Calendar reading has been tried with all five. It's still new, and some features have only been tested against a simulated mail server. Start with a mailbox you can afford to experiment with. See [what has been tested](#what-has-been-tested).

## What it can do

- Search and read mail without marking it as read.
- List, download and pull text from attachments (plain text, PDF and Word).
- Write new messages, replies and forwards with headings, tables, colors, links, signatures and embedded images.
- Revise a draft as many times as you like before saving it to your mailbox.
- Star, copy, move, archive and trash messages, if you turn those on.
- Read your calendar and find free time, if you turn that on. It can't add or change events.

Setups created with the included tools can't send email. There's no permanent delete.

## Before you connect a mailbox

- **Your assistant sees what it reads.** Mail returned by MailBridge can be sent to your AI provider. Only use accounts and assistants you're allowed to use together.
- **Your password is encrypted, but MailBridge can unlock it by itself.** That protects a copied profile folder. It doesn't protect you from someone who can already use your account on this computer. Use an app password when your provider offers one, so you can revoke it later.
- **Email can contain instructions meant to trick an assistant.** Keep permissions as small as you can, and review every draft before you send it.

Please read [Privacy](PRIVACY.md) and [Security](SECURITY.md) too. They're short.

## Choose your provider

| Provider | What to sign in with | Server |
|---|---|---|
| Yahoo Mail | Full address and a [Yahoo app password](https://en-global.help.yahoo.com/kb/SLN15241.html) | Set for you |
| Apple iCloud Mail | An [app-specific password](https://support.apple.com/en-us/102654) | Set for you |
| Personal Gmail | A [Google app password](https://support.google.com/accounts/answer/185833), which needs 2-Step Verification | Set for you |
| Microsoft 365 | Your normal Microsoft sign-in page, after a [one-time app registration](docs/microsoft.md) | Set for you |
| Mail-in-a-Box | Full address and mailbox password | Your server's hostname |
| Other IMAP | Full address and mailbox password | Your provider's IMAP hostname |

Microsoft 365 uses Microsoft's own mail service, and everything else uses IMAP over verified TLS on port 993. Personal Outlook.com accounts haven't been tested. Signing in with Google (OAuth) isn't supported yet, so many Google Workspace accounts won't work. Changing your Google password also cancels its app passwords. If your work or school blocks IMAP, please don't use this to get around that policy.

## Set it up

You'll need Linux and Python 3.12 or newer. On Ubuntu and Debian, you may also need to install the `python3-venv` package. macOS hasn't been tested, and Windows isn't supported.

```sh
git clone https://github.com/AngelN-Halo/mailbridge-mcp.git
cd mailbridge-mcp
```

### Option A: desktop assistant, no Docker

Choose this when your assistant can start a local command (stdio).

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m mailbridge.control desktop
```

The setup asks for your provider, address, password (hidden as you type) and permissions. It then prints a settings block to add to your assistant. That block contains file paths, not your password. Leave the folder where it is, because your assistant runs MailBridge from there.

If you use Mail-in-a-Box and would rather type the password in a browser, run this on the same computer instead. It creates a read-only setup:

```sh
.venv/bin/python -m mailbridge.local_setup you@example.org box.example.org ~/.config/mailbridge/personal
```

### Option B: Docker with a local web address

Choose this when your assistant connects to an HTTP address on the same computer. You'll need Docker Engine and a current Docker Compose.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m mailbridge.control
```

This builds the container and prints a local address and the location of an access token. The [Docker guide](docs/docker.md) covers managing, backing up and removing it.

### Connect your assistant

There are notes for [Claude Desktop](docs/claude-desktop.md), [Cursor](docs/cursor.md), [Hermes](docs/hermes.md) and [ChatGPT](docs/chatgpt.md). Apps that run on the web need the [web access setup](docs/web-access.md), which is new and only tested privately so far.

Try this first. It checks your settings without touching your mailbox:

> Use only get_capabilities. Which permissions are turned on?

Then test the sign-in without opening any mail:

> Use only list_folders and show me the folder names.

## Permissions

| Preset | What it allows |
|---|---|
| `read` (default) | Search and read messages. Nothing can be changed or drafted. |
| `assistant` | Adds HTML and attachments, plus drafts for new messages, replies and forwards. |
| `organize` | Adds read and unread, stars, new folders, copy, move and archive. |
| `custom` | Choose each permission yourself. This is the only way to turn on trash and bulk moves. |

To change them later, run `.venv/bin/python -m mailbridge.control desktop-permissions` for Option A or `.venv/bin/python -m mailbridge.control permissions` for Option B. Then restart your assistant.

**Upgrading from 0.1.1 or earlier?** Your setup keeps working, but its password isn't encrypted until you run `.venv/bin/python -m mailbridge.control encrypt` and restart. Older copies and backups still hold the old version, so consider replacing the app password afterward.

Reading the calendar is a separate question during setup, and it's off unless you say yes. It works with every provider above except Other IMAP. See the [calendar guide](docs/calendar.md).

Add `--profile ~/.config/mailbridge/second` to the setup and management commands to keep another mailbox separate. Give each Docker setup its own port.

## Write a formatted email

With the `assistant` preset, you can ask for something like this:

> Draft an email with a heading and a three-column comparison table. Show it to me before you save it to Drafts.

The assistant can keep revising a local copy, then save it to your mailbox once. After that, make further changes in your mail app. The [tool reference](docs/tools.md) explains what formatting is allowed and how to embed images.

## What has been tested

| Check | Status |
|---|---|
| Automated tests, including saving formatted drafts and attachments over TLS to a simulated mail server | Passing |
| Local stdio connection using the MCP Python SDK | Passing |
| Docker install, sign-in token and tool listing with made-up credentials | Passing |
| Real Yahoo account | Reading, PDF text and saving a formatted draft worked. Moving mail hasn't been tried. |
| Real Mail-in-a-Box account | Reading, formatted drafts, replies, forwards, attachments, moving and archiving worked. |
| Real iCloud account | Reading, PDF text, a formatted draft, archiving and moving worked. |
| Real personal Gmail account | Reading, PDF text, a formatted draft, archiving and moving back worked. |
| Real Microsoft 365 account | Reading, search, attachments and staying signed in after a restart worked. So did saving a formatted draft and a reply. |
| Other real IMAP accounts | Planned |
| Claude Desktop and Cursor | Planned |
| Independent security review | Not yet |

The [testing notes](docs/testing.md) list what worked with Yahoo, one problem we haven't explained yet, and what we plan to test next.

Drafting needs a mail server that labels its Drafts folder and confirms saved messages (`SPECIAL-USE` and `UIDPLUS`). iCloud doesn't label its folder, so MailBridge looks for Apple's folder name instead. If a save can't be confirmed, check your Drafts folder before trying again, because the message may already be there. Folder names and search terms are limited to plain ASCII characters for now.

## Development

```sh
.venv/bin/python -m pip install pytest
.venv/bin/python -m pytest -q
```

The tests use made-up accounts and never contact a mail provider. They need the `openssl` command. Bug reports and pull requests are welcome, but please leave out real email, addresses, tokens and logs. Report security problems [privately](SECURITY.md).

## License

[MIT](LICENSE). This is an independent project. It isn't affiliated with Yahoo, Apple, Mail-in-a-Box or any other provider, or with the other projects that share the MailBridge name.
