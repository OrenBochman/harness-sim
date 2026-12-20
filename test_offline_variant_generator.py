import unittest

import offline_variant_generator as generator


class Local:
    old = 'old'


class TestOfflineVariantGenerator(unittest.TestCase):
    def test_yields_variants_and_advances_counters(self):
        info = {}
        proposals = lambda local, state: iter([
            ('filter','accept_entry','deduplicate','code-a',2),
            ('filter','accept_entry','duplicate','old',2),
            ('text','extract','spacing','code-b',1),
        ])
        got=list(generator.generate(Local(),info,proposals))
        self.assertEqual([x[2] for x in got],['deduplicate','spacing'])
        self.assertEqual(info['offline_generator']['steps'],2)
        self.assertEqual(info['offline_generator']['skipped'],1)
        self.assertEqual(info['offline_generator']['emitted']['deduplicate|filter|accept_entry'],1)

