"""Stage locally and optionally save into your mail app for review."""
import base64
import hashlib
import os
import re
from email.message import EmailMessage
from email.utils import make_msgid

from . import rich
from .rich import clean as _clean

from mailbridge import mail, store


def _require(key):
    if os.getenv(key, 'true' if key == 'ALLOW_REPLY' else 'false').lower() != 'true':
        raise ValueError(f'{key} must be true')


def draft_message(to: list[str], subject: str, body: str = '', cc: list[str] | None = None,
                  bcc: list[str] | None = None, html: str | None = None,
                  attachments: list[dict[str, str]] | None = None, stage_only: bool = False) -> dict:
    """Prepare mail for review; in native mode review and send in your mail app. Use bare email addresses. Attachments: up to 10, 5 MB total;
    each {message_id,attachment_id} or {filename,mime,data_base64}. For embedded PNG/JPEG/GIF add inline_id to an attachment and reference img src="cid:ID". Use html for rich text, headings, links, tables and inline styles. Omit body for automatic plain text. Set stage_only=true to edit locally before save_native_draft."""
    _require('ALLOW_COMPOSE')
    return _create('message', to, subject, body, cc, bcc, html, attachments=attachments, stage_only=stage_only)


def _validate(payload, subject, body):
    if not body.strip() or len(body) > 100000 or '\0' in body:
        raise ValueError('Body must contain 1–100000 characters')
    if len(subject) > 950 or not subject.isprintable():
        raise ValueError('Subject must be printable and at most 950 characters')
    addresses = payload['to'] + payload['cc'] + payload['bcc']
    if not payload['to'] or len(addresses) > 50 or len(set(a.lower() for a in addresses)) != len(addresses):
        raise ValueError('Provide To and at most 50 unique recipients')
    for address in addresses:
        if (len(address) > 254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9.-]+", address)
                or '..' in address or address.startswith('.') or '.@' in address
                or any(not label or len(label) > 63 or label.startswith('-') or label.endswith('-')
                       for label in address.split('@')[1].split('.'))):
            raise ValueError('Use valid bare ASCII email addresses')


def _create(kind, to, subject, body, cc, bcc, html, mid='', refs='', attachments=None, quote=None, stage_only=False, formatted_quote=None):
    payload = dict(kind=kind, to=to, cc=cc or [], bcc=bcc or [],
                   html=_clean(html), sender=os.getenv('MAIL_ADDRESS', '').strip())
    rich.check_plain(body)
    if payload['html'] and not body:
        body = rich.text(payload['html'])
    if quote is not None:
        body += '\n\n' + quote
        payload['quote_length'] = len(quote) + 2
        if formatted_quote or payload['html']:
            from html import escape
            suffix = formatted_quote or rich.quote_text(quote)
            intro = payload['html'] or '<pre>' + escape(body[:-payload['quote_length']]) + '</pre>'
            payload['html'] = rich.forward(intro, suffix)
            payload['html_quote_length'] = len(suffix)
    _validate(payload, subject, body)
    payload['attachments'] = _freeze(attachments)
    rich.validate_images(payload)
    from . import native
    key = store.create_draft(', '.join(to), subject, body, mid, refs, payload=payload)
    return native.auto_save(key) if native.native_mode() and not stage_only else get_draft(key)


def get_draft(draft_id: str) -> dict:
    """Inspect a local draft."""
    return dict(store.get_draft(draft_id), draft_id=draft_id)


def list_drafts() -> dict:
    """List the last 100 local draft summaries."""
    return {'drafts': [dict(row, draft_id=row['id']) for row in store.list_drafts()]}


def _check(row):
    _require({'message': 'ALLOW_COMPOSE', 'forward': 'ALLOW_FORWARD',
              'reply': 'ALLOW_REPLY', 'reply_all': 'ALLOW_REPLY'}[row.get('kind', 'reply')])
    if row.get('attachments'):
        _require('ALLOW_SEND_ATTACHMENTS')


def message(row, user):
    if row.get('sender', user) != user:
        raise ValueError('Sender changed')
    msg = EmailMessage()
    msg['From'] = user
    msg['To'] = row['recipient']
    if row.get('cc'):
        msg['Cc'] = ', '.join(row['cc'])
    msg['Subject'] = row['subject']
    # Use the mailbox domain: the default would expose this computer's hostname.
    msg['Message-ID'] = make_msgid(idstring=row['id'], domain=user.rsplit('@', 1)[1])
    if row['in_reply_to']:
        msg['In-Reply-To'] = row['in_reply_to']
    if row['references_header']:
        msg['References'] = row['references_header']
    msg.set_content(row['body'])
    if row.get('html'):
        msg.add_alternative(row['html'], subtype='html')
        alternative = msg.get_body(('html',))
        for image in row.get('attachments', []):
            if 'inline_id' in image:
                alternative.add_related(base64.b64decode(image['data_base64'], validate=True),
                    maintype='image', subtype=image['mime'].split('/')[1], disposition='inline',
                    filename=image['filename'], cid='<'+image['inline_id']+'>')
    for item in row.get('attachments', []):
        if 'inline_id' in item:
            continue
        major, minor = item['mime'].split('/')
        msg.add_attachment(base64.b64decode(item['data_base64'], validate=True),
                           maintype=major, subtype=minor, filename=item['filename'])
    return msg


