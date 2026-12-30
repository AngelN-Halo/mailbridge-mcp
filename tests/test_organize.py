import pytest
from mailbridge import mail, store


@pytest.fixture
def org(tmp_path, monkeypatch):
    from mailbridge import organize
    monkeypatch.setenv('AUDIT_DB', str(tmp_path / 'test.db'))
    monkeypatch.setenv('MAIL_ADDRESS', 'fake@example.invalid')
    monkeypatch.setattr(mail, 'open_imap', lambda: pytest.fail('unexpected IMAP'))
    return organize


def test_create(org, monkeypatch):
    monkeypatch.delenv('ALLOW_CREATE_FOLDER', raising=False)
    with pytest.raises(ValueError, match='ALLOW_CREATE_FOLDER'):
        org.create_folder('Work')
    monkeypatch.setenv('ALLOW_CREATE_FOLDER', 'true')
    with pytest.raises(ValueError):
        org.create_folder('Work\n')

    class Client:
        def create(self, name):
            assert name == '"My Work"'
            assert statuses() == ['started']
            return 'OK', []

        def select(self, name, readonly):
            assert readonly and name == '"My Work"'
            return 'OK', []

        def response(self, key):
            return key, [b'10']

        def logout(self):
            pass

    monkeypatch.setattr(mail, 'open_imap', Client)
    assert org.create_folder('My Work')['status'] == 'completed'
    assert statuses() == ['started', 'completed']


def statuses():
    with store.connect() as db:
        return [r[0] for r in db.execute('SELECT status FROM audit ORDER BY id')]


class Box:
    capabilities = ('MOVE', 'UIDPLUS')
    code = None
    broken = False

    def __init__(self):
        self.validity = {'INBOX': '9', 'Work': '10', 'Trash': '11', 'Archive': '12', 'Bin': '13'}
        self.items = {f: set() for f in self.validity}
        self.items['INBOX'].update(['1', '3', '5'])
        self.writes = []
        self.starred = set()

    def list(self):
        return 'OK', [b'(\\Trash) "/" "Bin"', b'() "/" Work', b'() "/" Archive',
                      b'() "/" INBOX', b'(\\Trash) "/" Trash']

    def select(self, name, readonly):
        self.name = name.strip('"')
        self.readonly = readonly
        return 'OK', []

    def response(self, key):
        if key == 'UIDVALIDITY':
            return key, [self.validity[self.name].encode()]
        assert key == 'COPYUID'
        value, self.code = self.code, None
        return key, [value]

    def uid(self, cmd, arg, *args):
        items = self.items[self.name]
        if cmd == 'SEARCH':
            assert args[0] == 'UID'
            found = items.intersection(args[1].split(','))
            if 'FLAGGED' in args:
                found &= self.starred
            if 'UNFLAGGED' in args:
                found -= self.starred
            return 'OK', [' '.join(sorted(found)).encode()]
        assert not self.readonly
        self.writes.append((cmd, arg, *args))
        if cmd == 'STORE':
            assert args[1] == '(\\Flagged)'
            if not self.broken:
                (self.starred.add if args[0] == '+FLAGS.SILENT' else self.starred.discard)(arg)
            return 'OK', []
        assert cmd in ('COPY', 'MOVE')
        target = args[0].strip('"')
        if cmd == 'MOVE':
            items.difference_update(arg.split(','))
        new = '7' if ',' not in arg else '7:8'
        self.items[target].update(new.split(':'))
        if not self.broken:
            self.code = f'{self.validity[target]} {arg} {new}'.encode()
        return 'OK', [None]

    def logout(self):
        pass


@pytest.fixture
def box(org, monkeypatch):
    client = Box()
    monkeypatch.setattr(mail, 'open_imap', lambda: client)
    for gate in ['MOVE', 'COPY', 'TRASH', 'ARCHIVE', 'STAR', 'BULK_MOVE', 'BULK_TRASH']:
        monkeypatch.setenv('ALLOW_' + gate, 'true')
    return client


