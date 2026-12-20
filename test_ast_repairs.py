import unittest
from unittest.mock import patch
import ast_repairs as lib
import implementation as impl
from soup_feedback import Feedback


class TestLibrary(unittest.TestCase):
    def test_list_vs_generator(self):
        code="def extract(pages):\n    yield (0,'x','y')"
        self.assertEqual(impl.run(code,[impl.BASIC],'list')[1]['error'],'TypeError')
        self.assertEqual(impl.run(code,[impl.BASIC],'generator')[0],[[0,'x','y']])
        self.assertIsNotNone(impl.run("def extract(pages): return []",[impl.BASIC],'generator')[1])

    def test_failed_fixture_never_runs_reference(self):
        case=dict(pages=[impl.BASIC],expected=[[0,'A','B']])
        with patch.object(impl,'run',wraps=impl.run) as run:
            _,err,events=impl.check('def extract(pages): return []',['REF'],lambda _:False,None,cases=[case])
            self.assertEqual(err,'fixture mismatch')
            self.assertTrue(all('REF' not in call.args[1] for call in run.call_args_list))
            self.assertEqual(case['after'],'fail')
            self.assertEqual(events[0]['stage'],'fixture')

    def test_preflight_retry(self):
        case=dict(pages=[impl.BASIC],expected=[[0,'A','B']])
        fixed="def extract(pages): return [(0,'A','B')]"
        _,rows,events=impl.check('def extract(pages): return []',[impl.LINKS],lambda _:False,
                                  lambda *_:fixed,cases=[case])
        self.assertEqual(case['after'],'pass')
        self.assertEqual(rows,case['expected'])
        self.assertEqual(events[0]['method'],'specialist')

    def test_rank_and_select(self):
        code='def extract(pages):\n    words=[]\n    for i,p in enumerate(pages): words.append((i,"A","B"))'
        candidates=lib.variants(code,impl.NONE)
        self.assertIn('return words',candidates)
        self.assertEqual(impl.run(candidates['return words'],[impl.BASIC])[0],[[0,'A','B']])
        opts,tests=lib.screen('def extract(pages):\n    rows=[]',impl.NONE)
        self.assertEqual(lib.choose(opts,tests,lambda prompt,names:'finish mixed groups',''), 'finish mixed groups')
        self.assertEqual(len(next(x['matched'] for x in tests if x['name']=='finish mixed groups')),5)

    def test_feedback(self):
        f=Feedback()
        r=dict(model='m',policy='deep coder',error='TypeError',id=1,solve=dict(runtime=[dict(defect=impl.CHILD)]))
        f.observe(r)
        self.assertIsNone(f.suggest('m',90))
        self.assertEqual(f.suggest('m',400)['level'],'example')
        f.observe(r)
        self.assertEqual(f.suggest('m',90)['level'],'label')
        self.assertIsNone(f.suggest('other',400))
        self.assertIn('contents',f.query('m','H2'))
        self.assertIn('ishikawa-beta',f.markdown())

    def test_fixture_repair_menu(self):
        code="def extract(pages):\n    rows=[(0,'A','A: Body')]\n    return rows"
        choices,_=lib.screen(code,'fixture mismatch',[dict(pages=[impl.BASIC],expected=[[0,'A','Body']])])
        self.assertEqual(list(choices),['trim leading label'])
        wrapped=lib.variants("def extract(pages): yield (0,'a','b')",'Expected list')
        self.assertIsNone(impl.preflight(wrapped['materialize iterator'],[]))
