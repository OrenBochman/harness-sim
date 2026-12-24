import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from bs4 import BeautifulSoup

import continuation as ct
import dashboard
import experiment
import focused_patch as fp
from meta_memory import records
import meta_trial
import sim_trial
import skill_session
import structural

SOURCE="""def blocks(page):
    return page.find_all(['p','dt'])

def definition(group, word):
    return '\\n\\n'.join(x.get_text().strip() for x in group[1:])

def extract(pages):
    rows=[]
    for i,page in enumerate(pages):
        group=[]
        for tag in blocks(page):
            if tag.name=='dt':
                if group:
                    rows.append((i,group[0].text,definition(group,group[0].text)))
                group=[]
            group.append(tag)
        if group:
            rows.append((i,group[0].text,definition(group,group[0].text)))
    return rows"""


def fixture():
    pages=[]
    expected=[]
    for i in range(3):
        html=''
        for j in range(6):
            label=f'Secret{i}{j}'
            gap=i==1 and 0<j<5
            text=['Start']
            html+=f'<dt>{label}</dt><p>Start</p>'
            if gap:
                html+='<blockquote class="private">Hidden extra content</blockquote>'
                text.append('Hidden extra content')
            html+='<p>End</p>'
            text.append('End')
            expected.append((i,label,'\n\n'.join(text)))
        pages.append(BeautifulSoup('<body>'+html+'</body>','html.parser').body)
    return pages,expected


class ContinuationTests(unittest.TestCase):
    def test_probe_to_full_gate(self):
        pages,expected=fixture()
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            study=root/'study'
            study.mkdir()
            (root/'meta-latest').symlink_to('study')
            (study/'run.json').write_text(json.dumps(dict(meta=True,models=['qwen2.5-coder:7b'],
                            seconds=90,sources={'5':'synthetic'})))
            def run(*flags):
                def respond(model,prompt,*args,schema=None,**kw):
                    self.assertFalse(flags and 'pin' in flags,'Expected zero model calls')
                    return ('{}' if schema else SOURCE),{}
                with patch.object(dashboard,'ROOT',root),patch('sys.argv',['experiment','meta','--resume',
                     '--no-web','--attempts','1',*flags]),patch.object(meta_trial,'load_book',return_value=(pages,expected)), \
                     patch.object(structural,'alternatives',return_value=[]),patch.object(sim_trial,'generate',side_effect=respond):
                    self.assertEqual(experiment.main(),0)
                    return list(records(study/'scores.jsonl'))[-1]
            first=run('--solve','5')
            self.assertEqual(first['exact_entries'],14)
            win=run('--focus','pin','--new-focus')
            self.assertTrue(win['passed'])
            self.assertEqual(win['policy'],'continuation mutation')
            self.assertEqual(win['solve']['exact_gain'],4)
            trace=win['solve']['investigation']
            lab=trace['continuation']
            self.assertEqual(lab['tags'],['blockquote'])
            saved=json.loads((study/'issues/B5.continuation.json').read_text())
            self.assertEqual(saved['selected'],lab['selected'])
            self.assertEqual(len(lab['pairs']),4)
            self.assertEqual(lab['trials'][0]['fixed'],[7,8,9,10])
            self.assertEqual(trace['gate']['retained'],14)
            self.assertEqual(trace['gate']['lost'],0)
            for secret in ('Secret','Hidden','private','Start'):
                self.assertNotIn(secret,json.dumps(lab))
            self.assertEqual(run()['id'],win['id'])

    def test_skip_regressing_mutations(self):
        pages,expected=fixture()
        # An unrelated element with the same tag spoils a passing control.
        pages[1].dt.insert_after(BeautifulSoup('<blockquote>Other noise</blockquote>','html.parser').blockquote)
        html=list(map(str,pages))
        local=fp.Local(SOURCE,dict(exact_entries=14,returned=18,passed=False),pages,
                       (html,expected,sim_trial.words(expected)),0)
        lab,choice=ct.screen(local,pages,lambda _:False,lambda _:None)
        self.assertIsNone(choice)
        self.assertTrue(all(t['lost']==1 and t['new']==4 for t in lab['trials']))

    def test_sim_fallback(self):
        archive=skill_session.Archive()
        archive.observe(dict(id=1,book=5,model='a',review=dict(fix='Probe continuation'),
                  solve=dict(title='B5/definitions/H3',report='Missing paragraphs',tests=[])))
        value=archive.advice('issue=coverage leaf=H2 help=coder',5,'definitions','H3','b',2)
        self.assertIn('Fallback B5',value)
        self.assertIn('Probe continuation',value)
        self.assertNotIn('issue=coverage',skill_session.GUIDES['sim_search'])

    def test_review(self):
        result=dict(passed=False,expected=7276,exact_entries=7272)
        review=ct.review(result,dict(extra=0,order_ok=True),
                         dict(conclusion='The implementation is correct.',fix='No further fixes are needed.'))
        self.assertIn('4 non-exact',review['conclusion'])
        self.assertNotIn('correct',review['conclusion'])
        self.assertIn('continuation',review['fix'])
        self.assertIn('passed',ct.review(dict(passed=True),{},dict(conclusion='failure'))['conclusion'])

    def test_local_recovery(self):
        from types import SimpleNamespace
        other=SOURCE.replace("['p','dt']","['dt','p']")
        self.assertEqual(ct.equivalent(SOURCE),ct.equivalent(other))
        local=SimpleNamespace(old=SOURCE,target='blocks')
        answers=iter(["def blocks(page): return page.find_all(['dt','p'])",
                     "def blocks(page): return page.find_all(['dt','p','article'])"])
        pipeline={}
        code=ct.recover(local,other,'',lambda *args:next(answers),lambda code:False,pipeline)
        self.assertIn('article',code)
        self.assertEqual(code.split('def definition')[1],SOURCE.split('def definition')[1])
        self.assertEqual(pipeline['duplicate_route'],'local DPP')
