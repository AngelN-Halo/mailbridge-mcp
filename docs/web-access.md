# Connecting over the internet

Apps like Claude and ChatGPT on the web connect from their company's servers, so they need a public address. MailBridge can sit behind one if you have your own sign-in service.

**This is new.** It has been tested privately with Authelia 4.39.28 and made-up mail. It hasn't been tried with the real Claude or ChatGPT yet, and nobody outside the project has reviewed it. Start with a test mailbox.

## How it works

1. You add your connection's address to the app.
2. The app sends you to your own sign-in service, where you sign in with MFA and approve it.
3. The service gives the app a pass that expires within an hour. MailBridge checks it on every request.

MailBridge only accepts a pass that your service signed, for this mailbox, for a person you listed and through an app you listed. The local client token stops working on that connection, so it can't be used to skip the sign-in.

## Before you start

- **Your mail goes to the app's company.** Anything the app reads is sent to its AI provider.
- **Emails can contain instructions meant to fool an AI.** Sending is always off, but an app with other tools could still be tricked into sharing what it read. Give it as few permissions as you can.
- Set up a separate MailBridge profile for web access. Your private connections can stay as they are.

## What you need

- A sign-in service that supports OpenID Connect, with MFA turned on. It must issue signed access tokens (JWT, type `at+jwt`) that last an hour or less, and support PKCE.
- A public https address with a valid certificate, and a reverse proxy in front of MailBridge.

## Set up the sign-in service

Register each app separately, so you can cut one off without affecting the others. For Authelia, a client looks like this:

```yaml
- client_id: claude
  client_name: Claude
  client_secret: 'the hash, not the secret'
  authorization_policy: mailbridge_owner  # two_factor for you, deny for everyone else
  consent_mode: explicit
  require_pkce: true
  pkce_challenge_method: S256
  redirect_uris: ['https://claude.ai/api/mcp/auth_callback']
  scopes: [openid, offline_access]
  audience: ['https://mail.example.org/gmail/mcp']
  requested_audience_mode: explicit
  grant_types: [authorization_code, refresh_token]
  response_types: [code]
  token_endpoint_auth_method: client_secret_post
  access_token_signed_response_alg: RS256
```

ChatGPT may ask for more scopes, and it shows you the return address to use.

You also need your user ID, which is the `sub` value your service puts in its tokens. In Authelia, `authelia storage user identifiers export` lists it.

## Turn it on

```bash
.venv/bin/python -m mailbridge.control web-access --profile ~/.config/mailbridge/web-test
```

It asks for four things: your sign-in service, the public address ending in `/mcp`, your user ID and the client ID of each app. Leave the first answer empty to turn web access off again.

## Set up the reverse proxy

Pass only these two addresses to MailBridge, without changing the path, and return 404 for everything else:

- `/gmail/mcp`
- `/.well-known/oauth-protected-resource/gmail/mcp`

Limit repeated requests too. Don't put your sign-in service's own login redirect in front of these addresses, because apps need MailBridge's reply to find the sign-in page.

## Cutting off an app

Remove its client ID using `web-access`. That takes effect as soon as MailBridge restarts. If you only revoke it in the sign-in service, the pass it already has keeps working until it expires.
