import json
import unittest
from unittest.mock import patch
import ddpp


class TestTokenSearch(unittest.TestCase):
    def test_duplicate_beams_have_zero_residual(self):
        seq = (0,1)
        result = ddpp.pick_dpp([(seq,0),(seq,0),((1,1),-1)],3)
        self.assertEqual([s for s,_ in result],[seq,(1,1)])

    def test_budget_and_repeatability(self):
        for arm in ddpp.ARMS:
            with self.subTest(arm=arm):
                def trial():
                    result = list(ddpp.run(arm,13,ddpp.Distribution(),7))
                    for r in result:
                        del r['seconds']
                        self.assertEqual(r['attempts'],7)
                        self.assertLessEqual(r['distinct'],7)
                        self.assertEqual(len(r['best']),len(ddpp.CHECKS))
                    return result
                self.assertEqual(trial(),trial())

    def test_local_next_token_cache(self):
        with patch.object(ddpp,'build_opener') as build:
            stream = build.return_value.open.return_value.__enter__.return_value
            top = [dict(token=k,logprob=-1.) for k in ('0',' 1','x')]
            stream.read.return_value = json.dumps(dict(logprobs=[dict(top_logprobs=top)]))
            dist = ddpp.Distribution('local')
            self.assertEqual(dist(()),{0:.5,1:.5})
            dist(())
            self.assertEqual(dist.calls,1)
