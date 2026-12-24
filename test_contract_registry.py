import unittest

from harness.contracts import CONTRACTS, get_contract, planner_contract, test_spec_contract, validate
from baml_contracts import parse_json_response


class ContractRegistryTests(unittest.TestCase):
    def test_active_roles_have_named_contracts(self):
        self.assertEqual(set(CONTRACTS), {"edit", "plan", "test_spec", "review",
                                          "fishbone_update", "sim_request", "harness_update"})

    def test_plan_contract_rejects_missing_boundary_fields(self):
        with self.assertRaises(ValueError):
            parse_json_response('{"diagnosis":"x"}', get_contract("plan"))

    def test_contracts_are_strict_about_extra_fields(self):
        with self.assertRaises(ValueError):
            parse_json_response('{"name":"x","fixture":"y","expected":"z","extra":"bad"}',
                                get_contract("test_spec"))

    def test_reviewer_contract_matches_role_fields(self):
        value = '{"conclusion":"failed","fix":"change boundary","action":"keep",' \
                '"alternative":"probe sibling","complaint":"missing evidence"}'
        parsed = parse_json_response(value, get_contract("review"))
        self.assertEqual(parsed["action"], "keep")

    def test_planner_contract_restricts_current_tools(self):
        contract = planner_contract(["sim_search", "plan"], ["rows"], ["select"])
        value = '{"tool":"sim_search","argument":"issue=x","leaf":"H1",' \
                '"drop":"","complaint":"","prediction":"x","layout":"rows",' \
                '"api":"select"}'
        self.assertEqual(parse_json_response(value, contract)["tool"], "sim_search")
        bad = value.replace('"tool":"sim_search"', '"tool":"bash"')
        with self.assertRaises(ValueError):
            parse_json_response(bad, contract)

    def test_nested_test_spec_contract_checks_rows(self):
        value = '{"pages":["<p>x</p>"],"rows":[{"page":0,"word":"x","text":"meaning"}]}'
        self.assertEqual(parse_json_response(value, test_spec_contract())["rows"][0]["page"], 0)
        bad = value.replace('"page":0', '"page":"zero"')
        with self.assertRaises(ValueError):
            parse_json_response(bad, test_spec_contract())

    def test_follow_up_artifacts_use_named_contracts(self):
        update = validate('fishbone_update', {
            'action': 'split', 'path': 'B5/H2', 'evidence': 'boundary probe'})
        request = validate('sim_request', {
            'kind': 'harness_gap', 'request': 'add a DOM probe', 'priority': 'normal'})
        self.assertEqual(update['action'], 'split')
        self.assertEqual(request['kind'], 'harness_gap')
        with self.assertRaises(ValueError):
            validate('sim_request', {'kind': 'harness_gap', 'request': 'x', 'priority': 'urgent', 'extra': 1})

    def test_harness_update_requires_use_case_activation_and_replay(self):
        update = {
            'action': 'add_plugin', 'target': 'example', 'old': '', 'new': 'def run(): return 1',
            'reason': 'Addresses the recorded repeated failure.',
            'use_case': 'split a compound hypothesis',
            'activation_point': 'solver hypothesis review',
            'expected_effect': 'both parts reach the next stage',
            'replay_check': 'replay a synthetic compound hypothesis',
        }
        self.assertEqual(validate('harness_update', update)['activation_point'],
                         'solver hypothesis review')
        with self.assertRaises(ValueError):
            validate('harness_update', {key: value for key, value in update.items()
                                        if key != 'activation_point'})
