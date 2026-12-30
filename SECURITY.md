# Security

## Report a problem

Please report security problems through [GitHub's private reporting form](https://github.com/AngelN-Halo/mailbridge-mcp/security/advisories/new), not a public issue. Leave out real email, passwords, tokens and full logs. This is a small project, so there's no guaranteed response time. Only the latest version gets fixes.

## What MailBridge is designed for

It's built for one trusted person on one computer. It hasn't had an independent security review.

- **Don't put a normal setup on the internet.** The Docker version listens only on your own computer. It has no user accounts, and anyone with the access token can use every permission you've turned on. If an app has to connect over the internet, use the [web access setup](docs/web-access.md) with your own sign-in service and MFA. It's new and hasn't been independently reviewed.
- **The permissions limit the assistant's tools, not your computer.** An assistant that can run commands as you, or control Docker, can read the profile and get around them.
- **The desktop version has no access token.** Any program running as you can use the profile. Don't run it from a folder other people can change.
- **Your mailbox password can do more than MailBridge allows.** Use an app password whenever your provider offers one.

## Using it safely

- Start with the `read` preset and add only what you need.
- Treat every message and attachment as untrusted. A message can try to give your assistant instructions.
- Reading text from attachments is limited in time and size, but it isn't antivirus.
- Check the recipients, wording and attachments in your mail app before you send.
- For a custom server, get the hostname from your provider. Don't guess it from DNS records.

## If you think something was exposed

Stop MailBridge and remove it from your assistant. Revoke the mailbox password, then set up a new profile, which also creates a new access token.
