import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import sim_trial as sim


def failure(message=b'token repeat limit reached'):
    return HTTPError('local',500,'error',{},io.BytesIO(message))


class RepeatLimitTest(unittest.TestCase):
    @patch.object(sim,'sleep')
    @patch.object(sim.trial,'request')
    def test_repeat_resamples_without_waiting(self, request, sleep):
        request.side_effect = [failure(), ('ok',dict(eval_count=2))]
        answer, usage = sim.generate(sim.ORNITH,'test',42,.5)
        self.assertEqual(answer,'ok')
        self.assertEqual([call.args[1] for call in request.call_args_list],[42,43])
        self.assertEqual(usage['effective_seed'],43)
        self.assertEqual(usage['repeat_aborts'],1)
        sleep.assert_not_called()

    @patch.object(sim.trial,'request')
    def test_exhausted_repeats_are_a_failed_sample(self, request):
        request.side_effect = [failure() for _ in range(3)]
        answer, usage = sim.generate(sim.ORNITH,'test',42,.5)
        self.assertEqual(answer,'')
        self.assertEqual(usage['done_reason'],'repeat_limit')
        self.assertEqual(usage['repeat_aborts'],3)
        self.assertEqual(usage['effective_seed'],44)

    @patch.object(sim,'sleep')
    @patch.object(sim.trial,'request')
    def test_unrelated_500_still_reaches_service_recovery(self, request, sleep):
        request.side_effect = [failure(b'runner stopped') for _ in range(3)]
        with self.assertRaises(HTTPError):
            sim.generate(sim.ORNITH,'test',42,.5)
        self.assertEqual([call.args[1] for call in request.call_args_list],[42]*3)
