import json
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bs4 import BeautifulSoup
import dashboard
import experiment
import focused_patch as fp
import meta_trial
from meta_memory import records
import repair_design as rd
import sim_trial
import structural

PARSER="""def blocks(page):
    return page.find_all('p')

def headword(block):
    mark = block.find('strong') or block.find('a')
    return mark.get_text() if mark else ''

def extract(pages):
    rows = []
    for i,page in enumerate(pages):
        for p in blocks(page):
            key = headword(p)
            if key:
                rows.append([i,key,p.get_text().removeprefix(key).strip()])
            elif rows:
                rows[-1][2] += '\\n\\n'+p.get_text()
    return rows"""


def fixture():
    pages=[]
    ref=[]
    for i in range(3):
        content=''
        for j in range(4):
            word=f'Secret{i}{j}'
            content+=f'<p><strong>{word}</strong> Result</p>'
            text='Result'
            if (i,j)==(1,2):
                content+='<p><a href="#private">Continuation</a> remaining</p>'
                text+='\n\nContinuation remaining'
            ref.append((i,word,text))
        pages.append(BeautifulSoup('<body>'+content+'</body>','html.parser').body)
    return pages,ref


class TestDesign(unittest.TestCase):
    def test_decisions_and_replay(self):
        d=rd.Design()
        pool=[dict(family=k,evidence=1) for k in ['boundary','text','text']]
        chosen,forecasts=d.choose('extras',pool)
        self.assertEqual(chosen['family'],'text')
        self.assertGreater(forecasts['text']['kg'],0)
        lab=dict(version=rd.VERSION,defect='extras',
                 trials=[dict(key='a',family='text',seconds=1,useful=False)])
        d.observe(23,13,lab)
        d.observe(23,13,lab)
        chosen,p=d.choose('extras',pool)
        self.assertEqual(chosen['family'],'boundary')
        self.assertEqual(p['text']['beta'],2)
        self.assertEqual(d.choose('coverage',pool)[1]['text']['beta'],1)
        lab['trials'][0].update(key='b',error='timeout')
        d.observe(23,13,lab)
        self.assertEqual(d.choose('extras',pool)[1]['text']['beta'],2)

    def test_matched_multiplicity(self):
        ref=[(0,'a','one'),(0,'a','two'),(0,'b','three')]
        rows=[[0,'a','two'],[0,'a','partial'],[0,'extra','x'],[0,'b','three']]
        page=BeautifulSoup('<body></body>','html.parser').body
        with patch.object(rd.implementation,'run',return_value=(rows,None)):
            local=fp.Local(PARSER,dict(exact_entries=2,returned=4,passed=False),[page],
                           ([str(page)],ref,sim_trial.words(ref)),0)
        self.assertEqual(local.aligned[0][2],'partial')
        self.assertEqual(local.extras,[(0,'extra','x')])
        self.assertEqual(local.errors,[0])
        self.assertFalse(rd.compare(rows,[rows[0]],ref)['useful'])
        self.assertTrue(rd.compare(rows,rows[:2]+rows[3:],ref)['useful'])
        self.assertFalse(rd.compare([],[],ref)['useful'])
        self.assertFalse(rd.compare([[0,'x','bad']],[],ref)['useful'])

    def test_monolithic(self):
        html='<body><p>Test</p></body>'
        page=BeautifulSoup(html,'html.parser').body
        code='def extract(pages): return [(0,"A"," text ")]'
        ref=[(0,'A','text')]
        local=fp.Local(code,dict(exact_entries=0,returned=1,passed=False),[page],
                       ([html],ref,sim_trial.words(ref)),0)
        lab,winner=rd.experiment(local,[page],lambda _:False,lambda _:None,rd.Design(),91,1)
        self.assertEqual(lab['selected'],'strip')
        self.assertTrue(winner)
        self.assertEqual(lab['trials'][0]['new'],1)

    def test_boundary_repair_resume(self):
        pages,expected=fixture()
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            study=root/'study'
            study.mkdir()
            (root/'meta-latest').symlink_to('study')
            (study/'run.json').write_text(json.dumps(dict(meta=True,models=['qwen2.5-coder:7b'],
                            seconds=90,sources={'23':'synthetic'})))
            def turn(*args):
                def generate(*a,schema=None,**kw):
                    self.assertNotIn('pin',args)
                    return ('{}' if schema else PARSER),{}
                with patch.object(dashboard,'ROOT',root),patch('sys.argv',['experiment','meta','--resume',
                     '--no-web','--attempts','1',*args]),patch.object(meta_trial,'load_book',return_value=(pages,expected)), \
                     patch.object(structural,'alternatives',return_value=[]),patch.object(sim_trial,'generate',side_effect=generate):
                    self.assertEqual(experiment.main(),0)
                    return list(records(study/'scores.jsonl'))[-1]
            first=turn('--solve','23')
            self.assertEqual(first['checks']['extra'],1)
            win=turn('--focus','pin','--new-focus')
            self.assertTrue(win['passed'])
            self.assertEqual(win['calls'],0)
            trace=win['solve']['investigation']
            self.assertEqual(trace['validation']['extras_removed'],1)
            self.assertEqual(trace['validation']['retained'],11)
            lab=json.loads((study/'issues/B23.continuation.json').read_text())
            self.assertEqual(lab['defect'],'boundary')
            self.assertEqual(lab['selected'],'a link')
            key=lab['selected_leaf']
            self.assertEqual(win['solve']['title'].split('/')[-1],key)
            node=win['solve']['charts']['definitions']['nodes'][key]
            self.assertEqual((node['tries'],node['gains'],node['useful']),(1,1,1))
            self.assertEqual(lab['trials'][-1]['route']['leaf'],key)
            self.assertEqual(lab['trials'][0]['posterior'],[2,1])
            self.assertEqual(lab['extras'][0]['overlap'][0]['position'],6)
            self.assertFalse((study/'issues/B5.continuation.json').exists())
            for secret in ('Secret','Continuation remaining','private'):
                self.assertNotIn(secret,json.dumps(lab))
            self.assertEqual(turn()['id'],win['id'])

    def test_transfer_is_weak_balanced_and_not_a_win(self):
        design=rd.Design()
        good=dict(book=5,helper='blocks',delta=dict(precision=0,recall=0,exact_f1=-.001))
        other=dict(book=10,helper='blocks',delta=dict(precision=0,recall=-1,exact_f1=-1))
        design.priors=rd.sensitivity_prior.estimate([good]*9+[other,dict(book=5,helper='blocks',error='timeout')])
        pool=[dict(family=f,evidence=1) for f in ('text','continuation')]
        chosen,p=design.choose('continuation',pool)
        self.assertEqual(chosen['family'],'continuation')
        self.assertEqual(p['continuation']['sensitivity']['rate'],.5)
        self.assertEqual(design.posterior('continuation','continuation'),(1.125,.875))
        self.assertFalse(design.observed)
        lab=dict(version=rd.VERSION,defect='continuation',
                 trials=[dict(key='test',family='continuation',seconds=1,useful=False)])
        for _ in range(2):
            design.observe(23,42,lab)
        self.assertEqual(design.posterior('continuation','continuation'),(1.125,1.875))
        self.assertEqual(design.choose('continuation',pool)[0]['family'],'text')

    def test_prior_refresh_only_screens_unseen_candidates_once(self):
        from types import SimpleNamespace
        local=SimpleNamespace(base=None,rows=[],html=[],expected=[])
        cached=dict(version=rd.VERSION,defect='extras',trials=[dict(key='old',family='text',seconds=1)],
                    extra_count=1,tags=[])
        pool={k:dict(key=k,family='text',name=k,code=k,evidence=1) for k in ('old','new','third')}
        design=rd.Design()
        design.prior_id='updated'
        with patch.object(rd,'pool_for',return_value=pool),patch.object(rd.implementation,'preflight',
                return_value=dict(error='TypeError')) as check:
            for _ in range(2):
                cached,_=rd.experiment(local,[],lambda k:False,lambda _:None,design,23,42,cached,limit=1)
            check.assert_called_once_with('new',[])
