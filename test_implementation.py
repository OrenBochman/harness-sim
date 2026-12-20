import json
import unittest
import diagnosis
import implementation as impl


class TestImplementation(unittest.TestCase):
    def test_private_diagnostic(self):
        code="def extract(pages):\n    raise TypeError(pages[0].get_text())"
        _,fault = impl.run(code,['<body>PRIVATE</body>'])
        self.assertNotIn('PRIVATE',json.dumps(fault))
        self.assertEqual((fault['line'],fault['function'],fault['error']),(2,'extract','TypeError'))

    def test_reference_failure_can_be_repaired(self):
        code = """def extract(pages):
    if pages[0].find('article'):
        return [(0, pages[0].children[0].name, 'definition')]
    return []"""
        fixed,rows,log=impl.check(code,['<body><article>Example</article></body>'],lambda _:False,None)
        self.assertIn('contents',fixed)
        self.assertEqual(rows,[[0,'article','definition']])
        self.assertEqual(log[0]['stage'],'reference')

    def test_missing_return_and_page(self):
        code="""def extract(pages):
    rows = []
    for page in pages:
        rows.append((page,'Word','Body'))"""
        fixed,rows,log=impl.check(code,[impl.BASIC],lambda _:False,None)
        self.assertEqual(rows,[[0,'Word','Body']])
        self.assertEqual([e['defect'] for e in log],[impl.NONE,impl.TAG])
        self.assertIsNone(impl.patch('def extract(pages):\n    rows = []',impl.NONE))

    def test_specialist_budget_and_fix(self):
        code="def extract(pages):\n    return bad"
        calls=[]
        def specialist(src,fault):
            calls.append(fault)
            return impl.apply_edit(src,dict(old='return bad',new="return [(0, 'A', 'B')]"))
        fixed,rows,log=impl.check(code,[impl.BASIC],lambda _:False,specialist)
        self.assertEqual(len(calls),1)
        self.assertEqual(rows,[[0,'A','B']])
        self.assertEqual(log[0]['method'],'specialist')
        self.assertIsNone(impl.apply_edit(code,dict(old='missing',new='x')))
        self.assertIsNone(impl.apply_edit(code,dict(old='return bad',new='return (')))
        _,problem,log=impl.check(code,[impl.BASIC],lambda _:False,lambda *_:code+' # still bad')
        self.assertEqual(problem,'NameError')
        self.assertEqual(len(log),2)

    def test_global_aggregation(self):
        chart=diagnosis.tree('Implementation')
        for i in [1,2]:
            impl.record(chart,i,'B'+str(i),impl.CHILD,i==2,'AST')
        self.assertEqual(len(chart['nodes']),2)
        node=chart['nodes']['H2']
        self.assertEqual((node['tries'],node['gains'],node['sources']),(2,1,['B1','B2']))
