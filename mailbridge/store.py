"""Durable draft, approval and audit state. SQLite transactions enforce single-use sends."""
import hashlib
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat()


def connect():
    path = os.environ.get('AUDIT_DB', '/data/audit.db')
    os.makedirs(os.path.dirname(os.path.abspath(path)), mode=0o700, exist_ok=True)
    db = sqlite3.connect(path, timeout=15, isolation_level=None)
    os.chmod(path, 0o600)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA busy_timeout=15000')
    db.executescript('''
    CREATE TABLE IF NOT EXISTS drafts (
      id TEXT PRIMARY KEY, created_at TEXT NOT NULL, recipient TEXT NOT NULL,
      subject TEXT NOT NULL, body TEXT NOT NULL, in_reply_to TEXT NOT NULL,
      references_header TEXT NOT NULL, state TEXT NOT NULL, approved_by TEXT
    );
    CREATE TABLE IF NOT EXISTS draft_payloads (
      draft_id TEXT PRIMARY KEY, payload TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS draft_reviews (
      draft_id TEXT PRIMARY KEY, snapshot TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS audit (
      id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
      action TEXT NOT NULL, actor TEXT NOT NULL, draft_id TEXT NOT NULL,
      recipient TEXT NOT NULL, subject TEXT NOT NULL, status TEXT NOT NULL,
      detail TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS flag_batches (
      id TEXT PRIMARY KEY, created_at TEXT NOT NULL, folder TEXT NOT NULL,
      uidvalidity TEXT NOT NULL, query TEXT NOT NULL, uids TEXT NOT NULL,
      count INTEGER NOT NULL, state TEXT NOT NULL
    );
    ''')
    return db


def bind_account(username):
    """Fail closed on accidental reuse of an initialized profile volume."""
    username = username.strip().casefold()
    if not username:
        raise ValueError('Missing account identity')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS profile (id INTEGER PRIMARY KEY CHECK(id=1), username TEXT NOT NULL)')
        db.execute('INSERT OR IGNORE INTO profile VALUES(1, ?)', (username,))
        if db.execute('SELECT username FROM profile WHERE id=1').fetchone()[0] != username:
            raise ValueError('Wrong account for this data volume; use a separate project')


def audit(db, row, action, actor, status, detail=''):
    db.execute('INSERT INTO audit(timestamp,action,actor,draft_id,recipient,subject,status,detail) VALUES(?,?,?,?,?,?,?,?)',
               (now(), action, actor, row['id'], row['recipient'], row['subject'], status, detail[:1000]))


def create_draft(recipient, subject, body, in_reply_to, references_header, *, payload=None):
    draft_id = uuid.uuid4().hex
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('INSERT INTO drafts VALUES(?,?,?,?,?,?,?,?,NULL)',
                   (draft_id, now(), recipient, subject, body, in_reply_to, references_header, 'pending'))
        row = db.execute('SELECT * FROM drafts WHERE id=?', (draft_id,)).fetchone()
        if payload:
            db.execute('INSERT INTO draft_payloads VALUES(?,?)', (draft_id, json.dumps(payload)))
        action = 'draft_' + (payload['kind'] if payload else 'reply')
        audit(db, row, action, 'mcp', 'pending')
        db.commit()
    return draft_id


def _load(db, draft_id):
    row = db.execute('SELECT drafts.*,payload FROM drafts LEFT JOIN draft_payloads ON id=draft_id WHERE id=?',
                     (draft_id,)).fetchone()
    if row is None:
        raise ValueError('Draft not found')
    result = dict(row)
    result.update(json.loads(result.pop('payload') or '{}'))
    content = {k: v for k, v in result.items() if k not in ('state', 'approved_by')}
    result['snapshot'] = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    return result


def get_draft(draft_id, *, include_data=False):
    with connect() as db:
        row = _load(db, draft_id)
    if not include_data:
        for attachment in row.get('attachments', []):
            attachment.pop('data_base64')
    return row


def list_drafts():
    with connect() as db:
        return [dict(row) for row in db.execute("SELECT id,created_at,recipient,subject,state,approved_by FROM drafts ORDER BY created_at DESC LIMIT 100")]


def revise(draft_id, snapshot, *, payload=None, subject=None, body=None):
    """Conditional replace or discard; SMTP claims and CLI decisions take the same write lock."""
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = _load(db, draft_id)
        if row['state'] not in ('pending', 'approved') or row['snapshot'] != snapshot:
            raise ValueError('Draft changed or is no longer editable')
        db.execute('DELETE FROM draft_reviews WHERE draft_id=?', (draft_id,))
        if payload is None:
            db.execute("UPDATE drafts SET state='discarded',approved_by=NULL WHERE id=?", (draft_id,))
            audit(db, row, 'discard_draft', 'mcp', 'discarded', snapshot)
        else:
            payload['revision'] = row.get('revision', 0) + 1
            db.execute('INSERT OR REPLACE INTO draft_payloads VALUES(?,?)', (draft_id, json.dumps(payload)))
            db.execute("UPDATE drafts SET recipient=?,subject=?,body=?,state='pending',approved_by=NULL WHERE id=?",
                       (', '.join(payload['to']), subject, body, draft_id))
            updated = _load(db, draft_id)
            audit(db, updated, 'update_draft', 'mcp', 'pending', updated['snapshot'])


