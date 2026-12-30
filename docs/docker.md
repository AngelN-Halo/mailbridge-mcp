# Run MailBridge with Docker

The installer needs Python 3.12 or newer, Docker Engine 28 or newer, and a Docker Compose version that supports `--wait`. Run everything from the project folder as your normal user, with Docker on the same computer.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m mailbridge.control
```

The first build downloads Docker and Python packages. The installer checks that the service is running, but it doesn't sign in to your mailbox.

## Everyday commands

```sh
.venv/bin/python -m mailbridge.control status
.venv/bin/python -m mailbridge.control permissions
.venv/bin/python -m mailbridge.control stop
.venv/bin/python -m mailbridge.control start
```

Always start MailBridge with these commands, not `docker compose up`, so it gets the key that unlocks your sign-in.

Changing permissions keeps your account, token and drafts. If the change fails, run `stop`, because the old permissions may still be active. Fix the problem, then run `start`.

## Connect

- **Address:** `http://127.0.0.1:18121/mcp`, using the port you chose
- **Type:** Streamable HTTP
- **Token:** the contents of `~/.config/mailbridge/personal/client-token`, entered in your assistant's bearer token field

The token isn't your mailbox password. Never paste either one into a chat. You can check the connection without contacting your mail provider:

```sh
.venv/bin/python examples/discover.py ~/.config/mailbridge/personal/client-token 18121
```

## Common problems

- **Connection refused:** run `status`, and check the port. A cloud-based assistant can't reach an address on your computer.
- **HTTP 401:** the token is missing or belongs to another profile.
- **HTTP 403:** the request came from a web page. Browser-based clients aren't supported.
- **Tools appear but folders fail:** check your address, app password and mail server name.
- **"All predefined address pools have been fully subnetted":** Docker has run out of network ranges. Ask whoever manages that computer before removing any networks.

## Back up, upgrade and remove

Stop the service first. Then back up the profile folder (`~/.config/mailbridge/personal`) and the Docker volume whose name ends in `mailbridge-audit`. Keep the sign-in key in `~/.local/share/mailbridge/keys` in a different backup, because the two together unlock your mailbox password. Without the key you'd have to enter the password again. To upgrade, make that backup, run `git pull`, then `start`.

To remove the container but keep your data:

```sh
docker compose -f compose.local.yaml --env-file ~/.config/mailbridge/personal/.env down
```

Then revoke the app password with your mail provider. Delete the profile folder and volume when you're sure you don't need them.

## Optional digest

`mailbox_digest` can also run on a schedule you set up. It writes a report to `/data/latest-digest.json` and never changes your mail:

```sh
docker compose -f compose.local.yaml --env-file /path/to/profile/.env exec -T mailbridge python -m mailbridge.digest
```
