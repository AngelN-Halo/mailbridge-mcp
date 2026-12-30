"""Opt-in IMAP organization. Never emulate MOVE with deletion or expunge."""
from contextlib import closing, contextmanager, suppress
import json
import os
import secrets
import time
import re
import uuid

from mailbridge import mail, store, providers


def _require(*permissions):
    for name in permissions:
        if os.getenv(name, '').lower() != 'true':
            raise ValueError(f'Disabled; requires {name}=true')


@contextmanager
def _session():
    client = mail.open_imap()
    try:
        yield client
    finally:
        with suppress(Exception):
            client.logout()


def _audit(db, key, action, status, detail):
    row = {'id': key, 'subject': '', 'recipient': ''}
    store.audit(db, row, action, 'mcp', status, detail)


@contextmanager
def _change(action, detail, key=None, claim=None, finish=None):
    key = key or uuid.uuid4().hex
    with closing(store.connect()) as db:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if claim:
                claim(db)
            _audit(db, key, action, 'started', detail)
        try:
            yield key
            with db:
                db.execute('BEGIN IMMEDIATE')
                if finish:
                    finish(db)
                _audit(db, key, action, 'completed', detail)
        except Exception as exc:
            with suppress(Exception), db:
                db.execute('BEGIN IMMEDIATE')
                if claim:
                    state = 'undo_unknown' if action == 'undo_bulk_move' else 'unknown'
                    db.execute('UPDATE organize_batches SET state=? WHERE id=?', (state, key))
                _audit(db, key, action, 'unknown', type(exc).__name__)
            raise RuntimeError(f'Outcome unknown ({key}); check the mailbox before retrying.') from None


def create_folder(folder: str) -> dict:
    """Create and verify an ASCII folder. Requires ALLOW_CREATE_FOLDER."""
    _require('ALLOW_CREATE_FOLDER')
    name = mail.folder_name(folder)
    with _session() as client, _change('create_folder', folder):
        if client.create(name)[0] != 'OK':
            raise ValueError('CREATE failed')
        mail.select(client, folder)
    return {'folder': folder, 'status': 'completed'}


def _number(value):
    if not (value.isascii() and value.isdecimal() and len(value) <= 10
            and not value.startswith('0') and int(value) <= 4294967295):
        raise ValueError('Invalid UID or UIDVALIDITY')
    return value


def _persistent(client):
    if 'UIDNOTSTICKY' in getattr(client, 'untagged_responses', {}):
        raise ValueError('UIDNOTSTICKY folders cannot be identified safely')


def _verify(client, uids, *criteria, absent=False):
    _persistent(client)
    status, data = client.uid('SEARCH', None, 'UID', ','.join(uids), *criteria)
    if status == 'OK' and data == [None]:
        data = [b'']  # some servers send no SEARCH line when nothing matches
    if status != 'OK' or not data or len(data) != 1 or not isinstance(data[0], bytes):
        raise ValueError('Invalid UID search response')
    if sorted(data[0].decode('ascii').split()) != ([] if absent else sorted(uids)):
        raise ValueError('UID set or flags changed; refresh message IDs')


def set_message_starred(message_id: str, starred: bool = True) -> dict:
    """Set or clear the message star without changing other flags. Requires ALLOW_STAR."""
    _require('ALLOW_STAR')
    folder, validity, uid = mail.decode_id(message_id)
    with _session() as client:
        mail.select_writable(client, folder, _number(validity))
        _verify(client, [_number(uid)])
        with _change('set_message_starred', f'{starred}:{message_id}'):
            op = '+FLAGS.SILENT' if starred else '-FLAGS.SILENT'
            if client.uid('STORE', uid, op, r'(\Flagged)')[0] != 'OK':
                raise ValueError('STORE failed')
            _verify(client, [uid], 'FLAGGED' if starred else 'UNFLAGGED')
    return {'status': 'completed', 'message_id': message_id, 'starred': starred}


