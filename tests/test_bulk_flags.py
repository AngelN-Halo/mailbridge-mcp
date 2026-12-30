"""mark_all_read / undo_mark_all_read against a fake IMAP mailbox."""
import pytest
from mailbridge import mail, server, store


class FakeMailbox:
    """Minimal IMAP: UIDs -> seen flag, UID SEARCH (UNSEEN/SEEN/UID set/TEXT), UID STORE, FETCH headers."""
    def __init__(self, unread=(), read=(), validity=b'42'):
        self.flags = {str(u): False for u in unread} | {str(u): True for u in read}
        self.validity = validity
        self.commands = []
        self.fail_store = False
    def select(self, folder, readonly):
        self.commands.append(('select', folder, readonly))
        return 'OK', [b'1']
    def response(self, key): return key, [self.validity]
    def uid(self, command, arg, *args):
        self.commands.append((command, arg, *args))
        if command == 'SEARCH':
            crit = list(args)
            uids = sorted(self.flags, key=int)
            if 'UID' in crit:
                wanted = set(crit[crit.index('UID') + 1].split(','))
                uids = [u for u in uids if u in wanted]
            if 'UNSEEN' in crit: uids = [u for u in uids if not self.flags[u]]
            if 'SEEN' in crit: uids = [u for u in uids if self.flags[u]]
            return 'OK', [' '.join(uids).encode()]
        if command == 'STORE':
            if self.fail_store: return 'NO', [b'fail']
            for u in arg.split(','):
                if u in self.flags: self.flags[u] = args[0].startswith('+')
            return 'OK', [None]
        if command == 'FETCH':
            seen = b'\\Seen' if self.flags[arg] else b''
            return 'OK', [(b'1 (UID ' + arg.encode() + b' FLAGS (' + seen + b') BODY[HEADER] {20}', b'Subject: hi ' + arg.encode() + b'\r\n\r\n'), b')']
        raise AssertionError(command)
    def logout(self): pass


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv('AUDIT_DB', str(tmp_path / 'audit.db'))
    monkeypatch.setenv('ALLOW_MARK_READ', 'true')
    box = FakeMailbox(unread=[3, 5, 9], read=[1, 2])
    monkeypatch.setattr(mail, 'open_imap', lambda: box)
    return box


def unread(box): return sorted((u for u, s in box.flags.items() if not s), key=int)


def test_dry_run_changes_nothing_and_uses_readonly(env):
    result = server.mark_all_read()
    assert result['dry_run'] and result['unread_count'] == 3 and result['changed'] == 0
    assert [m['subject'] for m in result['sample']] == ['hi 9', 'hi 5', 'hi 3']
    assert unread(env) == ['3', '5', '9']
    assert all(c[0] != 'STORE' for c in env.commands)
    assert ('select', '"INBOX"', True) in env.commands and ('select', '"INBOX"', False) not in env.commands


def test_apply_marks_only_found_messages_and_undo_restores(env):
    result = server.mark_all_read(expected_count=3)
    assert result['status'] == 'completed' and result['changed'] == 3
    assert unread(env) == []
    stores = [c for c in env.commands if c[0] == 'STORE']
    assert stores == [('STORE', '3,5,9', '+FLAGS.SILENT', '(\\Seen)')]  # explicit UIDs, never 1:*
    env.flags['10'] = False  # new mail after the batch is not part of it
    undone = server.undo_mark_all_read(result['batch_id'])
    assert undone['restored'] == 3 and unread(env) == ['3', '5', '9', '10']
    assert env.flags['1'] and env.flags['2']  # previously read mail untouched
    with pytest.raises(ValueError, match='already undone'):
        server.undo_mark_all_read(result['batch_id'])
    with store.connect() as db:
        rows = [(r['action'], r['status']) for r in db.execute('SELECT * FROM audit ORDER BY id')]
    assert rows == [('mark_all_read', s) for s in ('started', 'completed', 'undoing', 'undone')]


def test_count_mismatch_refuses_without_recording(env):
    with pytest.raises(ValueError, match='Unread count is now 3, not 2'):
        server.mark_all_read(expected_count=2)
    assert unread(env) == ['3', '5', '9']
    assert store.list_flag_batches() == []


def test_query_narrows_search(env):
    server.mark_all_read(query='amazon', expected_count=3)
    search = [c for c in env.commands if c[0] == 'SEARCH'][0]
    assert search[2:] == ('UNSEEN', 'TEXT', '"amazon"')


def test_nothing_unread(env):
    env.flags = {'1': True}
    assert server.mark_all_read(expected_count=0)['status'] == 'nothing_to_do'
    assert store.list_flag_batches() == []


def test_store_failure_is_recorded_and_undoable(env):
    env.fail_store = True
    with pytest.raises(RuntimeError, match='undo_mark_all_read can revert'):
        server.mark_all_read(expected_count=3)
    [batch] = store.list_flag_batches()
    assert batch['state'] == 'unknown' and batch['count'] == 3
    env.fail_store = False
    assert server.undo_mark_all_read(batch['id'])['status'] == 'undone'


def test_undo_refuses_when_uidvalidity_changed(env):
    batch_id = server.mark_all_read(expected_count=3)['batch_id']
    env.validity = b'99'
    with pytest.raises(RuntimeError, match='UIDVALIDITY'):
        server.undo_mark_all_read(batch_id)
    assert unread(env) == []
    assert store.list_flag_batches()[0]['state'] == 'undo_unknown'


def test_large_batches_are_chunked(env, monkeypatch):
    monkeypatch.setattr(mail, 'STORE_CHUNK', 2)
    server.mark_all_read(expected_count=3)
    assert [c[1] for c in env.commands if c[0] == 'STORE'] == ['3,5', '9']


def test_requires_opt_in_and_valid_batch_id(env, monkeypatch):
    with pytest.raises(ValueError, match='Invalid batch_id'):
        server.undo_mark_all_read('nope')
    monkeypatch.setenv('ALLOW_MARK_READ', 'false')
    for call in (lambda: server.mark_all_read(), lambda: server.undo_mark_all_read('0' * 32)):
        with pytest.raises(ValueError, match='disabled'):
            call()
    assert all(c[0] != 'STORE' for c in env.commands)
