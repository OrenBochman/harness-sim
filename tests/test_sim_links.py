import random
import unittest

import sim_links
from study_cards import parse_review


class TestLinks(unittest.TestCase):
    def test_actionable_chain_and_matched_withholding(self):
        rows = [
            dict(id=1, book=1, helper='blocks', model='a', hypothesis='group headings',
                 review={'coder':'group headings', 'harness':'check boundaries'}),
            dict(id=2, book=1, helper='blocks', model='b', card_id=1,
                 prompt_strategy='cards', ast_key='edit-2', checks={'missing': 0},
                 improvement=.2, withholding_group='delivered'),
            dict(id=3, book=1, helper='blocks', model='b', ast_key='edit-3',
                 improvement=.05, withholding_group='withheld'),
        ]
        result = sim_links.lineage(rows, {row['id']: row for row in rows})
        chain = result['chains'][0]
        self.assertEqual(chain['authored']['hypothesis'], 'group headings')
        self.assertEqual(chain['retrieval'][0]['attempt'], 2)
        self.assertEqual(chain['adopted'][0]['gain'], .2)
        self.assertEqual(chain['tests'][0]['checks']['missing'], 0)
        self.assertEqual(result['withholding']['matched'], 1)
        self.assertFalse(result['withholding']['causal_claim'])

    def test_card_is_not_code_parent_or_implementation_receipt(self):
        rows = [
            dict(id=1,book=2,helper='blocks',model='a',review=dict(probe='links',
                 coder='filter heading blocks',harness='test missing rows',check='missing')),
            dict(id=2,book=2,model='b',probe='links',card_id=1,checks={'missing':2},
                 improvement=0),
            dict(id=3,book=2,model='c',base_id=2,card_id=1,passed=True,improvement=.04),
            dict(id=4,book=3,model='a',card_id=1,improvement=.1)]
        t = sim_links.lineage(rows,{r['id']:r for r in rows})
        request = t['requests'][0]
        self.assertTrue(request['probe_match'])
        self.assertEqual(request['gains'],[3,4])
        self.assertEqual(request['receipt']['observed'],2)
        self.assertEqual(request['status'],'Unverified')
        self.assertEqual(request['pass'],3)
        self.assertAlmostEqual(t['delayed'][3][1]['target'],.24)
        self.assertEqual(len(t['delayed'][4]),1)
        self.assertFalse(t['links'][-1]['same_book'])

    def test_no_self_delivery_or_boilerplate(self):
        c = sim_links.Collaboration()
        for i,text in enumerate(['one concrete fix','ignore blank headings']):
            c.observe(dict(id=i+1,book=3,helper='blocks',model='a',review={'coder':text}))
            self.assertEqual(len(c.latest),i)
        for n,role,model in [(2,'blocks','b'),(3,'blocks','a'),(3,'headword','b')]:
            self.assertEqual(c.assign(n,role,model,'missing',random.Random())[0],'ordinary')
        choices = [c.assign(3,'blocks','b','missing',random.Random(i)) for i in range(50)]
        self.assertEqual({a for a,_,_ in choices},{'pass','cooperate'})
        self.assertEqual({i for _,i,_ in choices},{2})
        for _ in range(4):
            c.observe(dict(arm='cooperate',cause='missing',improvement=.1,card_id=2))
        self.assertEqual(c.assign(3,'blocks','b','missing',random.Random())[0],'ordinary')

    def test_only_allowlisted_check_names(self):
        self.assertNotIn('check',parse_review('check=print(1)','blocks'))
        self.assertEqual(parse_review('check=extra','blocks')['check'],'extra')

    def test_distinct_credit_preserves_historical_replay(self):
        from study_cards import Cards
        import learning
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        for distinct,count in [(False,3),(True,1)]:
            with self.subTest(distinct=distinct), TemporaryDirectory() as root:
                policy = learning.Policy()
                policy.cards.update = Mock()
                cards = Cards(Path(root),None,policy)
                common = dict(book=1,model='a',learning=True,helper='blocks')
                rows = [dict(**common,id=1,improvement=0,review={'coder':'skip empty headings'})]
                rows.extend(dict(**common,id=i,improvement=.02 if i==4 else 0,
                                 card_id=1,distinct_credit=distinct) for i in range(2,5))
                for row in rows:
                    policy.cards.update.reset_mock()
                    cards.observe(row)
                self.assertEqual(policy.cards.update.call_count,count)
                links = sim_links.lineage(rows,{r['id']:r for r in rows})
                self.assertEqual(len(links['delayed'][4]),count)