def _flags(client, folder):
    mail.folder_name(folder)
    if folder != folder.strip() or '&' in folder:
        raise ValueError('Use an exact ASCII folder name without modified UTF-7')
    status, lines = client.list()
    if status != 'OK':
        raise ValueError('Cannot verify folder type')
    quoted = mail.folder_name(folder).encode()
    matches = []
    for line in lines:
        if not isinstance(line, bytes):
            continue
        match = re.fullmatch(rb'\(([^)]*)\) (?:NIL|"[^"]*") (.+)', line)
        if match and match[2] in (quoted, folder.encode()):
            matches.append(match[1].lower().split())
    if len(matches) != 1:
        raise ValueError('Use an exact listed folder name')
    return matches[0]


def _keeps_all(flags):
    """Gmail's All Mail holds every message, so moving one elsewhere leaves it there."""
    return os.getenv('MAIL_PROVIDER') == 'gmail' and b'\\all' in flags


def _is_trash(client, folder):
    flags = _flags(client, folder)
    if b'\\archive' in flags or _keeps_all(flags):
        _require('ALLOW_ARCHIVE')
    return (folder.lower() in ('trash', 'bin', 'deleted items', 'deleted messages')
            or b'\\trash' in flags)


def _prepare(client, action, source, validity, uids, destination, writable=True):
    if destination.casefold() == 'archive' and action != 'copy_message':
        _require('ALLOW_ARCHIVE')
    command = 'COPY' if action == 'copy_message' else 'MOVE'
    required = {'UIDPLUS'} if command == 'COPY' else {'MOVE', 'UIDPLUS'}
    supported = set(client.capabilities)
    if os.getenv('MAIL_PROVIDER') == 'icloud':
        supported.add('MOVE')  # iCloud accepts it without announcing it
    if not required.issubset(supported):
        raise ValueError(f'Requires native {command} with UIDPLUS; no fallback')
    if source.lower() == destination.lower():
        raise ValueError('Destination must differ from source')
    if _is_trash(client, destination) != (action in ('trash_message', 'bulk_trash_messages')):
        raise ValueError('Trash requires a dedicated trash tool')
    dest_validity = _number(mail.select(client, destination))
    _persistent(client)
    if writable:
        mail.select_writable(client, source, validity)
    elif mail.select(client, source) != validity:
        raise ValueError('Source UIDVALIDITY changed')
    _verify(client, uids)
    return dest_validity


def _expand(uid_set, size):
    result = []
    for part in uid_set.split(','):
        first, _, last = part.partition(':')
        start = int(_number(first))
        end = int(_number(last)) if ':' in part else start
        if end < start or end - start >= size - len(result):
            raise ValueError('Invalid COPYUID range')
        result.extend(str(i) for i in range(start, end + 1))
    if len(set(result)) != size or len(result) != size:
        raise ValueError('Incomplete or duplicate COPYUID')
    return result


def _transfer(client, action, source, uids, destination, dest_validity):
    copy = action == 'copy_message'
    stays = (action not in ('trash_message', 'bulk_trash_messages')
             and os.getenv('MAIL_PROVIDER') == 'gmail' and _keeps_all(_flags(client, source)))
    client.response('COPYUID')  # discard any earlier response
    status, _ = client.uid('COPY' if copy else 'MOVE', ','.join(uids), mail.folder_name(destination))
    if status != 'OK':
        raise ValueError('Transfer failed')
    _, codes = client.response('COPYUID')
    code, = codes
    validity, before, after = code.decode('ascii').split()
    if validity != dest_validity or _expand(before, len(uids)) != uids:
        raise ValueError('Mismatched COPYUID')
    new = _expand(after, len(uids))
    if not stays:
        _verify(client, uids, absent=not copy)
    if mail.select(client, destination) != validity:
        raise ValueError('Destination UIDVALIDITY changed')
    _verify(client, new)
    return new


