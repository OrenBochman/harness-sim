import unittest

import plan_contract as pc
import implementation as impl


class TestContract(unittest.TestCase):
    def test_all_layouts_and_api(self):
        for index,layout in enumerate(['rows',*pc.LAYOUTS]):
            plan=dict(layout=layout,api=list(pc.API)[index%len(pc.API)])
            cases,_=pc.prepare(plan,[],'test','')
            self.assertIsNone(impl.preflight(pc.mock(layout),cases))
            self.assertIn('assert isinstance(rows, list)',pc.block(cases[0]))

    def test_reject_bad_oracle(self):
        raw=dict(pages=['<body><h2>Test Page</h2><p>Sample</p></body>'],expected=[[0,'Test','Test']])
        cases,rejected=pc.prepare(dict(layout='heading'),[raw],'title','')
        self.assertEqual(rejected,1)
        self.assertEqual(cases[0]['expected'],[[0,'Elm','Tall tree']])
        broken='def extract(pages): return []'
        self.assertEqual(impl.preflight(broken,cases)['defect'],'fixture mismatch')
        self.assertIn('returned []',pc.mismatch(broken,cases))

    def test_diversity(self):
        code="def extract(pages):\n    out=[]\n    return out"
        layouts=dict(trees=[],aligned=[dict(css='dl > dt'),dict(css='p > b')])
        pool=pc.alternatives(code,layouts,lambda _:False)
        self.assertTrue(0<len(pool)<=3)
        self.assertTrue(any(pc.behavior(p['code']) for p in pool))
        self.assertFalse(pc.alternatives(code,layouts,lambda _:True))