def decide(draft_id, decision, actor, snapshot=None):
    if decision not in ('approved', 'rejected'):
        raise ValueError('Invalid decision')
    if not actor.strip() or len(actor) > 200:
        raise ValueError('An operator identity is required (maximum 200 characters)')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM drafts WHERE id=?', (draft_id,)).fetchone()
        if row is None or row['state'] != 'pending':
            db.rollback()
            raise ValueError('Draft not found or not pending')
        row = _load(db, draft_id)
        if snapshot is not None and snapshot != row['snapshot']:
            raise ValueError('Draft changed during review; inspect the new draft')
        db.execute('INSERT INTO draft_reviews VALUES(?,?)', (draft_id, row['snapshot']))
        db.execute('UPDATE drafts SET state=?, approved_by=? WHERE id=?', (decision, actor, draft_id))
        audit(db, row, 'approval', actor, decision, row['snapshot'])
        db.commit()


def begin_send(draft_id, check=None):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM drafts WHERE id=?', (draft_id,)).fetchone()
        if row is None or row['state'] != 'approved':
            db.rollback()
            raise ValueError('Draft not found or not approved; a human must approve it first')
        row = _load(db, draft_id)
        seal = db.execute('SELECT snapshot FROM draft_reviews WHERE draft_id=?', (draft_id,)).fetchone()
        # Pre-upgrade replies have no seal. Extended drafts always require one and a policy check.
        if seal and seal['snapshot'] != row['snapshot']:
            raise ValueError('Draft changed since approval')
        if 'kind' in row and (not seal or not check):
            raise ValueError('Extended drafts require reviewed send_draft')
        if check:
            check(row)
        db.execute("UPDATE drafts SET state='sending' WHERE id=?", (draft_id,))
        audit(db, row, 'send_draft' if 'kind' in row else 'send_reply', 'mcp', 'sending')
        db.commit()
        return dict(row)


def finish_send(draft_id, state, detail=''):
    if state not in ('sent', 'unknown'):
        raise ValueError('Invalid send state')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM drafts WHERE id=?', (draft_id,)).fetchone()
        if row is None or row['state'] != 'sending':
            db.rollback()
            raise ValueError('Draft not in sending state')
        db.execute('UPDATE drafts SET state=? WHERE id=?', (state, draft_id))
        extended = db.execute('SELECT 1 FROM draft_payloads WHERE draft_id=?', (draft_id,)).fetchone()
        audit(db, row, 'send_draft' if extended else 'send_reply', 'mcp', state, detail)
        db.commit()


def audit_flag(message_id, seen, status, detail=''):
    # No email subject or body is needed for a flag action. The opaque ID is the target.
    row = {'id': message_id, 'recipient': '', 'subject': ''}
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        audit(db, row, 'set_message_read', 'mcp', status, detail or ('read' if seen else 'unread'))
        db.commit()


# Bulk mark-read batches. UIDs are recorded before any flag changes so a batch can always be undone.
BATCH_TRANSITIONS = {
    'completed': {'started'}, 'unknown': {'started'},
    'undoing': {'completed', 'unknown', 'undo_unknown'},
    'undone': {'undoing'}, 'undo_unknown': {'undoing'},
}


def _batch_audit(db, row, status, detail=''):
    audit(db, {'id': row['id'], 'recipient': '', 'subject': ''}, 'mark_all_read', 'mcp', status,
          detail or f"{row['count']} messages in {row['folder']}")


def begin_flag_batch(batch_id, folder, uidvalidity, query, uids):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('INSERT INTO flag_batches VALUES(?,?,?,?,?,?,?,?)',
                   (batch_id, now(), folder, uidvalidity, query or '', json.dumps(uids), len(uids), 'started'))
        _batch_audit(db, db.execute('SELECT * FROM flag_batches WHERE id=?', (batch_id,)).fetchone(), 'started')
        db.commit()


def set_batch_state(batch_id, state, detail=''):
    """Move a batch along BATCH_TRANSITIONS atomically; returns the batch with uids decoded."""
    if state not in BATCH_TRANSITIONS:
        raise ValueError('Invalid batch state')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM flag_batches WHERE id=?', (batch_id,)).fetchone()
        if row is None or row['state'] not in BATCH_TRANSITIONS[state]:
            db.rollback()
            raise ValueError('Batch not found or not in a state that allows this' if state != 'undoing'
                             else 'Batch not found, already undone, or still in progress')
        db.execute('UPDATE flag_batches SET state=? WHERE id=?', (state, batch_id))
        _batch_audit(db, row, state, detail)
        db.commit()
        result = dict(row)
        result['uids'] = json.loads(row['uids'])
        result['state'] = state
        return result


def list_flag_batches(limit=20):
    with connect() as db:
        return [dict(r) for r in db.execute('SELECT id,created_at,folder,query,count,state FROM flag_batches ORDER BY created_at DESC LIMIT ?', (limit,))]
