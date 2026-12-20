import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from bs4 import BeautifulSoup
import compact_dom as dom
import parser_trial
import focused_value


def page(content):
    return BeautifulSoup('<body>'+content+'</body>','html.parser').body


PAIR = '<p class="secretWord">Elm</p><p class="secretText">Tall tree</p>'


class CountedDOM(unittest.TestCase):
    def test_alias_pairs(self):
        pages=[page('<section>'+PAIR*3+'</section>') for _ in range(2)]
        original=str(pages)
        expected=[(0,'Elm','Tall tree'),(1,'Elm','Tall tree')]
        report=dom.scan(pages,expected)
        p=report['patterns'][0]
        self.assertEqual((p['repeats'],p['runs'],p['max_run'],p['pages']),(6,2,3,2))
        self.assertEqual(p['hits'],[6,0])
        self.assertIn('(p.c0 p.c1)×3',report['trees'][0]['tree'])
        self.assertEqual(report['trees'][0]['count'],2)
        self.assertEqual(p['xpath'][0],"./section/p[@class='c0']")
        self.assertEqual(dom.selector(pages,expected,p['css'])['matches'],6)
        self.assertEqual(dom.selector(pages,expected,p['phase_css'][0])['matching_keys'],2)
        self.assertEqual(dom.selector(pages,expected,report['paths'][0]['css'])['matches'],6)
        self.assertIn('error',dom.selector(pages,expected,'p.secretWord'))
        self.assertEqual(str(pages),original)
        for s in ('secretWord','secretText','Elm','Tall tree'):
            self.assertNotIn(s,json.dumps(report))
        rows=parser_trial.execute(dom.pair_candidate(report),[str(x) for x in pages])
        self.assertEqual(rows,[[0,'Elm','Tall tree']]*3+[[1,'Elm','Tall tree']]*3)

    def test_offsets_and_breaks(self):
        p=page(PAIR*2+'<br>'+PAIR*3+'<p class="secretWord">Tail</p>')
        report=dom.scan([p],[])
        pair=report['patterns'][0]
        self.assertEqual(pair['repeats'],5)
        self.assertEqual(pair['max_run'],3)
        self.assertIsNone(pair['phase_css'])
        self.assertEqual(pair['siblings'],12)
        self.assertIsNone(dom.pair_candidate(report))
        self.assertFalse(dom.scan([page(PAIR),page(PAIR)],[])['patterns'])

    def test_lengths_and_nested(self):
        for s in ['AABAABAAB','ABABAC','A'*51,'ABC'*40,'ABAABABB','']:
            self.assertEqual(''.join(u*n for _,u,n in dom.runs(s)),s)
        self.assertEqual(list(dom.runs('AABAABAAB')),[(0,'AAB',3)])
        nodes=dom.scan([page('<section><p>Word</p><p>Text</p></section>'*4)],[])
        self.assertIn('(section[(p)×2])×4',nodes['trees'][0]['tree'])
        self.assertEqual(dom.detail(nodes,'paths 0'),nodes['paths'])


class FocusedValue(unittest.TestCase):
    def test_shadow(self):
        with TemporaryDirectory() as tmp:
            d=Path(tmp)
            v=focused_value.Shadow(d)
            for i in range(1,56):
                (d/f'{i}.code.txt').write_text('def extract(pages): return []')
                r=dict(id=i,book=1,expected=20,exact_entries=i%2,seconds=1,policy='fast coder',model='x',
                       solve=dict(title='B1/coverage/H1',parent=i-1,exact_gain=i%2))
                v.observe(r)
            self.assertEqual(v.summary()['trained'],54)
            self.assertEqual(v.summary()['test'],4)
            self.assertEqual(v.last['delta'],.05)
            self.assertEqual(v.summary()['wins'],27)
            v.observe(dict(r,id=56,error='TypeError',solve=dict(r['solve'],exact_gain=0)))
            self.assertEqual(v.summary()['trained'],54)
            self.assertEqual(v.summary()['attempts'],55)
