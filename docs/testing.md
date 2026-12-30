# Testing notes

Last updated December 30, 2026.

There are three kinds of testing here, and they don't prove the same thing. **Automated** tests use made-up accounts and a simulated mail server. **Live** tests use a real mailbox. **Planned** means it hasn't been done.

## Live: Yahoo Mail

These ran between November 30 and December 28, 2026, on the Yahoo-only version that MailBridge grew out of. The two share most of their mail and drafting code, but MailBridge has new sign-in, provider and folder handling, so these checks need to be repeated.

That has started. On December 30, 2026, MailBridge itself signed in to a real Yahoo mailbox, listed its folders, read one message and its PDF without marking it as read, and saved one formatted draft. The saved copy kept its heading, color, table and list, and a person confirmed it looked right.

MailBridge 0.1.4 also ran in Docker next to the older Yahoo-only service on the same mailbox. Both returned the same folders, inbox counts and newest messages.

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

Tested December 30, 2026 with MailBridge 0.1.0 and the fixes described below, using the local stdio connection and a test mailbox on Mail-in-a-Box v78. It started with the `read` preset. HTML, attachment text and composing were turned on later.

| What was tried | Result |
|---|---|
| Signing in over verified TLS | Worked |
| Checking permissions | Read-only, with drafts and sending off |
| Listing folders | Worked. Drafts, Archive and Trash were identified correctly. |
| Trying to create a draft | Refused, as it should be with the `read` preset |
| Listing and reading three messages, including HTML | Worked. All three stayed unread. |
| Pulling text from a PDF attachment | Worked |
| Saving a formatted HTML message to Drafts | Worked. The saved copy was read back and kept its heading, colors, table and list. A person opened the drafts and confirmed the formatting looked right. |
| Saving a reply with an embedded image and an attached file | Worked, and it stayed linked to the original message |
| Saving a forward with its PDF and original formatting | Worked. The PDF was identical to the original. |
| Creating a folder, moving a message, archiving it and moving it back | Failed at first, then worked after a fix. The inbox ended up exactly as it started. |
| Trying to trash or send without permission | Refused |

**Fixed:** some servers announce that they can move mail only after you sign in, and MailBridge was checking before that. Moving and archiving would have failed on any server that works this way.

Stars, copy, trash, bulk moves and undo haven't been tried live here yet.

### With a local AI model

The reading and drafting checks were also run through Hermes Agent with Qwen3.5 9B (a 4-bit version) on an 8 GB graphics card.

- **Reading:** it got the message list, the attachment and the summary right on the first try, in about a minute.
- **Drafting:** the first try used a wrong input name and gave up. The second put HTML in the plain-text field, saved it, and reported success. The third worked.

After those tries, MailBridge was changed. It now names inputs it doesn't recognize, and refuses HTML in the plain-text field. Smaller models can still say something worked when it didn't, so check the draft yourself.

A larger self-hosted model then did both jobs right on the first try, in about 40 seconds each. It ran after the two fixes and was given the message IDs, so this isn't an exact comparison.

Later, the smaller model moved, archived and returned a message correctly. Asked for a reply and a forward, it got the reply right but forwarded the wrong message without its PDF.

## Live: iCloud Mail

Tested December 30, 2026 with MailBridge 0.1.0, using a new iCloud account and an app-specific password.

| What was tried | Result |
|---|---|
| Signing in over verified TLS | Worked with the short sign-in name (the part before the @) |
| Listing folders and checking permissions | Worked |
| Finding and reading one formatted message | Worked, and it stayed unread |
| Pulling text from its PDF attachment | Worked |
| Saving a formatted HTML message to Drafts | Worked after iCloud Mail had been opened once on the web. The saved copy kept its heading, color, table and list, and a person confirmed it looked right. |
| Archiving a message and moving it back | Worked after a fix. The inbox ended up as it started. |

**Fixed:** iCloud doesn't label its Drafts folder the way other servers do, so MailBridge now looks for Apple's folder name. If the folder doesn't exist yet, it asks you to open [iCloud Mail](https://www.icloud.com/mail) once.

**Also fixed:** iCloud accepts `MOVE` without announcing it, and sends no result line when a search finds nothing. MailBridge now handles both.

Replies, forwards, sending attachments, stars, copy, trash, bulk moves and undo haven't been tried live here yet.

## Live: Gmail

Tested December 30, 2026 with the code after MailBridge 0.1.1, using a new personal Gmail account with 2-Step Verification and an app password.

| What was tried | Result |
|---|---|
| Signing in over verified TLS, listing folders and checking permissions | Worked |
| Finding and reading one formatted message | Worked, and it stayed unread |
| Pulling text from its PDF attachment | Worked |
| Saving a formatted HTML message to Drafts | Worked. The saved copy kept its heading, color, table and list. How it looks in a mail app hasn't been checked. |
| Archiving a message | Worked. It left the Inbox and stayed in All Mail. |
| Moving it back to the Inbox | Worked |

Gmail keeps every message in All Mail, even after you move it back to the Inbox. MailBridge expects that.

