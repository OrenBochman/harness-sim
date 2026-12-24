import random
import unittest

import diagnosis as fish
import meta_trial
import skill_session as sk


class SkillTests(unittest.TestCase):
    def test_budget_drops_and_denials(self):
        s = sk.Session(65)
        def fail(*args):
            self.fail('unexpected dispatch')
        s.request('skill','planning',fail)
        self.assertIn('Pólya',s.render())
        self.assertNotIn('Pólya',s.render(for_code=True))
        s.edit('E1')
        self.assertFalse(s.render())
        self.assertLessEqual(s.left,1)
        self.assertIsNone(s.request('css','p',fail))
        self.assertEqual(s.allowance-s.left,sum(x['cost'] for x in s.history))
        self.assertEqual(sk.Session(100).request('skill','../../etc/passwd',fail),'Unknown skill')

    def test_sample_subtree(self):
        c = fish.tree('coverage')
        a = fish.add(c,'New case','H1')
        b = fish.add(c,'Nested case',a)
        self.assertEqual(sk.sample(c,'H1',random.Random(1))['leaf'],b)
        self.assertIn('error',sk.sample(c,'H99',random.Random(1)))
        self.assertEqual(c['nodes'][b]['tries'],0)

    def test_search_and_test_witnesses(self):
        a = sk.Archive()
        for i,book,model,win in [(1,15,'other',True),(2,15,'local',False),(3,14,'other',True)]:
            case = dict(pages=['<p>Demo</p>'],expected=[[0,'X','Y']],before='fail',after='pass')
            a.observe(dict(id=i,book=book,model=model,credit=.2 if win else 0,
                      review=dict(fix=f'flush {i}',complaint='want CSS'),
                      solve=dict(title=f'B{book}/coverage/H1',report=f'row {i}',accepted=win,
                      harness={'nodes':{'H1':dict(label='CSS',report='unresolved',closed=False,last=i)}},
                      tests=[case])))
        def search(q):
            return a.search(q,15,'coverage','H1','local',4)
        self.assertTrue(search('').startswith('#1 '))
        self.assertIn('flush 1',search('help=coder leaf=H1 agent=others outcome=success'))
        self.assertNotIn('flush 3',search('issue=coverage'))
        self.assertIn('flush 3',search('book=all recent=1 help=coder'))
        self.assertIn('want CSS',search('help=harness agent=me outcome=failure'))
        self.assertIn('unresolved',search('role=harness'))
        self.assertEqual(search('leaf=H2'),'')
        self.assertEqual(a.tests('H1 #1',15,'coverage','H1')[0]['expected'],case['expected'])
        self.assertEqual(a.tests('B14/coverage',15,'coverage','H1')[0]['id'],3)
        self.assertEqual(a.tests('H2',15,'coverage','H1'),[])

    def test_endpoints(self):
        ref = [(0,'A','First'),(2,'Z','Last')]
        def checks(rows):
            result = meta_trial.tests(rows,ref,{})
            return result['first'],result['last']
        self.assertEqual(checks([]),('missing key','missing key'))
        self.assertEqual(checks([[0,'A','X'],list(ref[1])]),('wrong definition','exact'))
        self.assertEqual(checks(list(reversed(ref))),('misplaced','misplaced'))