IDS = [mail.encode_id('INBOX', '9', i) for i in (1, 3, 5)]


def test_star(org, box):
    assert org.set_message_starred(IDS[0])['starred'] is True
    assert box.starred == {'1'}
    box.broken = True
    with pytest.raises(RuntimeError, match='unknown'):
        org.set_message_starred(IDS[0], False)
    assert statuses() == ['started', 'completed', 'started', 'unknown']


@pytest.mark.parametrize('destination', ['Trash', 'TRASH', ' Trash ', 'Bin', 'INBOX', 'T&AHI-ash'])
def test_move_rejects_aliases(org, box, destination):
    with pytest.raises(ValueError):
        org.move_message(IDS[0], destination)
    assert not box.writes


def test_native_only(org, box):
    box.capabilities = ('UIDPLUS',)
    with pytest.raises(ValueError, match='MOVE'):
        org.move_message(IDS[0], 'Work')
    assert not box.writes


def test_move_and_copy(org, box):
    copied = org.copy_message(IDS[0], 'Work')
    assert copied['message_id'] == mail.encode_id('Work', '10', 7)
    assert '1' in box.items['INBOX']
    moved = org.move_message(IDS[0], 'Archive')
    assert moved['message_id'] == mail.encode_id('Archive', '12', 7)
    assert '1' not in box.items['INBOX']
    assert statuses() == ['started', 'completed'] * 2


def test_archive_permission_generic(org, box, monkeypatch):
    monkeypatch.delenv('ALLOW_ARCHIVE')
    with pytest.raises(ValueError, match='ALLOW_ARCHIVE'):
        org.move_message(IDS[0], 'Archive')
    assert '1' in box.items['INBOX']


def test_missing_copyuid(org, box):
    box.broken = True
    box.code = b'10 1 7'  # stale response cannot prove this move
    with pytest.raises(RuntimeError, match='unknown'):
        org.move_message(IDS[0], 'Work')
    assert statuses() == ['started', 'unknown']


def test_special_folders(org, box, monkeypatch):
    monkeypatch.delenv('ALLOW_TRASH')
    with pytest.raises(ValueError, match='ALLOW_TRASH'):
        org.trash_message(IDS[0])
    monkeypatch.setenv('ALLOW_TRASH', 'true')
    trashed = org.trash_message(IDS[0])
    assert org.restore_message(trashed['message_id'])['message_id'] == mail.encode_id('INBOX', '9', 7)
    with pytest.raises(ValueError):
        org.restore_message(IDS[1])
    assert org.archive_message(IDS[1])['message_id'] == mail.encode_id('Archive', '12', 7)


def test_bulk_exact_one_use(org, box, monkeypatch):
    ids = IDS[:2]
    preview = org.bulk_move_messages(ids, 'Work')
    assert preview['dry_run'] and not box.writes and box.readonly
    token = preview['preview_token']
    for other, target in [(IDS[1:], 'Work'), (ids, 'Archive')]:
        with pytest.raises(ValueError):
            org.bulk_move_messages(other, target, token)
    monkeypatch.setenv('MAIL_ADDRESS', 'other@example.invalid')
    with pytest.raises(ValueError):
        org.bulk_move_messages(ids, 'Work', token)
    monkeypatch.setenv('MAIL_ADDRESS', 'fake@example.invalid')
    box.validity['Work'] = '66'
    with pytest.raises(ValueError):
        org.bulk_move_messages(ids, 'Work', token)
    box.validity['Work'] = '10'
    assert not box.writes
    batch = org.bulk_move_messages(ids, 'Work', token)
    assert batch['changed'] == 2 and batch['batch_id']
    assert box.writes == [('MOVE', '1,3', '"Work"')]
    box.items['INBOX'].update(['1', '3'])
    with pytest.raises(ValueError):
        org.bulk_move_messages(ids, 'Work', token)


