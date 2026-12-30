# Tool reference

A tool can appear in your assistant and still be turned off by its permission. `get_capabilities` shows what's allowed. Setups with the `read` preset only list read tools.

## Read

| Tool | Needs |
|---|---|
| `get_capabilities` | Nothing. It never contacts your mailbox. |
| `list_folders`, `get_folder_stats` | Always available |
| `list_messages`, `search_messages`, `search_messages_advanced` | Always available. The attachment filter needs attachment reading. |
| `get_message`, `get_thread` | Always available |
| `mailbox_digest` | Always available. Suggests folders from recent senders and subjects. |
| `get_message_html` | HTML read |
| `list_attachments`, `extract_attachment_text` | Attachment read |
| `get_attachment` | Attachment read and download |

Reading never marks mail as read. Attachments are limited to 5 MB, and PDFs to 100 pages. There's no text recognition for scanned pages. Threads and attachment searches look at up to 100 messages, and the result says when it was cut short.

## Calendar

These all need calendar read. They never change anything. The [calendar guide](calendar.md) has more.

| Tool | What it does |
|---|---|
| `list_calendars` | Lists the calendars in the account |
| `list_events` | Lists up to 62 days of events, including repeats |
| `get_event` | Reads one event's notes, organizer and attendees |
| `find_free_time` | Finds openings between two times of day |

## Draft

| Tool | Needs |
|---|---|
| `draft_message` | Compose |
| `draft_reply`, `draft_reply_all` | Reply |
| `draft_forward` | Forward. Including files also needs attachment read and send attachments. |
| `update_draft`, `discard_draft` | Works on local drafts that haven't been saved to the mailbox |
| `list_drafts`, `get_draft` | Always available (local drafts) |
| `save_native_draft` | Drafting. Saves a local draft to your mailbox once. |
| `list_native_drafts`, `get_native_draft` | Always available (your mailbox's Drafts folder) |

Creating a draft saves it to your mailbox right away unless you pass `stage_only: true`. With staging, the assistant can call `update_draft` as often as you like, then `save_native_draft` once:

```json
{
  "to": ["someone@example.org"],
  "subject": "Schedule",
  "stage_only": true,
  "html": "<h2 style='color:#165c52'>Schedule</h2><table><tr><th>Task</th><th>Day</th></tr><tr><td>Review</td><td>Tuesday</td></tr></table>"
}
```

**Formatting.** Headings, tables, lists, quotes, links, code, alignment, colors, sizes, spacing and borders are kept. Scripts, remote images, stylesheets and other CSS are removed. A plain-text version is created for you if you leave out `body`. Mail apps vary in how they show formatting.

**Embedded images.** Add a PNG, JPEG or GIF attachment with an `inline_id` such as `logo`, then use `<img src="cid:logo" alt="Company logo">`. Each image needs a matching ID.

**Attachments.** Up to 10 files and 5 MB in total. Use either `{message_id, attachment_id}` from an existing message or `{filename, mime, data_base64}`.

**Forwards.** Write only your introduction, and the original is quoted for you. Set `preserve_formatting: true` to keep its formatting, without images. That needs HTML read.

`send_draft` and `send_reply` also exist, but they're turned off in every setup the installer creates.

## Organize

| Tool | Needs |
|---|---|
| `set_message_read`, `mark_all_read`, `undo_mark_all_read` | Mark read |
| `set_message_starred` | Star |
| `create_folder` | Create folder |
| `copy_message` | Copy |
| `move_message`, `restore_message` | Move |
| `archive_message` | Move and archive |
| `trash_message` | Move and trash |
| `bulk_move_messages`, `undo_bulk_move` | Move and bulk move |
| `bulk_trash_messages` | Move, trash, bulk move and bulk trash |

Bulk tools show a preview first, then need the same list and a one-time token to go ahead. The assistant can supply that token itself, so ask your assistant to check with you before it changes anything.

Moving needs a server that supports `MOVE` and `UIDPLUS`. Your provider may empty Trash on its own schedule. If a result comes back as unknown, look in both folders before trying again.