def _single(action, message_id, destination):
    source, validity, uid = mail.decode_id(message_id)
    uids = [_number(uid)]
    with _session() as client:
        current = _prepare(client, action, source, _number(validity), uids, destination)
        with _change(action, f'{message_id} -> {destination}'):
            new, = _transfer(client, action, source, uids, destination, current)
    return {'status': 'completed', 'message_id': mail.encode_id(destination, current, new)}


def move_message(message_id: str, destination: str) -> dict:
    """Move one message to a non-Trash folder. Returns the new message ID."""
    _require('ALLOW_MOVE')
    return _single('move_message', message_id, destination)


def copy_message(message_id: str, destination: str) -> dict:
    """Copy one message to a non-Trash folder and return the copy's ID."""
    _require('ALLOW_COPY')
    return _single('copy_message', message_id, destination)


def archive_message(message_id: str) -> dict:
    """Move a message into Archive using ALLOW_MOVE and ALLOW_ARCHIVE."""
    _require('ALLOW_MOVE', 'ALLOW_ARCHIVE')
    return _single('archive_message', message_id, providers.special('Archive'))


def trash_message(message_id: str) -> dict:
    """Move to Trash, where your provider may automatically purge mail. Never expunges."""
    _require('ALLOW_MOVE', 'ALLOW_TRASH')
    return _single('trash_message', message_id, providers.special('Trash'))


def restore_message(message_id: str, destination: str = 'INBOX') -> dict:
    """Move a message from Trash to a non-Trash folder, default INBOX."""
    _require('ALLOW_MOVE')
    if mail.decode_id(message_id)[0] != providers.special('Trash'):
        raise ValueError('Restore requires an ID from Trash')
    return _single('restore_message', message_id, destination)


def _account():
    from .providers import settings
    return settings().binding


