# Calendar

MailBridge can read your calendar, so you can ask things like:

> What's on my calendar this week?

> When am I free for an hour on Thursday afternoon?

It can't add, change or delete events, or answer invitations.

## Turn it on

It's off by default. Say yes to the calendar question during setup, or change it later with the [permissions command](../README.md#permissions). Then restart your assistant.

| Provider | What you need |
|---|---|
| Yahoo, iCloud, Mail-in-a-Box | Nothing extra. It uses the sign-in you already saved. |
| Gmail | Nothing extra, with the catch below. |
| Microsoft 365 | Approve **Calendars.Read** for [your app](microsoft.md). If it still says approval is missing, run the `sign-in` command. |
| Other IMAP | Not available |

**The Gmail catch:** app passwords only work with an older Google calendar address, and Google could turn it off. It only shows your main calendar.

## Good to know

- **Your assistant sees what it reads,** including notes, locations, and the names and email addresses of people you've invited.
- **Invitations can come from strangers.** Treat links and instructions inside an event with the same care as an email.
- **Time zones:** the assistant has to say which time zone you're in, so tell it if it guesses wrong.
- **Free time** checks every calendar in that one account. It doesn't combine accounts. All-day events are listed but don't block the day, and tentative events count as busy.
- **Invitations you haven't answered** may not show up. In one test with Yahoo, a meeting only appeared after it was accepted.
- **Unreadable events:** if an event can't be read, the result says how many were skipped.
