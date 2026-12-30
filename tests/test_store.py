"""Approval state-machine tests; all storage is isolated in a temporary directory."""
import os
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from mailbridge import store


class ApprovalStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = os.path.join(self.tmp.name, 'state.sqlite')
        env = patch.dict(os.environ, {'AUDIT_DB': self.db_path})
        env.start()
        self.addCleanup(env.stop)
        self.draft = store.create_draft('alice@example.com', 'Re: Hi', 'Private body', '<a@example.com>', '<a@example.com>')

    def statuses(self):
        with sqlite3.connect(self.db_path) as db:
            return db.execute('SELECT action, actor, status FROM audit ORDER BY id').fetchall()

    def test_pending_and_rejected_cannot_send(self):
        with self.assertRaises(ValueError):
            store.begin_send(self.draft)
        store.decide(self.draft, 'rejected', 'human')
        with self.assertRaises(ValueError):
            store.begin_send(self.draft)
        with self.assertRaises(ValueError):
            store.decide(self.draft, 'approved', 'human')
        self.assertEqual(store.get_draft(self.draft)['state'], 'rejected')

    def test_decisions_require_valid_human_identity_and_pending_draft(self):
        for decision, actor in [('approved', ''), ('approved', '  '), ('approved', 'x' * 201), ('yes', 'human')]:
            with self.subTest(decision=decision, actor=actor), self.assertRaises(ValueError):
                store.decide(self.draft, decision, actor)
        with self.assertRaises(ValueError):
            store.decide('not-a-draft', 'approved', 'human')
        self.assertEqual(store.get_draft(self.draft)['state'], 'pending')

    def test_approved_send_is_one_shot_and_audited(self):
        store.decide(self.draft, 'approved', 'operator')
        row = store.begin_send(self.draft)
        self.assertEqual(row['body'], 'Private body')
        with self.assertRaises(ValueError):
            store.begin_send(self.draft)
        store.finish_send(self.draft, 'sent')
        with self.assertRaises(ValueError):
            store.begin_send(self.draft)
        self.assertEqual(self.statuses(), [('draft_reply', 'mcp', 'pending'), ('approval', 'operator', 'approved'), ('send_reply', 'mcp', 'sending'), ('send_reply', 'mcp', 'sent')])
        self.assertEqual(os.stat(self.db_path).st_mode & 0o777, 0o600)
        self.assertNotIn('body', store.list_drafts()[0])

    def test_unknown_outcome_never_retries_automatically(self):
        store.decide(self.draft, 'approved', 'operator')
        store.begin_send(self.draft)
        store.finish_send(self.draft, 'unknown', 'connection lost')
        self.assertEqual(store.get_draft(self.draft)['state'], 'unknown')
        with self.assertRaises(ValueError):
            store.begin_send(self.draft)
        with self.assertRaises(ValueError):
            store.decide(self.draft, 'approved', 'operator')

    def test_finish_requires_sending_and_safe_terminal_state(self):
        with self.assertRaises(ValueError):
            store.finish_send(self.draft, 'sent')
        with self.assertRaises(ValueError):
            store.finish_send(self.draft, 'approved')

    def test_simultaneous_send_claims_have_exactly_one_winner(self):
        store.decide(self.draft, 'approved', 'operator')
        barrier = threading.Barrier(8)
        outcomes = []
        lock = threading.Lock()
        def claim():
            barrier.wait()
            try:
                store.begin_send(self.draft)
                result = 'won'
            except ValueError:
                result = 'denied'
            except Exception as exc:
                result = repr(exc)
            with lock:
                outcomes.append(result)
        threads = [threading.Thread(target=claim) for _ in range(8)]
        for t in threads: t.start()
        for t in threads: t.join(20)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(outcomes.count('won'), 1, outcomes)
        self.assertEqual(outcomes.count('denied'), 7, outcomes)
        self.assertEqual(store.get_draft(self.draft)['state'], 'sending')


if __name__ == '__main__':
    unittest.main()