def _preview(plan):
    token = secrets.token_urlsafe(32)
    with closing(store.connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS organize_batches (
            id TEXT PRIMARY KEY, token TEXT UNIQUE, expires INTEGER NOT NULL,
            plan TEXT NOT NULL, state TEXT NOT NULL, moved TEXT, restored TEXT)""")
        db.execute('BEGIN IMMEDIATE')
        db.execute("DELETE FROM organize_batches WHERE state='preview' AND expires<=?", (time.time(),))
        key = uuid.uuid4().hex
        db.execute("INSERT INTO organize_batches(id, token, expires, plan, state) VALUES(?,?,?,?,'preview')",
                   (key, token, int(time.time()) + 600, json.dumps(plan)))
        _audit(db, key, plan['action'], 'preview', str(len(plan['uids'])))
    return {'dry_run': True, 'changed': 0, 'preview_token': token, 'expires_in_seconds': 600,
            'count': len(plan['uids']), 'folder': plan['source'], 'destination': plan['destination'],
            'uids': plan['uids'], 'uidvalidity': plan['validity']}


def _lookup(column, value, state):
    with closing(store.connect()) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='organize_batches'").fetchone():
            row = db.execute(f'SELECT * FROM organize_batches WHERE {column}=? AND state=?', (value, state)).fetchone()
            if row:
                return row
    raise ValueError('Invalid or already used preview token or batch ID')


def _bulk(action, message_ids, destination, token):
    if not 1 <= len(message_ids) <= 100:
        raise ValueError('Provide 1–100 message IDs')
    decoded = [mail.decode_id(mid) for mid in message_ids]
    source, validity, _ = decoded[0]
    if any(pair[:2] != (source, validity) for pair in decoded):
        raise ValueError('Use one folder and UIDVALIDITY per batch')
    uids = sorted({_number(uid) for _, _, uid in decoded}, key=int)
    if len(uids) != len(decoded):
        raise ValueError('Duplicate message IDs')
    with _session() as client:
        if _is_trash(client, source):
            raise ValueError('Use restore_message for Trash')
        current = _prepare(client, action, source, _number(validity), uids, destination, token is not None)
        plan = dict(action=action, account=_account(), source=source, validity=validity,
                    uids=uids, destination=destination, dest_validity=current)
        if token is None:
            return _preview(plan)
        row = _lookup('token', token, 'preview')
        if json.loads(row['plan']) != plan:
            raise ValueError('Preview does not match this request')
        key = row['id']

        def claim(db):
            result = db.execute("""UPDATE organize_batches SET state='started', token=NULL
                WHERE id=? AND token=? AND state='preview' AND expires>?""", (key, token, time.time()))
            if result.rowcount != 1:
                raise ValueError('Expired or used preview; preview again')

        def finish(db):
            db.execute("UPDATE organize_batches SET state='completed', moved=? WHERE id=?", (json.dumps(new), key))

        with _change(action, str(len(uids)), key, claim, finish):
            new = _transfer(client, action, source, uids, destination, current)
    return {'status': 'completed', 'batch_id': key, 'changed': len(new), 'dry_run': False,
            'message_ids': [mail.encode_id(destination, current, uid) for uid in new]}


def bulk_move_messages(message_ids: list[str], destination: str, preview_token: str | None = None) -> dict:
    """Preview 1–100 IDs in one folder. Repeat with identical IDs, destination and one-use token within 10 minutes to move. Not for Trash."""
    _require('ALLOW_MOVE', 'ALLOW_BULK_MOVE')
    return _bulk('bulk_move_messages', message_ids, destination, preview_token)


def bulk_trash_messages(message_ids: list[str], preview_token: str | None = None) -> dict:
    """Preview 1–100 IDs; repeat with the same IDs and token within 10 minutes to move to Trash. Your provider may purge Trash."""
    _require('ALLOW_MOVE', 'ALLOW_BULK_MOVE', 'ALLOW_TRASH', 'ALLOW_BULK_TRASH')
    return _bulk('bulk_trash_messages', message_ids, providers.special('Trash'), preview_token)


def undo_bulk_move(batch_id: str) -> dict:
    """Move a verified batch back once, provided all moved IDs and both UIDVALIDITY values still match."""
    _require('ALLOW_MOVE', 'ALLOW_BULK_MOVE')
    row = _lookup('id', batch_id, 'completed')
    plan = json.loads(row['plan'])
    if plan['account'] != _account():
        raise ValueError('Batch belongs to another account')
    uids = sorted(json.loads(row['moved']), key=int)
    destination = plan['source']
    action = 'undo_bulk_move'

    def claim(db):
        result = db.execute("UPDATE organize_batches SET state='undoing' WHERE id=? AND state='completed'", (batch_id,))
        if result.rowcount != 1:
            raise ValueError('Batch already claimed')

    def finish(db):
        db.execute("UPDATE organize_batches SET state='undone', restored=? WHERE id=?", (json.dumps(new), batch_id))

    with _session() as client:
        current = _prepare(client, action, plan['destination'], plan['dest_validity'], uids, destination)
        if current != plan['validity']:
            raise ValueError('Original folder UIDVALIDITY changed')
        with _change(action, str(len(uids)), batch_id, claim, finish):
            new = _transfer(client, action, plan['destination'], uids, destination, current)
    return {'status': 'undone', 'batch_id': batch_id, 'restored': len(new),
            'message_ids': [mail.encode_id(destination, current, uid) for uid in new]}


def register(mcp):
    from mcp.types import ToolAnnotations
    for tool in (create_folder, move_message, copy_message, archive_message, trash_message,
                 restore_message, set_message_starred, bulk_move_messages, bulk_trash_messages, undo_bulk_move):
        annotations = ToolAnnotations(readOnlyHint=False, destructiveHint=tool not in (create_folder, copy_message),
                                      idempotentHint=tool is set_message_starred, openWorldHint=True)
        mcp.tool(annotations=annotations)(tool)
