# Privacy

MailBridge runs on your computer. There's no MailBridge account, hosted service or analytics.

## Where your information goes

- **Your mail provider.** MailBridge signs in to the server you chose during setup.
- **Your assistant.** Any message, attachment, draft or calendar event it asks for is returned to it. The assistant may pass that on to its AI provider or keep it in a transcript, so check its retention settings first. Read-only access still lets it read private mail.

## What stays on your computer

- **Your profile folder** holds your encrypted mailbox password and an access token, which isn't encrypted. Only your user account can open the files.
- **A separate key** in `~/.local/share/mailbridge/keys` unlocks the password, so MailBridge can start on its own. Someone who gets both the key and the profile can read the password. A backup of your whole home folder contains both.
- **Docker** also keeps the key and the encrypted password in the container's settings, where anyone who can control Docker can read them.
- **Microsoft 365** setups also keep a renewed sign-in, encrypted with the same key, next to the local database.
- **A local database** keeps draft text, copies of attachments used in drafts, and a history of changes. It isn't encrypted, and it can outlast changes you make in your mailbox.
- **An optional digest file** contains senders and subjects from recent mail.

Setups made with 0.1.1 or earlier stay unencrypted until you run the `encrypt` command in the [README](README.md#permissions).

Use an encrypted disk, and keep the profile and key folders out of synced folders, shared backups and code repositories. Nothing is deleted automatically.

## Stopping completely

1. Remove MailBridge from your assistant.
2. Stop the service if you use Docker.
3. Revoke the app password with your mail provider.
4. Delete the profile folder and its key (the `KEY_FILE` line in the profile's `.env` shows where it is), and the Docker volume if you have one.
