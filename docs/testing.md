# Testing notes

Last updated December 30, 2026.

There are three kinds of testing here, and they don't prove the same thing. **Automated** tests use made-up accounts and a simulated mail server. **Live** tests use a real mailbox. **Planned** means it hasn't been done.

## Live: Yahoo Mail

These ran between November 30 and December 28, 2026, on the Yahoo-only version that MailBridge grew out of. The two share most of their mail and drafting code, but MailBridge has new sign-in, provider and folder handling. That's why the checks need to be repeated before we call Yahoo tested in MailBridge.

| What was tried | Result |
|---|---|
| Listing, searching and reading messages | Worked in regular use |
| Reading a message's HTML | Worked |
| Saving a forward with an attachment to Drafts | Saved. The first confirmation check failed because Yahoo had added a header. The check was fixed, and the message wasn't saved twice. |
| Saving new HTML messages to Drafts | Worked twice, including one that was revised before saving |
| Marking a whole folder as read | Worked three times |
| Marking single messages read or unread | 157 changes were confirmed and 20 weren't (see below) |

**Known problem.** On December 10, 20 single-message changes came back as "could not be verified". We don't know why yet, or whether those messages were changed. MailBridge uses the same code for this, so if you see that error, look at the message in your mail app.

**Not tried live with Yahoo:** saving replies, embedded images, stars, copy, move, archive, trash, and undo.

## Live: Mail-in-a-Box

Tested December 30, 2026 with MailBridge 0.1.0 and the two fixes below, using the local stdio connection and a test mailbox on Mail-in-a-Box v78. It started with the `read` preset. HTML, attachment text and composing were turned on later.

| What was tried | Result |
|---|---|
| Signing in over verified TLS | Worked |
| Checking permissions | Read-only, with drafts and sending off |
| Listing folders | Worked. Drafts, Archive and Trash were identified correctly. |
| Trying to create a draft | Refused, as it should be with the `read` preset |
| Listing and reading three messages, including HTML | Worked. All three stayed unread. |
| Pulling text from a PDF attachment | Worked |
| Saving a formatted HTML message to Drafts | Worked. The saved copy was read back and kept its heading, colors, table and list. A person opened the drafts and confirmed the formatting looked right. |

Replies, forwards, sending attachments, embedded images and organizing mail haven't been tried live here yet.

### With a local AI model

The reading and drafting checks were also run through Hermes Agent with Qwen3.5 9B (a 4-bit version) on an 8 GB graphics card.

- **Reading:** it got the message list, the attachment and the summary right on the first try, in about a minute.
- **Drafting:** the first try used a wrong input name and gave up. The second put HTML in the plain-text field, saved it, and reported success. The third worked.

After those tries, MailBridge was changed. It now names inputs it doesn't recognize, and refuses HTML in the plain-text field. Smaller models can still say something worked when it didn't, so check the draft yourself.

A larger self-hosted model then did both jobs right on the first try, in about 40 seconds each. It ran after the two fixes and was given the message IDs, so this isn't an exact comparison.

## Automated

These run on every change, on Python 3.12 and 3.14:

- Sign-in and saving drafts over TLS, for all four provider choices
- Formatted messages, replies, forwards, attachments and embedded images
- Permissions, access tokens and account separation
- A new Docker install, and a draft that survives a restart

## Planned

Each live test starts read-only: check the permissions, sign in, then list folders. Drafts come next, using made-up messages in a mailbox set aside for testing.

- [ ] Yahoo with this version, using a separate test account
- [ ] Mail-in-a-Box: replies, forwards and organizing mail
- [ ] iCloud Mail, including both sign-in name formats
- [ ] Another IMAP provider
- [ ] Formatted drafts opened in each provider's own mail app (done for Mail-in-a-Box)
- [ ] Replies, attachments and embedded images
- [ ] Stars, copy, move, archive, trash and undo
- [ ] Find the cause of the unconfirmed read changes
- [ ] Claude Desktop and Cursor

Gmail, Google Workspace and Microsoft 365 will need OAuth sign-in to be built first, so they aren't on this list yet.

If you test a provider, please [open an issue](https://github.com/AngelN-Halo/mailbridge-mcp/issues) with the provider, what you tried and what happened. Leave out addresses, message content, tokens and logs.
