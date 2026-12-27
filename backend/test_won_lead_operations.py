"""Won leads wait for Operations until the Won screen is saved."""
import json
import unittest
from types import SimpleNamespace

import server  # noqa: F401  # operations imports server, and server mounts operations
from operations import lead_ready_for_operation, won_lead_for_operations


def _lead(**kwargs):
    payload = kwargs.pop('payload', None)
    base = {
        'id': 'lead-1',
        'status': 'Won',
        'workflow_stage': 'closed_won',
        'workflow_payload': json.dumps(payload or {}),
        'company': 'Acme',
        'contact_name': 'Riya',
        'phone': '999',
        'value': 1000,
        'brief_of_enquiry': 'Flow meter',
        'sub_category': 'Carry and Order',
        'category': 'Product',
        'assigned_to_name': 'Asha',
        'assigned_to_employee_id': 'E1',
        'updated_at': None,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


class WonLeadOperationsTests(unittest.TestCase):
    def test_client_agreed_but_won_screen_not_saved_stays_off_operations(self):
        lead = _lead(payload={'pipeline_terminal_confirmed': False})
        self.assertFalse(lead_ready_for_operation(lead))

    def test_parsed_workflow_payload_dict_is_ready(self):
        lead = _lead()
        lead.workflow_payload = {'pipeline_terminal_confirmed': True}
        self.assertTrue(lead_ready_for_operation(lead))

    def test_saved_won_screen_is_ready_for_operations(self):
        lead = _lead(payload={
            'pipeline_terminal_confirmed': True,
            'closed_won': {'order_value': '25000', 'po_number': 'PO-9'},
        })
        self.assertTrue(lead_ready_for_operation(lead))
        row = won_lead_for_operations(lead)
        self.assertEqual(row['po_number'], 'PO-9')
        self.assertEqual(row['value'], 25000)
        self.assertEqual(row['suggested_type'], 'Carry & Sell')

    def test_direct_won_status_without_carry_order_screen_is_ready(self):
        lead = _lead(workflow_stage=None, payload={})
        self.assertTrue(lead_ready_for_operation(lead))

    def test_open_lead_is_not_ready(self):
        lead = _lead(status='Negotiation', workflow_stage='follow_up')
        self.assertFalse(lead_ready_for_operation(lead))


if __name__ == '__main__':
    unittest.main()