def _smtp(row):
    user, password = mail.credentials()
    msg = message(row, user)
    recipients = row['to'] + row['cc'] + row['bcc']
    from .providers import settings
    with settings().submission(password) as smtp:
        if smtp.send_message(msg, from_addr=user, to_addrs=recipients):
            raise RuntimeError('SMTP recipient refusal')


def send_draft(draft_id: str) -> dict:
    """Disabled in native mode. Local mode only: send an approved snapshot once."""
    from . import native
    if native.native_mode() or os.getenv('ALLOW_DIRECT_SEND','false').lower() != 'true':
        raise ValueError('Sending disabled. Review and send in your mail app.')
    row = store.begin_send(draft_id, check=_check)
    try:
        if 'kind' in row:
            _smtp(row)
        else:
            mail.smtp_send(row)
    except Exception as exc:
        store.finish_send(draft_id, 'unknown', type(exc).__name__)
        raise RuntimeError('Send outcome unknown; investigate manually, never retry blindly.') from None
    store.finish_send(draft_id, 'sent')
    return {'draft_id': draft_id, 'state': 'sent', 'notice': 'SMTP acceptance does not guarantee delivery.'}


def update_draft(draft_id: str, body: str | None = None, subject: str | None = None,
                 to: list[str] | None = None, cc: list[str] | None = None,
                 bcc: list[str] | None = None, html: str | None = None,
                  attachments: list[dict[str, str]] | None = None) -> dict:
    """Edit a pending local draft, revoking approval. Supply complete html to regenerate plain text. Empty html strips formatting.
    Pass attachments=[] to remove all. Replies have fixed recipients; forward body edits change only the introduction."""
    row = store.get_draft(draft_id, include_data=True)
    _check(row)
    if row.get('kind', 'reply') in ('reply', 'reply_all') and any(v is not None for v in (to, cc, bcc)):
        raise ValueError('Reply recipients are fixed; compose a new message instead')
    payload = dict(kind=row.get('kind', 'reply'), sender=row.get('sender', os.getenv('MAIL_ADDRESS', '').strip()),
                   to=row.get('to', [row['recipient']]) if to is None else to,
                   cc=row.get('cc', []) if cc is None else cc,
                   bcc=row.get('bcc', []) if bcc is None else bcc,
                   attachments=row.get('attachments', []) if attachments is None else _freeze(attachments),
                   html=row.get('html') if html is None else _clean(html))
    if body is not None:
        rich.check_plain(body)
    if html and body is None:
        body = rich.text(payload['html'])
    if body is not None and html is None and row.get('html'):
        raise ValueError('Also supply updated HTML, or html="" to switch to plain text')
    if payload['kind'] == 'forward':
        if payload['html']:
            length = row.get('html_quote_length')
            suffix = row['html'][-length:] if length else rich.quote_text(row['body'][-row['quote_length']+2:])
            if html:
                payload['html'] = rich.forward(payload['html'], suffix)
            payload['html_quote_length'] = len(suffix)
        payload['quote_length'] = row['quote_length']
        if body is not None:
            body += row['body'][-row['quote_length']:]
    subject = row['subject'] if subject is None else subject
    body = row['body'] if body is None else body
    _validate(payload, subject, body)
    rich.validate_images(payload)
    store.revise(draft_id, row['snapshot'], payload=payload, subject=subject, body=body)
    return get_draft(draft_id)


def discard_draft(draft_id: str) -> dict:
    """Permanently prevent sending a local pending or approved draft. Retains its audit record."""
    row = store.get_draft(draft_id)
    store.revise(draft_id, row['snapshot'])
    return {'draft_id': draft_id, 'state': 'discarded'}


