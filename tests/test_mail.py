"""Offline IMAP/SMTP and message parsing tests. Never contacts a real mailbox."""
import base64
import json
import os
import unittest
from email.message import EmailMessage
from unittest.mock import MagicMock, patch

from mailbridge import mail, providers


class FakeIMAP:
    def __init__(self, validity=b'123', search=b'1 2 3', message=b'From: Alice <alice@example.com>\r\nSubject: Hello\r\n\r\nBody', size=None):
        self.validity, self.search, self.message = validity, search, message
        self.size = len(message) if size is None else size
        self.calls = []
        self.closed = False
    def select(self, folder, readonly=False):
        self.calls.append(('select', folder, readonly))
        return 'OK', [b'3']
    def response(self, name):
        return name, [self.validity]
    def uid(self, *args):
        self.calls.append(args)
        if args[0] == 'SEARCH': return 'OK', [self.search]
        if args[2] == '(RFC822.SIZE)': return 'OK', [b'1 (RFC822.SIZE %d)' % self.size]
        return 'OK', [(b'1 (BODY[]', self.message), b')']
    def logout(self): self.closed = True


class MailTests(unittest.TestCase):
    def test_message_id_roundtrip_and_malformed(self):
        ident = mail.encode_id('Inbox', '123', 42)
        self.assertEqual(mail.decode_id(ident), ('Inbox', '123', '42'))
        for value in ['', '!!!', 'a' * 1025, base64.urlsafe_b64encode(json.dumps(['INBOX', '1', '0']).encode()).decode()]:
            with self.subTest(value=value[:15]), self.assertRaises(ValueError): mail.decode_id(value)

    def test_folder_escapes_and_rejects_controls(self):
        self.assertEqual(mail.folder_name('My "folder"\\test'), '"My \\"folder\\"\\\\test"')
        for folder in ['', 'A\r\nB', 'é', 'x' * 256]:
            with self.subTest(folder=folder[:10]), self.assertRaises(ValueError): mail.folder_name(folder)

    def test_list_uses_readonly_and_peek_sorted_newest_first(self):
        fake = FakeIMAP()
        with patch.object(mail, 'open_imap', return_value=fake):
            result = mail.find_messages('INBOX', 2)
        self.assertEqual(result['total_matches'], 3)
        self.assertTrue(result['truncated'])
        self.assertEqual([mail.decode_id(m['message_id'])[2] for m in result['messages']], ['3', '2'])
        self.assertIn(('select', '"INBOX"', True), fake.calls)
        self.assertTrue(all('BODY.PEEK' in call[2] for call in fake.calls if call[0] == 'FETCH'))
        self.assertTrue(fake.closed)

    def test_list_reports_seen_flag_wherever_server_puts_it(self):
        self.assertIs(mail.parse_seen([(b'1 (UID 1 FLAGS (\\Seen \\Answered) BODY[HEADER] {5}', b'x'), b')']), True)
        self.assertIs(mail.parse_seen([(b'1 (UID 1 BODY[HEADER] {5}', b'x'), b' FLAGS (\\Flagged))']), False)
        self.assertIs(mail.parse_seen([(b'1 (UID 1 FLAGS () BODY[HEADER] {5}', b'x'), b')']), False)
        self.assertIsNone(mail.parse_seen([(b'1 (BODY[] {5}', b'x'), b')']))
        # A "FLAGS (\\Seen)" string inside the header literal must not count.
        self.assertIsNone(mail.parse_seen([(b'1 (BODY[] {5}', b'Subject: FLAGS (\\Seen)'), b')']))
        fake = FakeIMAP()
        with patch.object(mail, 'open_imap', return_value=fake):
            result = mail.find_messages('INBOX', 1)
        self.assertIn('seen', result['messages'][0])
        self.assertTrue(all(call[2].startswith('(FLAGS BODY.PEEK') for call in fake.calls if call[0] == 'FETCH'))

    def test_unread_only_uses_unseen_search(self):
        fake = FakeIMAP()
        with patch.object(mail, 'open_imap', return_value=fake):
            mail.find_messages('INBOX', 5, unread_only=True)
            mail.find_messages('INBOX', 5, 'invoice', unread_only=True)
            mail.find_messages('INBOX', 5)
        searches = [c for c in fake.calls if c[0] == 'SEARCH']
        self.assertEqual(searches, [('SEARCH', None, 'UNSEEN'), ('SEARCH', None, 'UNSEEN', 'TEXT', '"invoice"'), ('SEARCH', None, 'ALL')])

    def test_search_quotes_input_and_rejects_injection(self):
        fake = FakeIMAP()
        with patch.object(mail, 'open_imap', return_value=fake):
            mail.find_messages('INBOX', 10, 'a"b\\c')
        self.assertIn(('SEARCH', None, 'TEXT', '"a\\"b\\\\c"'), fake.calls)
        for query in ['', 'x\r\nALL', 'é', 'x' * 201]:
            fake = FakeIMAP()
            with self.subTest(query=query[:10]), patch.object(mail, 'open_imap', return_value=fake), self.assertRaises(ValueError):
                mail.find_messages('INBOX', 5, query)
            self.assertTrue(fake.closed)

    def test_uidvalidity_change_prevents_fetch(self):
        fake = FakeIMAP(validity=b'124')
        with patch.object(mail, 'open_imap', return_value=fake), self.assertRaisesRegex(ValueError, 'UIDVALIDITY'):
            mail.fetch_message(mail.encode_id('INBOX', '123', 1))
        self.assertFalse(any(c[0] == 'FETCH' for c in fake.calls))
        self.assertTrue(fake.closed)

    def test_fetch_enforces_size_before_and_after_peek(self):
        for size, raw in [(mail.MAX_BYTES + 1, b'x'), (1, b'x' * (mail.MAX_BYTES + 1))]:
            fake = FakeIMAP(size=size, message=raw)
            with self.subTest(size=size), patch.object(mail, 'open_imap', return_value=fake), self.assertRaisesRegex(ValueError, '2 MB'):
                mail.fetch_message(mail.encode_id('INBOX', '123', 1))
            if size > mail.MAX_BYTES:
                self.assertFalse(any(c[0] == 'FETCH' and c[2] == '(BODY.PEEK[])' for c in fake.calls))
            self.assertTrue(fake.closed)

    def test_fetch_uses_peek_and_details_flag_untrusted(self):
        fake = FakeIMAP()
        with patch.object(mail, 'open_imap', return_value=fake):
            msg = mail.fetch_message(mail.encode_id('INBOX', '123', 1))
        self.assertIn(('FETCH', '1', '(BODY.PEEK[])'), fake.calls)
        details = mail.message_details(msg)
        self.assertEqual(details['body_text'], 'Body')
        self.assertIn('untrusted', details['notice'])

    def test_multipart_prefers_plain_and_lists_attachments(self):
        msg = EmailMessage()
        msg.set_content('Plain content')
        msg.add_alternative('<p>HTML</p>', subtype='html')
        msg.add_attachment(b'data', maintype='application', subtype='octet-stream', filename='data.bin')
        result = mail.message_details(msg)
        self.assertIn('Plain content', result['body_text'])
        self.assertEqual(result['attachments'], ['data.bin'])

    def test_reply_fields_target_reply_to_and_safe_threading(self):
        msg = EmailMessage()
        msg['From'] = 'Alice <alice@example.com>'
        msg['Reply-To'] = 'Bob <bob@example.com>'
        msg['Subject'] = 'Hello'
        msg['Message-ID'] = '<current@example.com>'
        msg['References'] = '<previous@example.com>'
        self.assertEqual(mail.reply_fields(msg), ('bob@example.com', 'Re: Hello', '<current@example.com>', '<previous@example.com> <current@example.com>'))
        msg.replace_header('Reply-To', 'a@example.com, b@example.com')
        with self.assertRaises(ValueError): mail.reply_fields(msg)

    def test_smtp_builds_threaded_message_and_surfaces_refusal(self):
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        smtp.send_message.return_value = {}
        row = {'id': 'draft1', 'recipient': 'bob@example.com', 'subject': 'Re: Hello', 'body': 'Hello', 'in_reply_to': '<a@example.com>', 'references_header': '<a@example.com>'}
        with patch.dict(os.environ, {'MAIL_ADDRESS': 'me@example.com', 'MAIL_PASSWORD': 'fake'}), patch.object(providers.smtplib, 'SMTP_SSL', return_value=smtp) as factory:
            mail.smtp_send(row)
            sent = smtp.send_message.call_args.args[0]
            self.assertEqual(sent['To'], 'bob@example.com')
            self.assertEqual(sent['In-Reply-To'], '<a@example.com>')
            self.assertIn('Hello', sent.get_content())
            self.assertIn('context', factory.call_args.kwargs)
            smtp.send_message.return_value = {'bob@example.com': (550, b'no')}
            with self.assertRaises(RuntimeError): mail.smtp_send(row)


if __name__ == '__main__':
    unittest.main()
