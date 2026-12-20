import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import focused_patch
import focused_value
import solve_mode


class FocusTest(unittest.TestCase):
    def test_tie_cannot_buy_recall_with_extras(self):
        old=dict(id=1,exact_entries=4967,returned=5489,matched_occurrences=5225)
        bad=dict(old,id=2,returned=10603,matched_occurrences=5242)
        self.assertTrue(solve_mode.surplus_regression(old,bad))
        self.assertFalse(solve_mode.surplus_regression(old,dict(bad,returned=5489)))
        self.assertFalse(solve_mode.surplus_regression(old,dict(old,passed=True)))

    def test_diagnostic(self):
        with patch.object(focused_patch.implementation,'run',return_value=(None,dict(error='timeout'))):
            with self.assertRaisesRegex(focused_patch.ReplayFailure,'worker returned timeout'):
                focused_patch.Local('',{},[],([],[],None),0)

    def test_separate_mutations_retries_and_retained_gain(self):
        with TemporaryDirectory() as tmp:
            d=Path(tmp)
            for i in range(1,6):
                (d/f'{i}.code.txt').write_text('def extract(pages): return []')
            v=focused_value.Shadow(d)
            v.observe(dict(id=1,book=23,expected=100,exact_entries=99))
            edit=dict(book=23,model='agent',policy='boundary mutation',seconds=1,sha256='k',
                      solve=dict(title='B23/text/H1',parent=1,exact_gain=0))
            for i in (2,3):
                v.observe(dict(edit,id=i,error='timeout'))
            v.observe(dict(edit,id=4,expected=100,exact_entries=100,passed=True,
                           solve=dict(edit['solve'],exact_gain=1)))
            v.observe(dict(edit,id=5,policy='local coder',expected=100,exact_entries=100))
            g=v.summary()
            self.assertEqual((g['attempts'],g['wins'],g['trained']),(1,0,1))
            self.assertEqual(v.hurdle.groups[()]['wins'],0)
            self.assertAlmostEqual(g['last']['delta'],.01)
            m=g['mutations']
            self.assertEqual((m['attempts'],m['wins'],m['trained'],m['retries']),(2,1,1,1))
            self.assertEqual(m['last']['id'],4)