def draft_reply_all(message_id: str, body: str = '', html: str | None = None,
                  attachments: list[dict[str, str]] | None = None, stage_only: bool = False) -> dict:
    """Use html for formatting; stage_only for local edits. Reply to sender/Reply-To and visible To/Cc recipients, excluding this account and duplicates."""
    _require('ALLOW_REPLY')
    user = os.getenv('MAIL_ADDRESS', '').strip().lower()
    if not user:
        raise ValueError('Set MAIL_ADDRESS before replying to all')
    from mailbridge import reading
    msg = reading.body_message(message_id)
    recipient, subject, mid, refs = mail.reply_fields(msg)
    seen = {user}
    to, cc = [], []
    if recipient.lower() not in seen:
        to.append(recipient)
        seen.add(recipient.lower())
    for field, dest in [('To', to), ('Cc', cc)]:
        for header in msg.get_all(field, []):
            if header.defects:
                raise ValueError('Invalid address header')
            for address in header.addresses:
                if address.addr_spec.lower() not in seen:
                    seen.add(address.addr_spec.lower())
                    dest.append(address.addr_spec)
    if not to and cc:
        to.append(cc.pop(0))
    return _create('reply_all', to, subject, body, cc, [], html, mid, refs, attachments, stage_only=stage_only)


MAX_ATTACHMENTS = 10
MAX_TOTAL_BYTES = 5_000_000


def _freeze(items):
    if not items:
        return []
    _require('ALLOW_SEND_ATTACHMENTS')
    if len(items) > MAX_ATTACHMENTS:
        raise ValueError('Maximum 10 attachments')
    remaining = MAX_TOTAL_BYTES
    frozen = []
    for item in items:
        item = item.copy()
        inline_id = item.pop('inline_id', None)
        if set(item) == {'message_id', 'attachment_id'}:
            from mailbridge import reading
            name, mime, data = reading.attachment(item['message_id'], item['attachment_id'])
        elif set(item) == {'filename', 'mime', 'data_base64'}:
            name, mime, encoded = item['filename'], item['mime'], item['data_base64']
            if len(encoded) > ((remaining + 2) // 3) * 4:
                raise ValueError('Attachment size limit exceeded')
            data = base64.b64decode(encoded, validate=True)
        else:
            raise ValueError('Expected message_id + attachment_id or filename + mime + data_base64')
        remaining -= len(data)
        if remaining < 0:
            raise ValueError('Attachment size limit exceeded')
        if not name or len(name) > 200 or not name.isprintable() or '/' in name or '\\' in name:
            raise ValueError('Invalid attachment filename')
        if not re.fullmatch(r'[a-zA-Z0-9.+_-]{1,64}/[a-zA-Z0-9.+_-]{1,100}', mime) or mime.lower().startswith(('multipart/', 'message/')):
            raise ValueError('Invalid attachment MIME type')
        frozen.append(dict(filename=name, mime=mime, size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                           data_base64=base64.b64encode(data).decode('ascii')))
        if inline_id is not None:
            rich.check_image(inline_id, mime, data)
            frozen[-1]['inline_id'] = inline_id
    return frozen


def draft_forward(message_id: str, to: list[str], body: str = '', cc: list[str] | None = None,
                  bcc: list[str] | None = None, include_attachments: bool = False,
                  html: str | None = None, stage_only: bool = False, preserve_formatting: bool = False) -> dict:
    """Use html for the introduction only. preserve_formatting quotes sanitized original HTML without images (requires HTML read). stage_only defers mailbox save. Attachments are opt-in."""
    _require('ALLOW_FORWARD')
    if include_attachments:
        _require('ALLOW_SEND_ATTACHMENTS')
    from mailbridge import reading
    if preserve_formatting:
        _require('ALLOW_HTML_READ')
    source = reading.body_message(message_id)
    original = mail.message_details(source)
    if original['body_truncated'] or not original['body_text'].strip():
        raise ValueError('Forward requires a complete plain-text original')
    quoted = ('---------- Forwarded message ----------\n'
              'From: {from}\nDate: {date}\nSubject: {subject}\nTo: {to}\n\n{body_text}').format_map(original)
    formatted_quote = None
    if preserve_formatting:
        alternative = source.get_body(('html',))
        if alternative is None:
            raise ValueError('No complete HTML original available; use the plain quote')
        markup = rich.clean(alternative.get_content(), allow_images=False)
        if not markup:
            raise ValueError('Empty formatted original')
        formatted_quote = rich.quote_text(quoted[:-len(original['body_text'])], markup)
    items = []
    if include_attachments:
        from mailbridge import reading
        items = [dict(message_id=message_id, attachment_id=item['attachment_id'])
                 for item in reading.list_attachments(message_id)['attachments']]
    return _create('forward', to, 'Fwd: ' + original['subject'], body,
                   cc, bcc, html, attachments=items, quote=quoted, stage_only=stage_only, formatted_quote=formatted_quote)


def register(mcp):
    from mcp.types import ToolAnnotations

    for fn in (draft_message, draft_forward, draft_reply_all, list_drafts, get_draft,
               update_draft, discard_draft, send_draft):
        read_only = fn in (list_drafts, get_draft)
        mcp.tool(annotations=ToolAnnotations(
            readOnlyHint=read_only, destructiveHint=fn in (update_draft, discard_draft, send_draft),
            idempotentHint=read_only, openWorldHint=not read_only and fn != discard_draft,
        ))(fn)
