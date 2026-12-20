import ast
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
import repair_design as rd
import repair_operators as ops
import sim_trial
import solve_mode
import structural

CODE="""def blocks(page):
    return page.find_all('p')

def headword(block):
    mark = block.find('strong') or block.find('a')
    return mark.get_text() if mark else ''

def extract(pages):
    rows = []
    for i, page in enumerate(pages):
        active = False
        for block in blocks(page):
            word = headword(block)
            if word:
                active = block.get_text().startswith(word)
                if active:
                    rows.append([i,word,block.get_text()[len(word):].strip()])
            elif active:
                rows[-1][2] += '\\n\\n'+block.get_text()
    return rows"""


def fixture(html,ref):
    pages=[BeautifulSoup(s,'html.parser').body for s in html]
    rows,_=rd.implementation.run(CODE,html,'list')
    prior=sim_trial.evaluate(rows,ref,len(html),sim_trial.words(ref),CODE,False)
    return pages,fp.Local(CODE,prior,pages,(html,ref,sim_trial.words(ref)),0)


class TestOperators(unittest.TestCase):
    def test_missing_paragraphs_old_cache(self):
        body='<p class="h"><strong>Key</strong> A</p>'
        body+=''.join('<p class="d">part <strong>Test</strong></p>' if i%2==0 else
                     '<p class="d">part Test</p>' for i in range(8))
        body+='<p class="h"><strong>Next</strong> B</p>'
        ref=[(0,'Key','A'+'\n\npart Test'*8),(0,'Next','B')]
        pages,local=fixture(['<body>'+body+'</body>'],ref)
        old=rd.diagnose(local,pages)
        old['trials']=[dict(key='used',name='strip',seconds=.1,family='text')]
        self.assertTrue(ops.inside(old))
        lab,code=rd.experiment(local,pages,lambda k:False,lambda _:None,rd.Design(),23,1,old,limit=1)
        self.assertEqual(lab['selected'],'label internal')
        self.assertEqual(lab['trials'][-1]['fixed'],[0])
        self.assertEqual(len(old['trials']),1)
        self.assertNotIn('part Test',code)
        self.assertNotIn('part Test',json.dumps(lab))

    def test_page_prefix(self):
        html=['<body><p><strong>Key</strong> A</p></body>',
              '<body><p>continued</p><p><strong>Next</strong> B</p></body>']
        pages,local=fixture(html,[(0,'Key','A\n\ncontinued'),(1,'Next','B')])
        lab,code=rd.experiment(local,pages,lambda k:False,lambda _:None,rd.Design(),23,1)
        self.assertTrue(code)
        self.assertTrue(lab['selected'].startswith('page prefix'))

    def test_composition_and_operator_learning(self):
        pages,local=fixture(['<body><p><strong>Key</strong> A</p></body>'],[(0,'Key','B')])
        rule=dict(marker='bold',first='minority_style',second='internal',combine='or')
        self.assertFalse(ops.valid(dict(rule,marker='x()')))
        variants=list(ops.variants(local,rule,rd.wrap))
        self.assertEqual(len(variants),6)
        for *_,code in variants:
            ast.parse(code)
        design=rd.Design()
        pool=[dict(name=name,family='boundary',evidence=1) for name in ('internal','body_style')]
        for _ in range(2):
            design.observe(1,2,dict(version=rd.VERSION,defect='text',trials=[
                dict(**pool[0],seconds=1,key='a',useful=False),dict(**pool[1],seconds=1,key='b',useful=True)]))
        self.assertEqual(design.choose('text',pool)[0],pool[1])
        self.assertEqual(design.operator('text',pool[1])['attempts'],1)

    def test_invent_promote_resume(self):
        pages=[BeautifulSoup('<body><p><strong>Key</strong> private\xadword !</p>'
                            '<p><strong>Next</strong> B</p></body>','html.parser').body]
        ref=[(0,'Key','privateword!'),(0,'Next','B')]
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            study=root/'study'
            study.mkdir()
            (root/'meta-latest').symlink_to('study')
            (study/'run.json').write_text(json.dumps(dict(meta=True,models=['qwen2.5-coder:7b'],
                                seconds=90,sources={'23':'synthetic'})))
            strong='qwen2.5-coder:14b'
            rule=dict(first='remove soft hyphen',second='tight punctuation',scope='all')
            def run(*flags):
                def respond(model,prompt,*args,schema=None,**kwargs):
                    if flags and '--focus' in flags:
                        self.assertEqual(model,strong)
                        self.assertNotIn('privateword',prompt)
                        self.assertIn('scope',schema['properties'])
                        return json.dumps(rule),{}
                    return ('{}' if schema else CODE),{}
                with patch.object(dashboard,'ROOT',root),patch('sys.argv',['experiment','meta','--resume',
                    '--no-web','--attempts','1',*flags]),patch.object(meta_trial,'load_book',return_value=(pages,ref)), \
                    patch.object(structural,'alternatives',return_value=[]),patch.object(sim_trial,'generate',side_effect=respond):
                    self.assertEqual(experiment.main(),0)
                    return list(records(study/'scores.jsonl'))[-1]
            first=run('--solve','23')
            self.assertEqual(first['exact_entries'],1)
            original=solve_mode.Solver.__init__
            def stalled(self,s):
                original(self,s)
                self.stale[23]=3
            with patch.object(solve_mode.Solver,'__init__',stalled):
                win=run('--focus','pin','--new-focus','--focus-model',strong)
            self.assertTrue(win['passed'])
            self.assertEqual(win['calls'],1)
            self.assertEqual(win['solve']['investigation']['invention']['status'],'selected')
            self.assertEqual(run()['id'],win['id'])
            with patch.object(dashboard,'ROOT',root):
                config=json.loads((study/'run.json').read_text())
                restored=solve_mode.Solver(meta_trial.Study(study,config,lambda _:None))
                self.assertEqual(restored.design.recipes,[rule])
