import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import diagnosis as fish
import meta_trial
import repair_design
import warmup


class TestHierarchical(unittest.TestCase):
    def test_routing_splits_and_counts(self):
        chart=fish.tree('coverage')
        scan=dict(name='scan p',family='coverage',helper='blocks',evidence=1)
        page=dict(name='include pages',family='coverage',helper='accept_page',evidence=1)
        fish.track(chart,'H2',24,True,'accepted')
        fish.track(chart,'H1',23,False,'rejected')
        info,allowed=fish.route(chart,[scan,page],random.Random(1))
        self.assertAlmostEqual(sum(info['eligible'].values()),1)
        self.assertGreater(info['eligible']['H2'],info['eligible']['H1'])
        self.assertEqual(allowed,[scan] if info['leaf']=='H1' else [page])
        self.assertIn('1/1',fish.mermaid(chart))
        self.assertNotIn('%',fish.mermaid(chart,True))
        child=fish.add(chart,'Nested containers','H1')
        self.assertEqual(fish.eligible(chart,scan),[child])
        chart['nodes']['H2']['closed']=True
        self.assertIsNone(fish.route(chart,[page],random.Random(1)))

    def test_conditional_credit(self):
        design=repair_design.Design()
        rows=[dict(family='boundary',seconds=1,key=str(i),name='inline',useful=i<4,
                   route=dict(issue='definitions',leaf='H1' if i<4 else 'H2')) for i in range(8)]
        lab=dict(version=repair_design.VERSION,defect='text',trials=rows)
        for _ in range(2):
            design.observe(6,9146,lab)
        pool=[dict(family=f,evidence=1) for f in ('text','boundary')]
        for leaf,family in [('H1','boundary'),('H2','text')]:
            context=(6,'definitions',leaf)
            self.assertEqual(design.choose('text',pool,context)[0]['family'],family)
            self.assertAlmostEqual(sum(design.posterior('text','boundary',context)),6)
        self.assertEqual(len(design.observed),8)
        arms=[dict(family='boundary',name=k,evidence=1) for k in ['inline','untried']]
        self.assertEqual(design.choose('text',arms,(6,'definitions','H1'))[0],arms[0])
        self.assertEqual(design.choose('text',arms,(6,'definitions','H2'))[0],arms[1])
        self.assertEqual(design.posterior('text','boundary',(7,'definitions','H1')),(1,1))

    def test_warmup_checkpoint_and_costs(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            c=warmup.Calibration(folder)
            gen=Mock(side_effect=[(json.dumps({'answer':a}),dict(prompt_eval_count=30,
                     eval_count=4,load_duration=3e9 if i==0 else 0)) for i,(_,a) in enumerate(warmup.PROBES)])
            with self.assertRaises(KeyboardInterrupt):
                c.run('m',gen,meta_trial.save,lambda _:None,lambda:gen.call_count==1)
            c=warmup.Calibration(folder)
            for _ in range(2):
                c.run('m',gen,meta_trial.save,lambda _:None,lambda:False)
            self.assertEqual(gen.call_count,3)
            f=c.forecast('m')
            self.assertEqual((f['passed'],f['attempts'],f['switch']),(3,0,3))
            for m in ('other','m','other'):
                c.observe(dict(model=m,calls=1,solve=dict(exact_gain=0),seconds=22,load_seconds=2,
                          prompt_eval_count=100,eval_count=15))
            f=c.forecast('m')
            self.assertEqual((f['input'],f['output'],f['seconds'],f['switch'],f['pair_samples']),(100,15,20,2,1))
