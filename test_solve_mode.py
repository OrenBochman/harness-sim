import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
import dashboard
import diagnosis
import experiment
import meta_trial
from meta_memory import records
import solve_mode
import structural


class TestSolve(unittest.TestCase):
    def test_live_solver_rebinds_compatible_reloaded_class(self):
        live = object.__new__(solve_mode.Solver)
        reloaded = type('ReloadedSolver', (), {})
        module = type('Module', (), {'Solver': reloaded})()
        with patch.object(solve_mode.importlib, 'reload', return_value=module):
            loaded, detail = live.hot_reload_from_patch(['solve_mode.py'])
        self.assertTrue(loaded, detail)
        self.assertIs(type(live), reloaded)

    def test_live_solver_refuses_patch_without_solver_module(self):
        live = object.__new__(solve_mode.Solver)
        loaded, detail = live.hot_reload_from_patch(['plugins.py'])
        self.assertFalse(loaded)
        self.assertIn('did not change solve_mode.py', detail)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.study = self.root/'study'
        self.study.mkdir()
        (self.root/'meta-latest').symlink_to('study')
        config = dict(meta=True,models=['qwen2.5-coder:7b'],seconds=90,sources={'15':'synthetic'})
        (self.study/'run.json').write_text(json.dumps(config))
        self.pages = [BeautifulSoup('<body><h2>X</h2><div class="secret"><p><span>Alpha</span></p>'
                     '<p>First private</p></div><div><p>Beta</p><p>Second</p></div></body>',
                     'html.parser').body]
        self.expected = [(0,'Alpha','First private'),(0,'Beta','Second')]

    def run_once(self,reply,*args):
        cli = ['experiment','meta','--resume','--no-web','--attempts','1',*args]
        with patch.object(dashboard,'ROOT',self.root),patch('sys.argv',cli), \
             patch.object(meta_trial,'load_book',return_value=(self.pages,self.expected)), \
             patch.object(meta_trial.sim,'generate',side_effect=reply):
            self.assertEqual(experiment.main(),0)
            return list(records(self.study/'scores.jsonl'))[-1]

    def test_overnight_rotation(self):
        from types import SimpleNamespace
        study=SimpleNamespace(config=dict(focus='rotate',solve=23,sources={'23':'a','12':'b'}),
                              folder=self.study,winners=set(),bad=set(),cached=None)
        solver=solve_mode.Solver(study)
        for i in range(1,71):
            n=solver.choose()
            self.assertIn(n,(23,12))
            solver.visits[n]+=1
            solver.stale[n]+=1
            solver.last[n]=i
            study.cached=n
        for n in (12,23):
            self.assertGreater(solver.visits[n],12)
            self.assertGreater(solver.branch_state(n)[0],0)
        study.winners.add(23)
        self.assertEqual(solver.choose(),12)

    def test_dom_pair_solver(self):
        self.pages = [BeautifulSoup('<body><p class="a">Alpha</p><p class="b">First private</p>'
                    '<p class="a">Beta</p><p class="b">Second</p></body>', 'html.parser').body]
        result = self.run_once(AssertionError('unexpected model call'),'--solve','15')
        self.assertTrue(result['passed'])
        index = json.loads((self.study/'issues/index.json').read_text())
        self.assertEqual(index['dom']['B15']['patterns'][0]['hits'],[2,0])
        self.assertEqual(index['shadow']['attempts'],0)
        self.assertNotIn('Alpha',(self.study/'issues/B15.dom.json').read_text())

    def test_private_tree(self):
        report = structural.structure(self.pages,self.expected)
        probe = structural.probe(self.pages,self.expected,'div > p:first-child')
        self.assertEqual(probe['matching_keys'],2)
        self.assertIn('error',structural.probe(self.pages,self.expected,'[title]'))
        for secret in ('Alpha','private','secret'):
            self.assertNotIn(secret,json.dumps([report,probe]))

    def test_fast_path(self):
        r = self.run_once(AssertionError('unexpected call'),'--solve','15')
        self.assertTrue(r['passed'])
        self.assertEqual(r['solve']['exact_gain'],2)
        self.assertTrue((self.study/'winner-15.txt').exists())
        self.assertTrue((self.study/'issues/B15.md').exists())
        self.assertNotIn('private',(self.study/'sim.jsonl').read_text())

    def test_plan_review_and_retry(self):
        self.pages = [BeautifulSoup('<body><p>Private</p></body>','html.parser').body]
        self.expected = [(0,'Private','Private')]
        calls = []
        def respond(model,prompt,seed,temp,limit,schema=None):
            self.assertNotIn('Private',prompt)
            calls.append(prompt)
            if not schema:
                return "def extract(pages): return [(0, 'Demo', 'Sample')]",{}
            if 'tool' in schema['properties']:
                if 'leaf' not in schema['properties']:
                    return '{"tool":"css","argument":"p"}',{}
                return json.dumps(dict(tool='css' if len(calls)==1 else 'plan',argument='p',
                                       leaf='H2',layout='term',api='select',edit='Page filter misses labels')),{}
            if 'pages' in schema['properties']:
                return json.dumps(dict(pages=['<body><dl><dt>Demo</dt><dd>Sample</dd></dl><!--'+str(seed)+'--></body>'],
                                       rows=[dict(page=0,word='Demo',text='Sample')])),{}
            return json.dumps(dict(action='split',alternative='Check short pages',
                                   conclusion='Too few labels',complaint='Need paragraph count')),{}
        r = self.run_once(respond,'--solve','15','--test-alpha','1','--plan-requests','1')
        c = r['solve']
        self.assertEqual(len(c['requests']),1)
        self.assertEqual(len(c['tests']),2)
        self.assertEqual(c['pipeline']['deferred'],'Check short pages')
        self.assertEqual(c['harness']['nodes']['H1']['tries'],1)
        again = self.run_once(respond)
        self.assertEqual(again['error'],'duplicate AST')
        self.assertIn('Too few labels',' '.join(calls[6:]))
        # The rejected coder cannot earn a try. Independently executed
        # screens before the coder must survive that rollback.
        before=c['charts']['coverage']
        after=again['solve']['charts']['coverage']
        for key,node in before['nodes'].items():
            restored={k:v for k,v in after['nodes'][key].items() if k not in ('screens','useful')}
            self.assertEqual(restored,node)
        self.assertEqual(sum(x['tries'] for x in after['nodes'].values()),
                         sum(x['tries'] for x in before['nodes'].values()))
        lab=again['solve']['investigation']['continuation']
        self.assertEqual(sum(x.get('screens',0) for x in after['nodes'].values()),len(lab['trials']))
        self.assertTrue(again['solve']['pipeline']['rollback'])

    def test_back_to_trial(self):
        self.run_once(AssertionError('unexpected call'),'--solve','15')
        def answer(model,prompt,*args,**kwargs):
            return 'def accept_page(page): return bool(page)',dict(done_reason='stop')
        r = self.run_once(answer,'--solve','0')
        self.assertNotIn('solve',r)
        self.assertEqual(json.loads((self.study/'run.json').read_text())['solve'],0)

    def test_warmup_only_on_model_request(self):
        import warmup
        probes=[]
        self.pages = [BeautifulSoup('<body><p>Private</p></body>','html.parser').body]
        self.expected = [(0,'Private','Private')]
        def respond(model,prompt,seed,*args,schema=None):
            if 87010<=seed<87013:
                self.assertNotIn('Private',prompt)
                probes.append(seed)
                return json.dumps(dict(answer=warmup.PROBES[seed-87010][1])),dict(eval_count=3,prompt_eval_count=10)
            return ('{}' if schema else 'def extract(pages): return []'),{}
        r=self.run_once(respond,'--solve','15','--warmup')
        self.assertEqual(len(probes),3)
        self.assertEqual(r['solve']['forecast']['passed'],3)
        self.assertEqual(r['solve']['warmup_cost']['input'],30)
        self.assertEqual(r['eval_count'],9)
        self.run_once(respond)
        self.assertEqual(len(probes),3)

    def test_sampling(self):
        chart = diagnosis.tree('coverage')
        diagnosis.add(chart,'First nested level','H1')
        self.assertNotIn('H1',diagnosis.chances(chart))
        self.assertAlmostEqual(sum(diagnosis.chances(chart).values()),1)
        self.assertIn(diagnosis.pick(chart,random.Random(3)),diagnosis.chances(chart))
        self.assertIsNone(diagnosis.add(chart,'The hypothesis is missing'))

    def test_skill_handoff(self):
        self.pages = [BeautifulSoup('<body><p>Private</p></body>','html.parser').body]
        self.expected = [(0,'Private','Private')]
        steps = iter([dict(tool='skill',argument='planning'),
                      dict(tool='add_leaf',argument='H1 Missing terminal flush',drop='E1'),
                      dict(tool='plan',leaf='H4',prediction='Recover tail')])
        prompts = []
        def reply(model,prompt,*args,schema=None,**kwargs):
            self.assertNotIn('Private',prompt)
            prompts.append(prompt)
            if not schema:
                return 'def extract(pages): return []',dict(prompt_eval_count=120)
            if 'leaf' in schema['properties']:
                return json.dumps(next(steps)),dict(prompt_eval_count=80)
            return '{}',{}
        row = self.run_once(reply,'--solve','15','--test-alpha','0','--plan-requests','2')
        c = row['solve']
        self.assertIn('Pólya blind parser',prompts[1])
        self.assertNotIn('E1 skill',prompts[2])
        self.assertIn('Missing terminal flush',prompts[2])
        self.assertEqual(c['budget']['input_tokens'],360)
        self.assertEqual(c['budget']['retained'],['E2'])
        self.assertEqual(sum(v['tries'] for v in c['charts']['coverage']['nodes'].values()),1)
        self.assertEqual(c['endpoints']['first'],'missing key')
        self.assertEqual(c['target'],'first')
        steps = iter([dict(tool='plan',leaf='H4')])
        next_row = self.run_once(reply,'--evidence-budget','0')
        self.assertEqual(next_row['solve']['target'],'last')
        self.assertEqual(next_row['solve']['requests'],[])

    def test_recovery_and_replay(self):
        import recovery
        self.pages = [BeautifulSoup('<body><p>Private</p></body>','html.parser').body]
        self.expected = [(0,'Private','Private')]
        def broken(*args,**kw):
            return ('{}',{}) if kw.get('schema') else ('def extract(',dict(done_reason='length'))
        first = self.run_once(broken,'--solve','15')
        self.assertTrue(first['solve']['pipeline']['repair'])
        self.assertFalse(any(x['tries'] for x in first['solve']['charts']['coverage']['nodes'].values()))
        code = '```python\nfrom bs4 import BeautifulSoup, Tag\nimport re\ndef extract(pages): return [(0,pages[0].text,pages[0].text)]'
        (self.study/'1.code.txt').write_text(code)
        r = self.run_once(AssertionError('no model'), '--replay-rejected')
        self.assertTrue(r['passed'])
        self.assertEqual(r['solve']['replay_of'],1)
        self.assertEqual(list(recovery.rejected(self.study)),[])
        self.assertTrue(recovery.normalize('import os\ndef extract(pages): return []')[1])
        self.assertTrue(recovery.normalize('import re as other\ndef extract(pages): return []')[1])

    def test_growth(self):
        c = diagnosis.tree('coverage')
        diagnosis.track(c,'H1',1,False,'')
        self.assertFalse(diagnosis.growth_ready(c))
        diagnosis.track(c,'H2',2,False,'')
        self.assertTrue(diagnosis.growth_ready(c))

    def test_live_runtime_fix(self):
        self.pages = [BeautifulSoup('<body><p>Private</p></body>','html.parser').body]
        self.expected = [(0,'Private','Private')]
        def reply(model,prompt,*args,schema=None,**kw):
            self.assertNotIn('Private',prompt)
            if not schema:
                self.assertIn('BeautifulSoup parser checks',prompt)
                return 'def extract(pages):\n    rows=[(0,pages[0].text,pages[0].text)]\n    return wrong',{}
            if 'choice' in schema['properties']:
                return json.dumps(dict(choice='return rows')),dict(eval_count=23)
            return '{}',{}
        r=self.run_once(reply,'--solve','15')
        self.assertTrue(r['passed'])
        self.assertEqual(r['solve']['pipeline']['repair_tokens'],23)
        self.assertEqual(r['solve']['runtime'][0]['defect'],'NameError')
        chart=json.loads((self.study/'issues/index.json').read_text())['charts']['Harness']['Implementation']
        self.assertEqual(chart['nodes']['H2']['gains'],1)

    def test_ast_handoff(self):
        self.pages = [BeautifulSoup('<body><p><b>Alpha</b> First</p></body>','html.parser').body]
        self.expected = [(0,'Alpha','First')]
        def broken(*args,**kwargs):
            return ('{}',{}) if kwargs.get('schema') else ('def extract(pages):\n    return None',{})
        with patch.object(structural,'alternatives',return_value=[]):
            original=self.run_once(broken,'--solve','15')
        self.assertEqual(original['error'],'TypeError')
        (self.study/'1.code.txt').write_text('def extract(pages):\n    rows=[]')
        (self.study/'issues/typeerror-regressions.json').write_text(json.dumps([
            dict(source=1,fixture='basic',defect='Missing iterable return',valid=False,patched=False)]))
        (self.study/'issues/ast-nine.json').write_text(json.dumps([
            dict(source=1,prior=99,choice='finish mixed groups',tokens=42,rows=1,valid=True)]))
        replay=self.run_once(AssertionError('no additional model call'),'--replay-ast')
        self.assertTrue(replay['passed'])
        self.assertTrue(replay['solve']['ast_trial'])
        index=json.loads((self.study/'issues/index.json').read_text())
        self.assertEqual(index['comparison'][0]['live']['exact'],1)
        self.assertTrue((self.study/'issues/BS-proper-usage-fishbone.md').exists())

    def test_mock_then_coder_retry(self):
        self.pages = [BeautifulSoup('<body><dl><dt>Private</dt><dd>Safe</dd></dl></body>','html.parser').body]
        self.expected = [(0,'Private','Safe')]
        prompts=[]
        def answer(model,prompt,*args,schema=None,**kw):
            self.assertNotIn('Private',prompt)
            if schema:
                if 'leaf' in schema['properties']:
                    return json.dumps(dict(tool='plan',leaf='H1',layout='term',api='siblings',argument='Pair dt and dd')),{}
                return '{}',{}
            prompts.append(prompt)
            self.assertIn('```python\ndef test_contract',prompt)
            if len(prompts)==1:
                return 'def extract(pages): return []',{}
            self.assertIn('but returned []',prompt)
            return 'def extract(pages): return [(i,p.dt.text,p.dd.text) for i,p in enumerate(pages) if p.dt]',{}
        with patch.object(structural,'alternatives',return_value=[]):
            row=self.run_once(answer,'--solve','15')
        self.assertTrue(row['passed'])
        self.assertEqual(len(prompts),2)
        self.assertTrue(row['solve']['pipeline']['retry_scored'])
        self.assertEqual(row['solve']['tests'][0]['after'],'pass')
