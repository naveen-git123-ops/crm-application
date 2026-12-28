"""Stock check matches lead PO lines to stock by id or exact name."""
import json
import unittest
from types import SimpleNamespace

import server  # noqa: F401
from operations import apply_stock_match, lead_po_lines, line_result, match_stock_item, stock_check_summary


CATALOG = [
    {'id': 's1', 'name': 'Flow Meter', 'alias': 'FM', 'item_code': 'FM-1', 'sku': '', 'quantity': 4},
    {'id': 's2', 'name': 'Pump', 'alias': '', 'item_code': 'P-1', 'sku': '', 'quantity': 1},
]


class StockCheckTests(unittest.TestCase):
    def test_lead_lines_come_from_stock_and_purchase_rows(self):
        lead = SimpleNamespace(
            brief_of_enquiry='Something else',
            vendor_name='',
            workflow_payload=json.dumps({
                'material_product': {
                    'stock_items': [{'id': 'a', 'item_name': 'Flow Meter', 'quantity': '2', 'uom': 'Nos', 'stock_item_id': 's1'}],
                    'purchase_items': [{'id': 'b', 'item_name': 'Valve', 'quantity': 3, 'uom': 'Nos', 'vendor_name': 'Vendor A', 'delivery_date': '2026-12-20'}],
                },
            }),
        )
        lines = lead_po_lines(lead)
        self.assertEqual([line['product_name'] for line in lines], ['Flow Meter', 'Valve'])
        self.assertEqual(lines[0]['quantity'], 2)
        self.assertEqual(lines[1]['vendor_name'], 'Vendor A')

    def test_enquiry_is_used_when_the_lead_has_no_product_rows(self):
        lead = SimpleNamespace(brief_of_enquiry='RO plant', vendor_name='Vendor B', workflow_payload='{}')
        lines = lead_po_lines(lead)
        self.assertEqual(lines[0]['product_name'], 'RO plant')
        self.assertEqual(lines[0]['quantity'], 1)

    def test_match_prefers_the_linked_stock_id_then_the_exact_name(self):
        self.assertEqual(match_stock_item({'stock_item_id': 's2', 'product_name': 'Flow Meter'}, CATALOG)['id'], 's2')
        self.assertEqual(match_stock_item({'product_name': 'flow meter'}, CATALOG)['id'], 's1')
        self.assertIsNone(match_stock_item({'product_name': 'Unknown'}, CATALOG))

    def test_short_stock_and_manual_override(self):
        short = apply_stock_match({'product_name': 'Pump', 'quantity': 5}, CATALOG)
        self.assertEqual(short['result'], 'short')
        self.assertEqual(short['available_qty'], 1)
        manual = apply_stock_match({'product_name': 'Pump', 'quantity': 5, 'manual_result': 'in_stock'}, CATALOG)
        self.assertEqual(line_result(manual), 'in_stock')
        self.assertEqual(stock_check_summary([short]), 'short')
        self.assertEqual(stock_check_summary([manual]), 'in_stock')


if __name__ == '__main__':
    unittest.main()
