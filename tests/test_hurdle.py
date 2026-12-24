import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import code_value
import hurdle
import mutation_tests as mt
import refactor14


class HurdleTests(unittest.TestCase):
    def test_censoring_and_direction(self):
        h = hurdle.Hurdle()
        row = dict(helper='blocks',cause='missing',model='q',mutation='draft',
                   seconds=2,parent_score=.5,quality=0,edit_features={'x':1},value_target=-1)
        bad = dict(row,reject_stage='contract')
        self.assertIsNone(hurdle.delta(bad))
        self.assertIsNone(code_value.Replay().observe(bad))
        for score in (.6,.5,.4):
            h.observe(dict(row,quality=score))
        h.observe(bad)
        g = h.groups[()]
        self.assertEqual([g[k] for k in ('attempts','rejected','wins','ties','losses')],[4,1,1,1,1])
        p = h.forecast('blocks','missing','q','draft')
        self.assertAlmostEqual(p['p_gain']+p['p_tie']+p['p_loss'],1)
        self.assertAlmostEqual(p['signed_if_scored'],0)
        self.assertGreater(p['retained'],0)
        self.assertLess(p['pessimistic_per_second'],p['retained']/p['seconds'])
        self.assertEqual(p,h.forecast('blocks','missing','q','draft'))

    def test_no_effect_update_on_reject(self):
        h = hurdle.Hurdle()
        for _ in range(20):
            h.observe(dict(helper='blocks',cause='missing',model='q',mutation='draft',
                           seconds=2,reject_stage='hash'))
        f = h.forecast('blocks','missing')
        self.assertLess(f['q'],.1)
        self.assertAlmostEqual(f['p_gain'],1/3)
        self.assertEqual(f['mean_loss'],.02)

    def test_kg_and_input(self):
        self.assertAlmostEqual(mt.kg(0,0,.5),1/12)
        self.assertAlmostEqual(mt.kg(0,0,.9),0)
        self.assertLess(mt.kg(5,10,.5),mt.kg(0,0,.5))
        self.assertEqual(mt.pages_from(json.dumps(mt.SEED)),mt.SEED)
        self.assertEqual(mt.pages_from(json.dumps(dict(pages=[' <p>α</p> ']))),
                         ['<body><p>α</p></body>'])
        for bad in ('print(1)','{}','[]',json.dumps(mt.SEED*4),'["oops"]'):
            self.assertIsNone(mt.pages_from(bad))

    def test_evidence_labels(self):
        for outputs,status,value in [([[],[]],'survived',0),
                                     ([[],[1]],'characterization',1),
                                     ([[],[1],[]],'oracle kill',1),
                                     ([[1],[],[]],'winner regression',1),
                                     ([[],[1],[2]],'both disagree',1),
                                     (['worker failure',[]],'worker unavailable',None)]:
            with patch.object(mt.worker,'execute',side_effect=outputs):
                self.assertEqual(mt.evaluate('a','b',mt.SEED,'o' if len(outputs)==3 else None)[:2],
                                 (status,value))

    def test_seed_resume_and_oracle_scope(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/'mutations'/'one'
            folder.mkdir(parents=True)
            (folder.parent/'latest').symlink_to('one')
            (folder/'manifest.json').write_text('{"study":"study"}')
            seed = dict(book=14,key='k',helper='accept_entry',op='NotEq → Eq',code='bad')
            other = dict(book=14,key='b',helper='blocks',op='skip',code='other',line=2,line_text='text')
            args = SimpleNamespace(attempts=1,model='qwen')
            pages = ['<body><p>Test</p></body>']*3
            with patch.object(mt.dashboard,'ROOT',root), \
                 patch.object(mt,'load',return_value=({14:'good'},{14:'oracle'},[seed,other])), \
                 patch.object(mt.sim,'generate',return_value=(json.dumps(pages),{'eval_count':21})) as generate, \
                 patch.object(mt.worker,'execute',side_effect=[[1],[],[],[],[1],[]]) as run:
                mt.run(args)
                mt.run(args)
                self.assertEqual(run.call_count,6)
                args.replay = True
                run.side_effect = [[1],[],[],[],[1],[]]
                self.assertEqual(mt.run(args),0)
                self.assertEqual(generate.call_count,1)
                self.assertEqual(generate.call_args.kwargs['schema'],mt.SCHEMA)
            rows = list(mt.records(folder/'testgen.jsonl'))
            self.assertEqual([r['engineering_gain'] for r in rows],[0,0])
            self.assertEqual(rows[1]['cost']['generated_tokens'],21)
            self.assertEqual(len(mt.regressions(root/'study','oracle')),2)
            self.assertEqual(len(mt.regressions(root/'study','other')),1)

    def test_duplicate_contract(self):
        self.assertIn("accept_entry('B','old',tags,seen) is False",refactor14.CHECKS['accept_entry'])

    def test_diagnostic_gain_without_engineering_gain(self):
        sensitivity = mt.mutations.Sensitivity({14:[dict(helper='a'),dict(helper='b')]})
        row = dict(book=14,helper='b',delta=dict(precision=0,recall=0,definition_f1=0,exact_f1=-1))
        self.assertAlmostEqual(sensitivity.observe(row),1/12)
        self.assertEqual(sensitivity.observe(row),0)
        self.assertIsNone(sensitivity.observe(dict(error='IndexError')))

    def test_adaptive_replay_reject(self):
        from tests.test_learning import TestStudy
        study = TestStudy()
        study.setUp()
        self.addCleanup(study.doCleanups)
        with patch.object(mt.worker,'execute',return_value=[]):
            one = study.run_one(None)
            self.assertEqual(one.last['reject_stage'],'hash')
            self.assertIsNone(one.last['value_target'])
            self.assertIn('q',one.last['hurdle'])
            self.assertEqual(one.last['engineering_gain'],0)
            study.config['hurdle'] = 'route'
            two = study.run_one(None)
            self.assertEqual(two.summary()['learning']['hurdle']['rejected'],2)
            self.assertIn(two.last['hurdle_arm'],('control','route'))