def test_bulk_invalid(org, box):
    for ids in [[], IDS * 40, IDS[:1] * 2, IDS + [mail.encode_id('Work', '10', 3)],
                [mail.encode_id('INBOX', '9', 4)]]:
        with pytest.raises(ValueError):
            org.bulk_move_messages(ids, 'Work')
    with pytest.raises(ValueError):
        org.bulk_move_messages(IDS, 'Trash')
    assert not box.writes


def test_undo(org, box):
    ids = IDS[:2]
    token = org.bulk_move_messages(ids, 'Work')['preview_token']
    batch = org.bulk_move_messages(ids, 'Work', token)['batch_id']
    box.validity['INBOX'] = '30'
    with pytest.raises(ValueError):
        org.undo_bulk_move(batch)
    box.validity['INBOX'] = '9'
    box.items['Work'].add('99')
    assert org.undo_bulk_move(batch)['restored'] == 2
    assert box.writes[-1] == ('MOVE', '7,8', '"INBOX"')
    assert box.items['Work'] == {'99'}
    with pytest.raises(ValueError):
        org.undo_bulk_move(batch)


def test_bulk_trash(org, box, monkeypatch):
    monkeypatch.delenv('ALLOW_BULK_TRASH')
    with pytest.raises(ValueError, match='ALLOW_BULK_TRASH'):
        org.bulk_trash_messages(IDS[:1])
    monkeypatch.setenv('ALLOW_BULK_TRASH', 'true')
    token = org.bulk_trash_messages(IDS[:1])['preview_token']
    batch = org.bulk_trash_messages(IDS[:1], token)['batch_id']
    assert box.items['Trash'] == {'7'}
    assert org.undo_bulk_move(batch)['restored'] == 1


def test_bulk_unknown(org, box):
    token = org.bulk_move_messages(IDS[:2], 'Work')['preview_token']
    box.broken = True
    with pytest.raises(RuntimeError, match='unknown'):
        org.bulk_move_messages(IDS[:2], 'Work', token)
    with store.connect() as db:
        key, state = db.execute('SELECT id, state FROM organize_batches').fetchone()
    assert state == 'unknown'
    with pytest.raises(ValueError):
        org.undo_bulk_move(key)
    assert len(box.writes) == 1


def test_register(org):
    from mcp.server.fastmcp import FastMCP
    import asyncio
    mcp = FastMCP('test')
    org.register(mcp)
    tools = asyncio.run(mcp.list_tools())
    assert {tool.name for tool in tools} == {
        'create_folder', 'move_message', 'copy_message', 'archive_message', 'trash_message',
        'restore_message', 'set_message_starred', 'bulk_move_messages', 'bulk_trash_messages', 'undo_bulk_move'}
    assert all(tool.annotations.readOnlyHint is False for tool in tools)


def test_archive_gate(org, box, monkeypatch):
    monkeypatch.delenv('ALLOW_ARCHIVE')
    with pytest.raises(ValueError, match='ALLOW_ARCHIVE'):
        org.archive_message(IDS[0])
    assert not box.writes


def test_expiration(org, box, monkeypatch):
    token = org.bulk_move_messages(IDS[:1], 'Work')['preview_token']
    monkeypatch.setattr(org.time, 'time', lambda: 9999999999)
    with pytest.raises(ValueError, match='Expired'):
        org.bulk_move_messages(IDS[:1], 'Work', token)
    assert not box.writes


@pytest.mark.parametrize('code', [b'99 1,3 7:8', b'10 1,5 7:8', b'10 1,3 7,7',
                                  b'10 1,3 7:4294967295', b'10 1,3 8:9'])
