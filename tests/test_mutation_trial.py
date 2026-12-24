import ast
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

import dashboard
import experiment
import mutation_trial as mt
from meta_memory import records

CODE = """def label(p):
    return p.b.get_text()

def extract(pages):
    result = []
    for i, page in enumerate(pages):
        for p in page.find_all('p'):
            if not p.b:
                continue
            result.append((i, label(p), p.i.get_text()))
    return result"""
HTML = '<body><p>index</p><p><b>Secret</b><i>Private</i></p></body>'


class TestMutations(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        study = self.root/'study'
        study.mkdir()
        self.study = study
        for link in ['latest','meta-latest']:
            (self.root/link).symlink_to('study')
        (study/'run.json').write_text(json.dumps(dict(meta=True,sources={'10':'pin1','14':'pin2'})))
        (study/'progress.json').write_text(json.dumps(dict(winners={'10':dict(id=7),'14':dict(replay='previous')})))
        (study/'7.code.txt').write_text(CODE)
        (study/'replay-14.txt').write_text(CODE)
        self.pages = ([BeautifulSoup(HTML,'html.parser').body],[(0,'Secret','Private')])
        for context in [patch.object(dashboard,'ROOT',self.root),
                        patch.object(mt.meta.sim,'generate',side_effect=AssertionError('model called'))]:
            context.start()
            self.addCleanup(context.stop)
        self.folder = self.root/'mutations'/'latest'

    def launch(self,*args):
        with patch('sys.argv',['experiment','mutate',*args]):
            return experiment.main()

    def test_two_winners_real_worker_and_no_production_writes(self):
        original = {p:p.read_bytes() for p in self.study.iterdir()}
        with patch.object(mt.meta,'load_book',return_value=self.pages) as load:
            self.assertEqual(self.launch(),0)
        self.assertEqual([c.args for c in load.call_args_list],[(10,'pin1'),(14,'pin2')])
        self.assertEqual(original,{p:p.read_bytes() for p in self.study.iterdir()})
        self.assertEqual((self.root/'latest').resolve(),self.study)
        s = dashboard.mutation_snapshot(self.study)
        self.assertEqual(s['status'],'Complete')
        self.assertEqual(len(s['rows']),s['total'])
        self.assertEqual(set(s['baseline']),{'10','14'})
        self.assertTrue(any(r.get('error')=='AttributeError' for r in s['rows']))
        self.assertTrue(any(r.get('delta',{}).get('exact_entries')==-1 for r in s['rows']))
        self.assertTrue(all('delta' not in r for r in s['rows'] if 'error' in r))
        self.assertNotIn('Private',json.dumps(s))
        self.assertNotIn('Secret',json.dumps(s))
        self.assertNotIn('pin1',json.dumps(s))
        self.assertIsNone(dashboard.mutation_snapshot(self.root/'other'))

    def test_resume_keeps_winner_and_skips_completed_edits(self):
        original = mt.measure
        calls = []
        def interrupted(code,task):
            calls.append(code)
            if len(calls)==3:
                raise KeyboardInterrupt
            return original(code,task)
        with patch.object(mt.meta,'load_book',return_value=self.pages):
            with patch.object(mt,'measure',side_effect=interrupted):
                self.launch('--books','14','--limit','2')
            self.assertEqual(dashboard.mutation_snapshot(self.study)['status'],'Paused')
            (self.study/'replay-14.txt').write_text('new')
            with patch.object(mt,'measure',wraps=original) as measured:
                self.launch('--resume')
                self.assertEqual(measured.call_count,2)
        rows = list(records(self.folder/'results.jsonl'))
        self.assertEqual(len({r['key'] for r in rows}),2)

    def test_bad_baseline_does_not_score_mutants(self):
        with patch.object(mt.meta,'load_book',return_value=(self.pages[0],[(0,'Wrong','Wrong')])):
            with self.assertRaisesRegex(ValueError,'no longer passes'):
                mt.run(type('Args',(),dict(books='10',limit=1,resume=False)))
        self.assertFalse(dashboard.mutation_snapshot(self.study)['rows'])

    def test_plan_is_unique_and_repeatable(self):
        plan = mt.plan(CODE)
        self.assertEqual(plan,mt.plan(CODE))
        self.assertEqual(len({r['key'] for r in plan}),len(plan))
        for r in plan:
            self.assertNotEqual(r['key'],mt.meta.sim.fingerprint(CODE))
            ast.parse(r['code'])
            self.assertIn(r['helper'],('label','extract'))

    def test_singleton_selector_in_combined_search(self):
        code = """def blocks(page):
    base = ['p','li']
    unrelated = ['tr']
    extra = ['tr']
    return page.find_all(base + extra)

def extract(pages):
    rows = []
    for t in blocks(pages[0]):
        if t.name == 'p':
            rows.append([0,t.b.text,t.i.text])
        else:
            rows[-1][2] += t.text
    return rows"""
        mutant, = [m for m in mt.plan(code) if m['op']=='omit selector tr']
        legacy = mt.plan(code,include_singletons=False)
        self.assertEqual(mt.pinned_plan(dict(code=code,keys=[m['key'] for m in legacy]),0),legacy)
        self.assertEqual(mutant['line'],4)
        self.assertIn('extra = []',mutant['code'])
        page = '<body>'+''.join(f'<p><b>K{i}</b><i>A</i></p><table><tr><td>B</td></tr></table>'
                                 for i in range(4))+'</body>'
        ref = [(0,f'K{i}','AB') for i in range(4)]
        task = [page],ref,mt.meta.sim.words(ref)
        self.assertTrue(mt.measure(code,task)['values']['passed'])
        result = mt.measure(mutant['code'],task)['values']
        self.assertEqual((result['precision'],result['recall'],result['exact_entries']),(1,1,0))

    def test_snapshot_eligibility(self):
        import repair_design
        with patch.object(mt.meta,'load_book',return_value=self.pages):
            self.launch('--books','10')
        def load():
            return repair_design.Design(self.study).prior_id
        self.assertTrue(load())
        path = self.folder/'snapshot.json'
        state = json.loads(path.read_text())
        for updates in [dict(status='Running'),dict(study='other'),dict(rows=state['rows'][:-1])]:
            path.write_text(json.dumps(dict(state,**updates)))
            self.assertFalse(load())
        path.write_text(json.dumps(state))
        (self.study/'7.code.txt').write_text('def extract(pages): return []')
        self.assertFalse(load())

    def test_incremental_refresh(self):
        with patch.object(mt.meta,'load_book',return_value=self.pages) as load:
            self.launch('--books','10')
            load.reset_mock()
            self.launch('--refresh')
            self.assertEqual([a.args for a in load.call_args_list],[(14,'pin2')])
            snap=json.loads((self.folder/'snapshot.json').read_text())
            self.assertEqual(snap['status'],'Complete')
            self.assertEqual(set(snap['baseline']),{'10','14'})
            self.assertTrue(all(('reused_from' in row)==(row['book']==10) for row in snap['rows']))
