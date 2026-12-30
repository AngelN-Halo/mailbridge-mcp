import pytest
from mailbridge import mail, server, store

class FakeIMAP:
    def __init__(self, uidvalidity=b'42'):
        self.validity = uidvalidity
        self.seen = False
        self.commands = []
    def select(self, folder, readonly):
        self.commands.append(('select', folder, readonly))
        return 'OK', [b'1']
    def response(self, key): return key, [self.validity]
    def uid(self, command, uid, *args):
        self.commands.append((command, uid, *args))
        if command == 'STORE':
            self.seen = args[0].startswith('+')
            return 'OK', [None]
        return 'OK', [b'1 (UID 7 FLAGS (\\Seen))' if self.seen else b'1 (UID 7 FLAGS ())']
    def logout(self): pass

def test_flag_update_checks_uidvalidity_and_verifies(monkeypatch):
    client = FakeIMAP()
    monkeypatch.setattr(mail, 'open_imap', lambda: client)
    mid = mail.encode_id('INBOX', '42', '7')
    mail.set_seen(mid, True)
    assert client.seen and client.commands[0] == ('select', '"INBOX"', False)
    mail.set_seen(mid, False)
    assert not client.seen
    assert [c[0] for c in client.commands].count('FETCH') == 2

def test_stale_uidvalidity_never_changes_flag(monkeypatch):
    client = FakeIMAP(b'99')
    monkeypatch.setattr(mail, 'open_imap', lambda: client)
    with pytest.raises(ValueError, match='UIDVALIDITY'):
        mail.set_seen(mail.encode_id('INBOX', '42', '7'), True)
    assert all(c[0] != 'STORE' for c in client.commands)

def test_flags_require_opt_in_and_are_audited(monkeypatch, tmp_path):
    monkeypatch.setenv('AUDIT_DB', str(tmp_path / 'audit.db'))
    monkeypatch.delenv('ALLOW_MARK_READ', raising=False)
    mid = mail.encode_id('INBOX', '42', '7')
    with pytest.raises(ValueError, match='disabled'):
        server.set_message_read(mid)
    monkeypatch.setenv('ALLOW_MARK_READ', 'true')
    monkeypatch.setattr(mail, 'set_seen', lambda message_id, seen: None)
    assert server.set_message_read(mid)['status'] == 'completed'
    with store.connect() as db:
        assert [row['status'] for row in db.execute('SELECT * FROM audit')] == ['started', 'completed']
