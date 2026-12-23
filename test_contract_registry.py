import unittest

from harness.contracts import CONTRACTS, get_contract
from baml_contracts import parse_json_response


class ContractRegistryTests(unittest.TestCase):
    def test_active_roles_have_named_contracts(self):
        self.assertEqual(set(CONTRACTS), {"edit", "plan", "test_spec", "review",
                                          "fishbone_update", "sim_request"})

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
