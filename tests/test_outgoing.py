import sys
from email.message import EmailMessage
from unittest.mock import MagicMock

import pytest

from mailbridge import approval, mail, providers, store


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setenv('AUDIT_DB', str(tmp_path / 'drafts.db'))
    monkeypatch.setenv('MAIL_ADDRESS', 'me@example.org')
    monkeypatch.setenv('MAIL_PASSWORD', 'synthetic')
    monkeypatch.setenv('ALLOW_DIRECT_SEND','true')
    for key in ('ALLOW_COMPOSE', 'ALLOW_SEND_ATTACHMENTS', 'ALLOW_FORWARD', 'ALLOW_REPLY'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(mail, 'open_imap', lambda: pytest.fail('unexpected IMAP'))
    monkeypatch.setattr(providers.smtplib, 'SMTP_SSL', MagicMock())
    from mailbridge import outgoing
    return outgoing


def test_compose_review(out, monkeypatch):
    with pytest.raises(ValueError, match='ALLOW_COMPOSE'):
        out.draft_message(['a@example.org'], 'Topic', 'Hello')
    monkeypatch.setenv('ALLOW_COMPOSE', 'true')
    draft = out.draft_message(['a@example.org'], 'Topic', 'Hello')
    assert out.list_drafts()['drafts'][0]['draft_id'] == draft['draft_id']
    assert out.get_draft(draft['draft_id'])['body'] == 'Hello'
    assert draft['state'] == 'pending'


def test_approved_envelope(out, monkeypatch, capsys):
    monkeypatch.setenv('ALLOW_COMPOSE', 'true')
    draft = out.draft_message(['a@example.org'], 'Topic', 'Hi', cc=['c@example.org'],
                              bcc=['b@example.org'], html='<b>Hi</b><script>bad()</script>')
    key = draft['draft_id']
    with pytest.raises(ValueError):
        out.send_draft(key)
    monkeypatch.setattr(sys, 'argv', ['approval', 'approve', key, '--actor', 'op'])
    monkeypatch.setattr('builtins.input', lambda _: 'APPROVE')
    assert approval.main() == 0
    review = capsys.readouterr().out
    assert 'b@example.org' in review and '<b>Hi</b>' in review and 'bad()' not in review
    monkeypatch.setenv('ALLOW_COMPOSE', 'false')
    with pytest.raises(ValueError, match='ALLOW_COMPOSE'):
        out.send_draft(key)
    monkeypatch.setenv('ALLOW_COMPOSE', 'true')
    send = providers.smtplib.SMTP_SSL.return_value.__enter__.return_value.send_message
    send.return_value = {}
    assert out.send_draft(key)['state'] == 'sent'
    msg = send.call_args.args[0]
    assert msg['Cc'] == 'c@example.org' and not msg['Bcc']
    assert send.call_args.kwargs['to_addrs'] == ['a@example.org', 'c@example.org', 'b@example.org']
    assert msg.get_body(('html',)).get_content().strip() == '<b>Hi</b>'
    with pytest.raises(ValueError):
        out.send_draft(key)
    send.assert_called_once()


def test_review_race_and_revocation(out, monkeypatch):
    monkeypatch.setenv('ALLOW_COMPOSE', 'true')
    key = out.draft_message(['a@example.org'], 'Topic', 'Hi')['draft_id']
    monkeypatch.setattr(sys, 'argv', ['approval', 'approve', key, '--actor', 'op'])

    def change(prompt):
        out.update_draft(key, bcc=['other@example.org'])
        return 'APPROVE'

    monkeypatch.setattr('builtins.input', change)
    assert approval.main() == 1
    store.decide(key, 'approved', 'op')
    revised = out.update_draft(key, body='Changed')
    assert revised['state'] == 'pending' and revised['approved_by'] is None
    assert revised['bcc'] == ['other@example.org']
    with pytest.raises(ValueError):
        out.send_draft(key)
    store.decide(key, 'approved', 'op')
    assert out.discard_draft(key)['state'] == 'discarded'
    with pytest.raises(ValueError):
        out.send_draft(key)
    with pytest.raises(ValueError):
        out.update_draft(key, body='new')


@pytest.mark.parametrize('changes', [dict(to=[]), dict(to=['one@example.org, two@example.org']),
    dict(cc=['a@example.org']), dict(bcc=['bad\r\nBcc: x@example.org']), dict(body='   '),
    dict(subject='X\nBcc: x@example.org'), dict(html='x' * 100001)])
def test_validate_creation_and_edits(out, monkeypatch, changes):
    monkeypatch.setenv('ALLOW_COMPOSE', 'true')
    args = dict(to=['a@example.org'], subject='Hi', body='Body')
    key = out.draft_message(**args)['draft_id']
    with pytest.raises(ValueError):
        out.draft_message(**(args | changes))
    with pytest.raises(ValueError):
        out.update_draft(key, **changes)


def test_legacy_reply_cannot_be_retargeted(out, monkeypatch):
    key = store.create_draft('a@example.org', 'Re: hi', 'ok', '', '')
    with pytest.raises(ValueError):
        out.update_draft(key, to=['new@example.org'])
    with pytest.raises(ValueError):
        out.update_draft(key, bcc=['new@example.org'])
    store.decide(key, 'approved', 'op')
    monkeypatch.setenv('ALLOW_REPLY', 'false')
    with pytest.raises(ValueError, match='ALLOW_REPLY'):
        out.send_draft(key)


def test_reply_all(out, monkeypatch):
    msg = EmailMessage()
    msg['From'] = 'Alice <alice@example.org>'
    msg['Reply-To'] = 'reply@example.org'
    msg['To'] = 'ME@example.org, b@example.org'
    msg['Cc'] = 'B@example.org, c@example.org'
    msg['Bcc'] = 'secret@example.org'
    msg['Message-ID'] = '<a@example.org>'
    monkeypatch.setattr(mail, 'fetch_message', lambda _: msg)
    d = out.draft_reply_all('opaque', 'Thanks')
    assert d['to'] == ['reply@example.org', 'b@example.org']
    assert d['cc'] == ['c@example.org'] and not d['bcc']
    store.decide(d['draft_id'], 'approved', 'op')
    send = providers.smtplib.SMTP_SSL.return_value.__enter__.return_value.send_message
    send.return_value = {}
    out.send_draft(d['draft_id'])
    assert send.call_args.args[0]['In-Reply-To'] == '<a@example.org>'


def test_forward_snapshots(out, monkeypatch, capsys):
    from mailbridge import reading
    msg = EmailMessage()
    msg['Subject'] = 'Report'
    msg['From'] = 'Alice <alice@example.org>'
    msg.set_content('Original')
    with pytest.raises(ValueError, match='ALLOW_FORWARD'):
        out.draft_forward('source', ['to@example.org'])
    monkeypatch.setenv('ALLOW_FORWARD', 'true')
    monkeypatch.setenv('ALLOW_SEND_ATTACHMENTS', 'true')
    monkeypatch.setattr(mail, 'fetch_message', lambda _: msg)
    monkeypatch.setattr(reading, 'list_attachments', lambda _: {'attachments': [{'attachment_id': 'a'}]}, raising=False)
    monkeypatch.setattr(reading, 'attachment', lambda m, a: ('memo.txt', 'text/plain', b'original'), raising=False)
    draft = out.draft_forward('source', ['to@example.org'], include_attachments=True)
    assert 'Original' in draft['body'] and draft['subject'] == 'Fwd: Report'
    assert draft['attachments'][0]['size'] == 8 and 'data_base64' not in str(draft)
    key = draft['draft_id']
    monkeypatch.setattr(reading, 'attachment', lambda *_: pytest.fail('refetched'))
    monkeypatch.setattr(sys, 'argv', ['approval', 'approve', key, '--actor', 'op'])
    monkeypatch.setattr('builtins.input', lambda _: 'APPROVE')
    assert approval.main() == 0
    review = capsys.readouterr().out
    assert 'memo.txt' in review and 'sha256' in review and 'data_base64' not in review
    monkeypatch.setenv('ALLOW_SEND_ATTACHMENTS', 'false')
    with pytest.raises(ValueError, match='ALLOW_SEND_ATTACHMENTS'):
        out.send_draft(key)
    monkeypatch.setenv('ALLOW_SEND_ATTACHMENTS', 'true')
    send = providers.smtplib.SMTP_SSL.return_value.__enter__.return_value.send_message
    send.return_value = {}
    out.send_draft(key)
    assert next(send.call_args.args[0].iter_attachments()).get_payload(decode=True) == b'original'


def test_inline_limits_and_attachment_edit(out, monkeypatch):
    monkeypatch.setenv('ALLOW_COMPOSE', 'true')
    item = dict(filename='memo.txt', mime='text/plain', data_base64='YWJj')
    args = dict(to=['a@example.org'], subject='Hi', body='ok')
    with pytest.raises(ValueError, match='ALLOW_SEND_ATTACHMENTS'):
        out.draft_message(**args, attachments=[item])
    monkeypatch.setenv('ALLOW_SEND_ATTACHMENTS', 'true')
    monkeypatch.setattr(out, 'MAX_TOTAL_BYTES', 4)
    for invalid in [[item, item], [dict(item, data_base64='!!!')], [dict(item, filename='../x')],
                    [dict(item, mime='text/plain\nBcc:x')], [item] * 11, [{}]]:
        with pytest.raises(ValueError):
            out.draft_message(**args, attachments=invalid)
    d = out.draft_message(**args, attachments=[item])
    assert d['attachments'][0]['size'] == 3
    key = d['draft_id']
    store.decide(key, 'approved', 'op')
    with pytest.raises(ValueError):
        store.begin_send(key)
    assert out.update_draft(key, attachments=[])['attachments'] == []
    assert out.get_draft(key)['state'] == 'pending'


def test_register_only_safe_tools(out):
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP('test')
    out.register(mcp)
    tools = {tool.name: tool for tool in mcp._tool_manager.list_tools()}
    assert set(tools) == {'draft_message', 'draft_reply_all', 'draft_forward', 'update_draft',
                          'get_draft', 'list_drafts', 'discard_draft', 'send_draft'}
    assert set(tools['send_draft'].parameters['properties']) == {'draft_id'}


def test_snapshot_tampering_and_send_audit(out, monkeypatch):
    monkeypatch.setenv('ALLOW_COMPOSE', 'true')
    key = out.draft_message(['a@example.org'], 'Topic', 'Hi')['draft_id']
    store.decide(key, 'approved', 'op')
    with store.connect() as db:
        db.execute("UPDATE drafts SET body='other' WHERE id=?", (key,))
    with pytest.raises(ValueError, match='changed'):
        out.send_draft(key)
    providers.smtplib.SMTP_SSL.assert_not_called()
    key = out.draft_message(['a@example.org'], 'Topic', 'Hi')['draft_id']
    store.decide(key, 'approved', 'op')
    send = providers.smtplib.SMTP_SSL.return_value.__enter__.return_value.send_message
    send.return_value = {'a@example.org': (550, 'secret')}
    with pytest.raises(RuntimeError, match='unknown'):
        out.send_draft(key)
    with pytest.raises(ValueError):
        out.send_draft(key)
    with store.connect() as db:
        rows = db.execute("SELECT status FROM audit WHERE draft_id=? AND action='send_draft' ORDER BY id", (key,))
        assert [r[0] for r in rows] == ['sending', 'unknown']


def test_forward_edits_preserve_original(out, monkeypatch):
    monkeypatch.setenv('ALLOW_FORWARD', 'true')
    msg = EmailMessage()
    msg.set_content('original')
    monkeypatch.setattr(mail, 'fetch_message', lambda _: msg)
    key = out.draft_forward('opaque', ['a@example.org'], body='intro')['draft_id']
    edited = out.update_draft(key, body='new intro')
    assert edited['body'].startswith('new intro') and 'original' in edited['body']
    edited = out.update_draft(key, html='<b>updated introduction</b>')
    assert 'original' in edited['html'] and 'original' in edited['body']
