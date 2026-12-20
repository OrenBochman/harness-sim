from pathlib import Path
import tempfile
import unittest

import code_value
import learning


class TestCodeValue(unittest.TestCase):
    def test_time_order_and_line_conservation(self):
        source = ("def normalize(text):\n"
                  "    text = text.strip()\n"
                  "    return text.strip()")
        x = learning.vector(learning.ast_features(source))
        replay = code_value.Replay()
        records = {}
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            for i,target in enumerate([1.,-.5,.25],1):
                row = dict(id=i, book=1, helper='normalize',edit_features=x,
                           value_target=target,base_id=0)
                records[i] = row
                row['value'] = replay.observe(row)
                (folder/f'{i}.code.txt').write_text(source)
            self.assertEqual(records[1]['value']['predicted'],0)
            self.assertAlmostEqual(records[2]['value']['predicted'],.15)
            self.assertAlmostEqual(records[2]['value']['after'],.0525)
            records[1]['passed'] = True
            self.assertEqual(replay.detail(folder,records,{},None)['id'],3)
            self.assertEqual(replay.detail(folder,records,{},1)['id'],1)
            d = replay.detail(folder,records,{},2)
            for i,expected in enumerate([.15,d['current']]):
                self.assertAlmostEqual(sum(row[i+1] for row in d['lines']),expected)
                self.assertAlmostEqual(sum(row[i+1] for row in d['features']),expected)
                self.assertAlmostEqual(sum(pair[i] for pair in d['groups'].values()),expected)
            self.assertEqual(len(d['lines']),3)
            self.assertTrue(all(line[1]>0 for line in d['lines']))
            self.assertNotEqual(d['current'],records[2]['value']['after'])
            (folder/'2.code.txt').write_text('def normalize(text): return "unrelated"')
            self.assertEqual(replay.detail(folder,records,{},2)['lines'],[])

    def test_measured_components_and_early_rejection(self):
        row = dict(precision=.8,recall=.6,definition_f1=.4,exact_f1=.2,passed=False)
        weights = [.15,.15,.30,.35,.05]
        self.assertAlmostEqual(sum(a*b for a,b in zip(weights,code_value.components(row))),
                               learning.quality(row))
        self.assertIsNone(code_value.components(dict(row,reject_stage='contract')))
        self.assertIsNone(code_value.Replay().observe(dict(edit_features={})))
