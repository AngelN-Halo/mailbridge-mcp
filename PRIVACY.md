# Privacy

MailBridge runs on your computer. There's no MailBridge account, hosted service or analytics.

## Where your information goes

- **Your mail provider.** MailBridge signs in to the server you chose during setup.
- **Your assistant.** Any message, attachment or draft it asks for is returned to it. The assistant may pass that on to its AI provider or keep it in a transcript, so check its retention settings first. Read-only access still lets it read private mail.

## What stays on your computer

- **Your profile folder** holds your mailbox password and an access token. The password is base64 encoded, which is **not encryption**. The files are set so only your user account can open them.
- **A local database** keeps draft text, copies of attachments used in drafts, and a history of changes. It isn't encrypted, and it can outlast changes you make in your mailbox.
- **An optional digest file** contains senders and subjects from recent mail.

Use an encrypted disk, and keep the profile folder out of synced folders, shared backups and code repositories. Nothing is deleted automatically.

## Stopping completely

1. Remove MailBridge from your assistant.
2. Stop the service if you use Docker.
3. Revoke the app password with your mail provider.
4. Delete the profile folder, and the Docker volume if you have one.
