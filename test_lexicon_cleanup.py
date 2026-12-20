import unittest
from bs4 import BeautifulSoup
from lexicon_cleanup import CORE, clean_definition, damaged, repair


class TestCleanup(unittest.TestCase):
    def test_repeated_signals_required(self):
        self.assertFalse(damaged(['usual y'] * 50))
        self.assertFalse(damaged(['intel ectual', 'usual y']))
        self.assertTrue(damaged(['usual y wel  known'] * 12))

    def test_repair_before_whitespace_normalization(self):
        self.assertEqual(repair('Usual y general y wel  known.', CORE),
                         'Usually generally well known.')
        self.assertEqual(repair('social intel ectual', CORE), 'social intellectual')
        self.assertEqual(repair('the full moon, local law and real life', CORE),
                         'the full moon, local law and real life')

    def test_wrapped_line_and_blank(self):
        lead = 'An example of a continuous sentence spanning two lines'
        nodes = BeautifulSoup(f'<p>{lead}</p><p>especial y wel  known.</p>'
                              f'<p>{lead}</p><p></p><p>separate</p>', 'html.parser')
        self.assertEqual(clean_definition(nodes.select('p')),
                         f'{lead} especially well known.\n\n{lead}\n\nseparate')

    def test_short_and_bold_lines(self):
        nodes = BeautifulSoup('<p>Short</p><p>line</p><p>' + 'word ' * 15 +
                              '</p><p><b>heading</b></p>', 'html.parser')
        self.assertEqual(clean_definition(nodes.select('p')).count('\n\n'), 3)

    def test_portable_double_l_and_original(self):
        from corrections import apply_rules
        self.assertEqual(repair('Wil iams cal s', CORE), 'Williams calls')
        rows = [dict(definition='A long word', definition_original='A\n\nlong word')]
        apply_rules(rows, {'definition': {'long word': 'term'}}, str.casefold)
        self.assertEqual(rows[0]['definition_original'], 'A\n\nlong word')
