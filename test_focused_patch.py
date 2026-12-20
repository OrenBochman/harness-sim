import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
import dashboard
import experiment
import focused_patch as fp
import meta_trial
from meta_memory import records
import sim_trial
import structural

SOURCE="""def definition(group, word):
    return group[0].get_text().split(':',1)[1].strip()

def extract(pages):
    rows=[]
    for i,page in enumerate(pages):
        for p in page.find_all('p'):
            if ':' in p.get_text():
                word=p.get_text().split(':')[0]
                rows.append((i,word,definition([p],word)))
    return rows"""
GOOD="""def definition(group, word):
    return group[0].get_text().split(':',1)[1].strip().lstrip('!')"""
BAD="""def definition(group, word):
    return 'broken'"""


class TestFocus(unittest.TestCase):
    def test_occurrences(self):
        ref=[(0,'a','x'),(0,'a',' y'),(0,'a','x'),(1,'a','z')]
        rows=list(map(list,ref))
        def score(data):
            return sim_trial.evaluate(data,ref,2,sim_trial.words(ref),'',False)
        for k in ('precision','recall','distinct_key_recall','distinct_key_precision','exact_f1','definition_f1'):
            self.assertEqual(score(rows)[k],1)
        self.assertFalse(score(rows[::-1])['passed'])
        self.assertEqual(score(rows+[rows[0]])['precision'],.8)
        reordered=[rows[2],rows[0],[0,'a','y'],[2,'a','z']]
        s=score(reordered)
        self.assertEqual((s['exact_entries'],s['recall'],s['distinct_key_recall']),(2,.75,.5))
        check=meta_trial.tests(reordered,ref,s)
        self.assertEqual((check['wrong_text'],check['whitespace_only'],check['missing'],check['extra']),(0,1,1,1))

    def test_persistence(self):
        b={5:dict(expected=7276,exact_entries=7272,returned=7276,checks=dict(order_ok=True)),
           23:dict(expected=2848,exact_entries=2847,returned=2864,checks=dict(extra=16))}
        f=fp.Investigation(dict(focus='nearest',focus_id='test'))
        self.assertEqual(f.select([23,5],b,23),5)
        for i in range(12):
            f.observe(dict(book=5,passed=False,seconds=1,solve=dict(accepted=True,
                 investigation=dict(id='test',reason='nearest',decision='gain'))))
            if i==7:
                self.assertEqual(f.select([23,5],{},23),5)
        self.assertEqual(f.select([23,5],b,23),5)
        f=fp.Investigation(dict(focus='pin',focus_id='test'))
        self.assertEqual(f.select([23,5],b,23),23)
        for i in range(3):
            f.observe(dict(book=23,passed=False,seconds=1,error='duplicate AST',
               solve=dict(accepted=False,investigation=dict(id='test',reason='pin',decision='duplicate AST'))))
        self.assertEqual(f.select([23,5],b,23),23)
        self.assertEqual((f.branch,f.cycle,f.stale),(0,2,0))
        self.assertEqual(f.measured,0)

    def test_gate_and_branch(self):
        import plan_contract
        cases,_=plan_contract.prepare(dict(layout='term'),[],'term','')
        self.assertFalse(plan_contract.execute(cases[0],plan_contract.mock('rows')))
        self.assertFalse(plan_contract.execute(cases[0],'def extract(pages): return []'))
        f=fp.Investigation(dict(focus='pin',focus_id='test'))
        for _ in range(3):
            f.observe(dict(book=5,seconds=2,error='duplicate AST',passed=False,solve=dict(accepted=False,
               investigation=dict(id='test',reason='pin',decision='duplicate AST',target_count=2))))
        self.assertEqual((f.branch,f.stale,f.seconds,f.select([5],{},5)),(1,0,6,5))
        f.observe(dict(book=5,seconds=1800,error='timeout',passed=False,solve=dict(accepted=False,
               investigation=dict(id='test',reason='pin',decision='timeout',target_count=2))))
        self.assertEqual(f.select([5],{},5),5)
        for _ in range(12):
            f.observe(dict(book=5,seconds=1,passed=False,solve=dict(accepted=False,
                investigation=dict(id='test',reason='pin',decision='tie',target_count=2))))
        self.assertEqual(f.select([5],{},5),5)
        f.observe(dict(book=5,seconds=1,passed=True,solve=dict(accepted=True,
            investigation=dict(id='test',reason='pin',decision='promote'))))
        self.assertIsNone(f.select([5],{},5))

    def test_isolation(self):
        self.assertIsNone(fp.patch(SOURCE,'definition',GOOD+'\ndef extract(pages): return []'))
        self.assertTrue(fp.patch(SOURCE,'definition',GOOD).endswith(SOURCE[SOURCE.index('\n\ndef extract'):]))
        key=fp.reject_key(5,'v',1,SOURCE,[])
        self.assertEqual(key,fp.reject_key(5,'v',1,SOURCE+'\n',[]))
        self.assertNotEqual(key,fp.reject_key(5,'v',2,SOURCE,[]))
        self.assertNotEqual(key,fp.reject_key(5,'new',1,SOURCE,[]))

    def test_four_defect_replay(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            study=root/'study'
            study.mkdir()
            (root/'meta-latest').symlink_to('study')
            (study/'run.json').write_text(json.dumps(dict(meta=True,models=['qwen2.5-coder:7b'],
                            seconds=90,sources={'5':'synthetic'})))
            pages=[]
            expected=[]
            for i in range(3):
                body=''
                for j in range(6):
                    name=f'Private{i}{j}'
                    word=f'Secret{j}'
                    body+=f'<p><b>{name}</b>: '+('!' if i==0 and 1<=j<=4 else '')+word+'</p>'
                    expected.append((i,name,word))
                pages.append(BeautifulSoup('<body>'+body+'</body>','html.parser').body)
            prompts=[]
            def run(answer,*args):
                steps=iter(['sim_search','plan'] if answer!=SOURCE else ['plan'])
                def response(model,prompt,*a,schema=None,**kw):
                    self.assertNotIn('Private',prompt)
                    self.assertNotIn('Secret',prompt)
                    if not schema:
                        prompts.append(prompt)
                        return answer,{}
                    if 'leaf' in schema['properties']:
                        tool=next(steps)
                        return json.dumps(dict(tool=tool,argument='punctuation',prediction='fix four',
                                               layout='rows' if answer==SOURCE else 'term',leaf='H1')),{}
                    if 'conclusion' in schema['properties']:
                        return json.dumps(dict(fix='Review punctuation before text',action='keep')),{}
                    return '{}',{}
                with patch.object(dashboard,'ROOT',root),patch('sys.argv',['experiment','meta','--resume',
                     '--no-web','--attempts','1',*args]),patch.object(meta_trial,'load_book',return_value=(pages,expected)), \
                     patch.object(structural,'alternatives',return_value=[]),patch.object(sim_trial,'generate',side_effect=response):
                    self.assertEqual(experiment.main(),0)
                    return list(records(study/'scores.jsonl'))[-1]
            first=run(SOURCE,'--solve','5','--test-alpha','0')
            self.assertEqual(first['exact_entries'],14)
            bad=run(BAD,'--focus','pin','--new-focus')
            self.assertFalse(bad['solve']['accepted'])
            self.assertEqual(bad['error'],'matched control regression')
            self.assertIn('Review punctuation',prompts[-1])
            self.assertIn('E1',bad['solve']['pipeline']['evidence_ids'])
            self.assertEqual(len(bad['solve']['investigation']['cases']),4)
            repeat=run(BAD)
            self.assertEqual(repeat['error'],'cached deterministic failure')
            winner=run(GOOD)
            self.assertTrue(winner['passed'])
            self.assertEqual(winner['solve']['parent'],1)
            self.assertEqual(winner['solve']['exact_gain'],4)
            self.assertEqual(winner['solve']['tests'][0]['gate'],'advisory')
            self.assertEqual(winner['solve']['investigation']['gate']['retained'],14)
            self.assertEqual((study/'winner-5.txt').read_text(),fp.patch(SOURCE,'definition',GOOD))
            focus=json.loads((study/'progress.json').read_text())['investigations']['focus']
            self.assertEqual((focus['measured'],focus['stop']),(1,'Solved'))
            self.assertEqual(run(GOOD)['id'],winner['id'])