def test_invalid_mapping(org, box, code):
    ids = IDS[:2]
    token = org.bulk_move_messages(ids, 'Work')['preview_token']
    original = box.uid

    def wrong(cmd, *args):
        result = original(cmd, *args)
        if cmd == 'MOVE':
            box.code = code
        return result

    box.uid = wrong
    with pytest.raises(RuntimeError, match='unknown'):
        org.bulk_move_messages(ids, 'Work', token)
    assert statuses()[-1] == 'unknown'
    assert len(box.writes) == 1


def test_nonpersistent_uids(org, box):
    box.untagged_responses = {'UIDNOTSTICKY': [b'']}
    with pytest.raises(ValueError, match='UIDNOTSTICKY'):
        org.move_message(IDS[0], 'Work')
    assert not box.writes


def test_icloud_moves_without_announcing_it(org, box, monkeypatch):
    """iCloud accepts MOVE unannounced and omits the SEARCH line when nothing matches."""
    monkeypatch.setenv('MAIL_PROVIDER', 'icloud')
    box.capabilities = ('UIDPLUS',)
    real = box.uid

    def uid(command, *args):
        status, data = real(command, *args)
        return status, [None] if command == 'SEARCH' and data == [b''] else data

    box.uid = uid
    moved = org.move_message(IDS[0], 'Work')
    assert moved['message_id'] == mail.encode_id('Work', '10', 7)
    assert statuses() == ['started', 'completed']
    with pytest.raises(ValueError, match='refresh'):
        org.move_message(IDS[0], 'Work')
    box.capabilities = ()
    with pytest.raises(ValueError, match='UIDPLUS'):
        org.move_message(IDS[1], 'Work')


def test_empty_search_without_reply():
    class Client:
        def uid(self, *args):
            return 'OK', [None]

    assert mail.search_uids(Client(), ['ALL']) == []


ALL = '[Gmail]/All Mail'


class GmailBox(Box):
    """Every message stays in All Mail unless it goes to Trash."""

    def __init__(self):
        super().__init__()
        self.validity[ALL] = '20'
        self.items[ALL] = {'50', '51'}

    def list(self):
        return 'OK', [*super().list()[1], b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"']

    def uid(self, cmd, arg, *args):
        source = self.name
        result = super().uid(cmd, arg, *args)
        if cmd == 'MOVE' and source == ALL and args[0].strip('"') != 'Trash':
            self.items[ALL].update(arg.split(','))
        return result


@pytest.fixture
def gmail(box, monkeypatch):
    client = GmailBox()
    monkeypatch.setattr(mail, 'open_imap', lambda: client)
    monkeypatch.setenv('MAIL_PROVIDER', 'gmail')
    folders = {'Archive': ALL, 'Trash': 'Trash'}
    from mailbridge import providers
    monkeypatch.setattr(providers, 'special', folders.__getitem__)
    return client


def test_gmail_archive_and_back(org, gmail):
    archived = org.archive_message(IDS[0])
    assert mail.decode_id(archived['message_id'])[0] == ALL
    assert '1' not in gmail.items['INBOX']
    back = org.move_message(mail.encode_id(ALL, '20', 50), 'INBOX')
    assert mail.decode_id(back['message_id'])[0] == 'INBOX'
    assert '50' in gmail.items[ALL]
    assert statuses() == ['started', 'completed'] * 2


def test_gmail_all_mail_needs_archive_permission(org, gmail, monkeypatch):
    monkeypatch.setenv('ALLOW_ARCHIVE', 'false')
    with pytest.raises(ValueError, match='ALLOW_ARCHIVE'):
        org.move_message(IDS[0], ALL)
    assert not gmail.writes


def test_gmail_trash_must_leave_all_mail(org, gmail):
    org.trash_message(mail.encode_id(ALL, '20', 50))
    assert '50' not in gmail.items[ALL]


def test_only_gmail_may_keep_the_original(org, gmail, monkeypatch):
    monkeypatch.setenv('MAIL_PROVIDER', 'imap')
    with pytest.raises(RuntimeError, match='unknown'):
        org.move_message(mail.encode_id(ALL, '20', 50), 'INBOX')
