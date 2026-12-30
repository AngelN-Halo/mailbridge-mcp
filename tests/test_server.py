"""Offline integration of MCP reply controls and independent operator CLI."""
import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from email.message import EmailMessage
from unittest.mock import patch

from mailbridge import approval, mail, server, store


class ServerSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, 'state.db')
        env = patch.dict(os.environ, {'AUDIT_DB': self.db, 'ALLOW_MARK_READ': 'false', 'ALLOW_DIRECT_SEND':'true'})
        env.start()
        self.addCleanup(env.stop)
        self.msg = EmailMessage()
        self.msg['From'] = 'alice@example.com'
        self.msg['Subject'] = 'Hello'
        self.msg['Message-ID'] = '<a@example.com>'
        self.msg.set_content('Original')

    def draft(self):
        with patch.object(mail, 'fetch_message', return_value=self.msg):
            return server.draft_reply('opaque-id', 'Reply body')['draft_id']

    def cli(self, *args, answer=''):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', ['approval', *args]), patch('builtins.input', return_value=answer), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = approval.main()
        return result, stdout.getvalue(), stderr.getvalue()

    def test_mcp_exposes_no_approval_delete_or_direct_send(self):
        names = {t.name for t in server.mcp._tool_manager.list_tools()}
        self.assertTrue({'list_messages', 'search_messages', 'get_message', 'draft_reply', 'send_reply'} <= names)
        self.assertFalse(names & {'approve', 'approve_reply', 'approve_draft', 'reject', 'reject_reply', 'reject_draft', 'delete_message', 'send_message'})

    def test_cli_requires_explicit_confirmation_and_displays_full_draft(self):
        draft = self.draft()
        status, out, err = self.cli('approve', draft, '--actor', 'operator', answer='no')
        self.assertEqual(status, 1)
        self.assertIn('Reply body', out)
        self.assertIn('alice@example.com', out)
        self.assertEqual(store.get_draft(draft)['state'], 'pending')
        status, _, _ = self.cli('approve', draft, '--actor', 'operator', answer='APPROVE')
        self.assertEqual(status, 0)
        self.assertEqual(store.get_draft(draft)['state'], 'approved')

    def test_send_requires_approval_and_only_sends_approved_content_once(self):
        draft = self.draft()
        with patch.object(mail, 'smtp_send') as send:
            with self.assertRaises(ValueError): server.send_reply(draft)
            send.assert_not_called()
            self.cli('approve', draft, '--actor', 'operator', answer='APPROVE')
            self.assertEqual(server.send_reply(draft)['state'], 'sent')
            self.assertEqual(send.call_args.args[0]['body'], 'Reply body')
            self.assertEqual(send.call_args.args[0]['recipient'], 'alice@example.com')
            with self.assertRaises(ValueError): server.send_reply(draft)
            self.assertEqual(send.call_count, 1)

    def test_failed_send_is_unknown_redacted_and_non_retriable(self):
        draft = self.draft()
        self.cli('approve', draft, '--actor', 'operator', answer='APPROVE')
        with patch.object(mail, 'smtp_send', side_effect=RuntimeError('secret password and body')) as send:
            with self.assertRaises(RuntimeError) as error: server.send_reply(draft)
            self.assertNotIn('secret', str(error.exception))
            with self.assertRaises(ValueError): server.send_reply(draft)
            self.assertEqual(send.call_count, 1)
        self.assertEqual(store.get_draft(draft)['state'], 'unknown')
        with sqlite3.connect(self.db) as db:
            detail = db.execute("SELECT detail FROM audit WHERE status='unknown'").fetchone()[0]
        self.assertEqual(detail, 'RuntimeError')

    def test_invalid_body_does_not_fetch_or_create(self):
        with patch.object(mail, 'fetch_message') as fetch:
            for body in ('', '  ', 'x' * 100001):
                with self.subTest(body=body[:5]), self.assertRaises(ValueError): server.draft_reply('id', body)
            fetch.assert_not_called()
        self.assertEqual(store.list_drafts(), [])

    def test_flag_update_audited_when_enabled_and_failure_is_redacted(self):
        message_id = mail.encode_id('INBOX', '1', 1)
        with patch.dict(os.environ, {'ALLOW_MARK_READ': 'true'}), patch.object(mail, 'set_seen') as update:
            self.assertEqual(server.set_message_read(message_id, False)['status'], 'completed')
            update.assert_called_once_with(message_id, False)
            update.side_effect = RuntimeError('secret error detail')
            with self.assertRaises(RuntimeError) as error:
                server.set_message_read(message_id, True)
            self.assertNotIn('secret', str(error.exception))
        with sqlite3.connect(self.db) as db:
            rows = db.execute("SELECT status, detail FROM audit WHERE action='set_message_read' ORDER BY id").fetchall()
        self.assertEqual(rows, [('started', 'unread'), ('completed', 'unread'), ('started', 'read'), ('unknown', 'RuntimeError')])

    def test_flag_update_disabled_by_default_without_network(self):
        with patch.object(mail, 'set_seen') as update, self.assertRaises(ValueError):
            server.set_message_read(mail.encode_id('INBOX', '1', 1))
        update.assert_not_called()


if __name__ == '__main__':
    unittest.main()


def test_unknown_inputs_are_named_not_ignored():
    import asyncio

    import pytest
    from mcp.server.fastmcp.exceptions import ToolError

    call = server.mcp.call_tool(
        'draft_message', {'to': ['a@example.org'], 'subject': 'x', 'body_html': '<b>x</b>'}
    )
    with pytest.raises(ToolError) as caught:
        asyncio.run(call)
    assert 'body_html' in str(caught.value) and 'stage_only' in str(caught.value)