Replies, forwards, sending attachments, stars, copy, trash, bulk moves and undo haven't been tried live here yet. Google Workspace accounts haven't been tried at all.

## Live: Microsoft 365

Tested December 30, 2026 with the code released as MailBridge 0.1.2, using a real business mailbox and an app registration limited to `Mail.Read`.

| What was tried | Result |
|---|---|
| Signing in with a code on Microsoft's page | Worked |
| Starting again without another sign-in | Worked |
| Listing folders, including folders inside the Inbox | Worked. Drafts, Archive and Trash were identified correctly. |
| Listing, searching and filtering messages | Worked |
| Reading one formatted message and pulling text from its PDF | Worked |
| Listing the conversation it belongs to | Worked |
| Trying to create a draft with read-only permission | Refused, as it should be |
| Saving a formatted draft and a reply, with the code released as 0.1.4 | Worked. Both were read back and matched, and the reply stayed in the original conversation. The number of sent messages didn't change, and a person confirmed both looked right in Outlook. |

**Fixed:** a library was writing web addresses to MailBridge's log, including search words for Microsoft 365. Versions 0.1.2 and 0.1.3 are affected. If your assistant keeps logs, you may want to clear them after updating.

A separate trial earlier that day confirmed that reading leaves a message unread. Renewing a sign-in over days or weeks, very large mailboxes and personal Outlook.com accounts haven't been tested.

## Saved sign-ins

On December 30, 2026, three real test profiles (Mail-in-a-Box, iCloud and Gmail) were converted with the `encrypt` command. All three could still sign in afterward, with the same permissions.

## Live: Calendars

Tested December 30, 2026 with the code released as MailBridge 0.1.3. Nothing was changed on any calendar.

| Provider | Result |
|---|---|
| Yahoo | Listed calendars and events, including repeating all-day events. Event details and free time worked. |
| Gmail | A timed event, an all-day event, event details and free time worked. |
| Microsoft 365 | Several calendars, all-day and repeating events, event details and free time worked. |
| iCloud | Listed calendars and read one past event. Repeating and all-day events haven't been tried. |
| Mail-in-a-Box | Connected and searched without errors, but the test calendar was empty. |

**Fixed:** Yahoo refuses a direct request for some events, so MailBridge now asks for event details in a way that every calendar server has to support.

## Web access

Added after 0.1.4 and tested privately with Authelia 4.39.28, nginx and made-up mail, on a network with no internet access. All 34 checks passed.

| Test | Result |
|---|---|
| Signing in with a password and a phone code, then listing tools | Worked |
| Renewing access, then cutting it off | Worked |
| No sign-in, password without the code, or another person | Refused |
| An app that isn't listed, or a pass for another mailbox | Refused |
| An expired pass, or the local client token | Refused |
| Any other address on the server | Closed |

It hasn't been tried with the real Claude or ChatGPT, on the internet or with real mail.

## Automated

These run on every change, on Python 3.12 and 3.14:

- Sign-in and saving drafts over TLS, for all five provider choices
- Formatted messages, replies, forwards, attachments and embedded images
- Permissions, access tokens and account separation
- Web access: signatures, expiry, people, apps and addresses, against a simulated sign-in service
- Encrypting, unlocking and converting saved sign-ins
- Microsoft 365 sign-in, renewal and reading, against a simulated Microsoft service
- Calendar repeats, time zones, clock changes, moved and cancelled events, and free time, against simulated servers
- A new Docker install, and a draft that survives a restart

## Planned

Each live test starts read-only: check the permissions, sign in, then list folders. Drafts come next, using made-up messages in a mailbox set aside for testing.

- [ ] Yahoo with this version: replies, forwards and organizing mail
- [ ] Mail-in-a-Box: stars, copy, trash, bulk moves and undo
- [ ] iCloud Mail: replies, forwards, stars, copy, trash, bulk moves, undo and the full-address sign-in name
- [ ] Personal Gmail: replies, forwards, stars, copy, trash, bulk moves and undo
- [ ] Microsoft 365: drafts with attachments and embedded images, and forwards
- [ ] Microsoft 365: staying signed in over time
- [ ] Calendars: real events on Mail-in-a-Box, and repeating and all-day events on iCloud and Gmail
- [ ] Personal Outlook.com
- [ ] Another IMAP provider
- [ ] Formatted drafts opened in each provider's own mail app (done for Yahoo, Mail-in-a-Box, iCloud and Microsoft 365)
- [ ] Replies, attachments and embedded images on the other providers
- [ ] Stars, copy, move, archive, trash and undo
- [ ] Find the cause of the unconfirmed read changes
- [ ] Claude Desktop and Cursor
- [ ] Web access with the real Claude and ChatGPT, using a test mailbox

Google Workspace will need Google's sign-in to be built first, so it isn't on this list yet.

If you test a provider, please [open an issue](https://github.com/AngelN-Halo/mailbridge-mcp/issues) with the provider, what you tried and what happened. Leave out addresses, message content, tokens and logs.
