import tempfile
import unittest
from pathlib import Path

from harness.feedback import Inbox


class FeedbackInboxTests(unittest.TestCase):
    def test_repeated_request_is_deduplicated_and_promoted(self):
        with tempfile.TemporaryDirectory() as directory:
            inbox = Inbox(Path(directory) / 'feedback.jsonl')
            first = inbox.submit('need a DOM probe', source_attempt=4, book=5,
                                 model='small', role='coder')
            inbox.submit('need a DOM probe', source_attempt=8, book=5,
                         model='small', role='coder')
            third = inbox.submit('need a DOM probe', source_attempt=9, book=5,
                                 model='small', role='coder')
            self.assertEqual(first.request_id, third.request_id)
            cards = inbox.pending()
            self.assertEqual(len(cards), 1)
            self.assertEqual(cards[0].repetitions, 3)
            self.assertEqual(cards[0].priority, 'high')
            self.assertEqual(cards[0].source_attempt, 9)
