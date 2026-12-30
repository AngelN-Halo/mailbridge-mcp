# Microsoft 365

MailBridge can search and read Microsoft 365 mail. If you allow it, it can also save drafts to your Drafts folder and read your calendar. It can't move mail or send. You sign in on Microsoft's own page, so MailBridge never sees your password.

Reading has been tested with one real Microsoft 365 mailbox. So have saving a new formatted draft and a reply. Personal accounts such as Outlook.com, Hotmail and Live need a different registration and haven't been tested.

## Register MailBridge once

You or your organization's admin does this one time. If it's a work or school account that you don't manage, ask your IT team first.

1. Sign in at [entra.microsoft.com](https://entra.microsoft.com) and go to **Entra ID → App registrations → New registration**.
2. Name it `MailBridge`, choose **Single tenant only**, and select **Register**.
3. Copy the **Application (client) ID**. It isn't a secret. You don't need to create a client secret.
4. Under **Authentication**, turn on **Allow public client flows** and save.
5. Under **API permissions**, add **Microsoft Graph → Delegated permissions → Mail.Read**. Don't choose Application permissions, because those can cover every mailbox in the organization.
6. Add these the same way if you want them. **Mail.ReadWrite** is for saving drafts, and **Calendars.Read** is for calendar reading. Leave everything else off, including **Mail.Send** and **Calendars.ReadWrite**, because MailBridge doesn't use them.
7. Select **Grant admin consent**. People can then use MailBridge to read their own mail and calendar, but only after they sign in. Each permission should then show as **Granted**. If one doesn't, open MailBridge under **Enterprise applications → Permissions** and grant consent there.

## Connect a mailbox

Run the normal [setup](../README.md#set-it-up) and choose **Microsoft 365**. Enter your address and the application ID. MailBridge shows a short code to enter on Microsoft's sign-in page. Check that the page says **MailBridge** before you continue.

The address has to match the one you sign in with. Shared mailboxes aren't supported.

## Staying signed in

MailBridge saves a renewable sign-in and encrypts it. Microsoft normally ends it after 90 days without use. It can also end sooner, for example after a password change. To sign in again:

```sh
.venv/bin/python -m mailbridge.control sign-in
```

To disconnect, remove MailBridge under your Microsoft account's app permissions, or ask your admin to revoke your sessions. Then [delete the profile](../PRIVACY.md#stopping-completely).

## What's different from other providers

- **Mail.ReadWrite** lets an app change or delete mail, but it doesn't include sending. MailBridge only uses it to create drafts.
- A draft can hold about 2 MB of attachments. Add larger files in Outlook.
- Search matches whole words in the sender, subject and body.
- Searches combined with filters check the 250 most recent matches. The result says when there may be more.
- Microsoft doesn't tell MailBridge which messages you've answered, and MailBridge doesn't detect newsletters here, so the digest leaves out those hints.
- Attachments that are links to OneDrive or SharePoint files can't be opened.
