from pathlib import Path
import socket
import threading
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
from types import SimpleNamespace
import ast
import dashboard
import repair_design as rd
import repair_operators as ops
import skill_session
import solve_mode
from tests.test_repair_operators import CODE


class HarnessTests(unittest.TestCase):
    def test_index_matches_original_per_parent(self):
        local=SimpleNamespace(old=CODE,functions={f.name:f for f in ast.parse(CODE).body})
        code=ops.suppress(local,'label',['body_style','minority_style'])
        page='<body><p class="h"><strong>A</strong> X</p><p class="d">Y</p><p class="d"><strong>B</strong> Z</p><p class="h"><strong>C</strong> Q</p></body>'
        rows,fault=rd.implementation.run(code,[page,'<body><p class="d"><strong>B</strong> Z</p></body>'],'list')
        self.assertIsNone(fault)
        self.assertEqual(rows,[[0,'A','X\n\nY\n\nB Z'],[0,'C','Q'],[1,'B','Z']])

    def test_stalled_design(self):
        self.assertIn('deterministic',skill_session.GUIDES['harness_solving'])
        d=rd.Design()
        local=SimpleNamespace(base=None,rows=[],html=[],expected=[])
        cached=dict(version=rd.VERSION,operators=ops.VERSION,defect='extras',trials=[dict(key='a',family='text',seconds=1)],extra_count=1,tags=[])
        pool={k:dict(key=k,family='text',name=k,code=k,evidence=1) for k in 'abcdef'}
        with patch.object(rd,'pool_for',return_value=pool),patch.object(rd.implementation,'preflight',
                return_value=dict(error='TypeError')) as check:
            for _ in range(2):
                cached,_=rd.experiment(local,[],lambda k:False,lambda _:None,d,23,42,cached,limit=1,stalled=True)
            self.assertEqual(check.call_count,3)
            self.assertEqual(cached['remaining'],2)
            cached,_=rd.experiment(local,[],lambda k:False,lambda _:None,d,23,42,cached,limit=1,stalled=2)
            self.assertEqual(check.call_count,5)
            self.assertEqual(cached['remaining'],0)
            self.assertEqual(len({t['key'] for t in cached['trials']}),6)

    def test_inventor_avoids_repeated_pairs(self):
        rule=dict(first='minority_style',second='body_style',marker='span',combine='and')
        pairs=ops.fresh_pairs(ops.FIELDS,dict(recipes=[rule]))
        self.assertEqual(len(pairs),44)
        self.assertNotIn(('body_style','minority_style'),pairs)
        self.assertNotIn(('minority_style','body_style'),pairs)

    def test_load_amortization(self):
        with TemporaryDirectory() as tmp:
            s=solve_mode.Solver(SimpleNamespace(folder=Path(tmp),config={}))
            self.assertEqual(s.block_size('large'),4)
            s.model_calls['large']=1
            s.load_cost['large']=84
            s.working_cost['large']=150
            self.assertEqual(s.block_size('large'),6)
            s.working_cost['large']=1
            self.assertEqual(s.block_size('large'),12)

    def test_cancel_poll(self):
        with dashboard.listen(0) as server,patch.object(server,'handle_error') as error:
            port=server.server_port
            with patch.object(dashboard.Handler,'end_headers',side_effect=BrokenPipeError):
                thread=threading.Thread(target=server.handle_request)
                thread.start()
                with socket.create_connection(('127.0.0.1',port),timeout=2) as conn:
                    conn.sendall(f'GET / HTTP/1.0\r\nHost: localhost:{port}\r\n\r\n'.encode())
                    self.assertEqual(conn.recv(10),b'')
                thread.join(2)
            error.assert_not_called()
