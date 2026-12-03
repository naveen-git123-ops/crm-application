"""Replace stock from a Tally Stock Summary workbook.

Group rows in that export repeat the total of the rows nested under them.
Those headings become the stock group. The nested rows become the products.
A heading that itself holds the quantity, with blank rows under it, is kept
as the product so the quantity is not dropped.
"""
from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Optional
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

import inventory
from inventory import InventoryError
from inventory_calc import money, q


def parse_stock_summary(content: bytes) -> dict:
    if not content:
        raise InventoryError('Upload an Excel file')
    try:
        workbook = load_workbook(BytesIO(content), data_only=False, read_only=False)
    except (BadZipFile, InvalidFileException, OSError, ValueError):
        raise InventoryError('This file is not an .xlsx stock summary')
    try:
        sheet, header = _find_sheet(workbook)
        parsed = _parse_sheet(sheet, header)
    finally:
        workbook.close()
    return parsed


def import_stock_workbook(db, content: bytes, actor, *, replace: bool = True, filename: str = '') -> dict:
    inventory._require_setup()
    parsed = parse_stock_summary(content)
    rows = parsed['items']
    if not rows:
        raise InventoryError('No stock items found in this workbook')
    removed = clear_stock_records(db) if replace else 0
    warehouse = _destination_warehouse(db)
    employee_id, actor_name = inventory._actor(actor)
    now = inventory._now()
    created = []
    for row in rows:
        item = inventory.StockItem(
            name=row['name'],
            stock_group=row['stock_group'],
            unit='Nos',
            godown=warehouse.name,
            opening_qty=float(q(row['quantity'])),
            quantity=float(q(row['quantity'])),
            rate=float(money(row['rate'])),
            value=float(money(row['value'])),
            selling_price=money(0),
            tax_percent=money(0),
            status='active',
            created_by_employee_id=employee_id,
            created_by_name=actor_name,
            updated_by_employee_id=employee_id,
            updated_by_name=actor_name,
            created_at=now,
            updated_at=now,
        )
        db.add(item)
        created.append((item, row))
    db.flush()
    _write_opening(db, created, warehouse, employee_id, actor_name, now)
    value_total = sum((money(row['value']) for row in rows), money(0))
    quantity_total = sum((q(row['quantity']) for row in rows), q(0))
    return {
        'filename': filename or None,
        'replaced': bool(replace),
        'removed_products': removed,
        'imported': len(rows),
        'warehouse': warehouse.name,
        'quantity_total': float(quantity_total),
        'value_total': float(value_total),
        'source_grand_total': None if parsed['grand_total'] is None else float(money(parsed['grand_total'])),
        'negative_items': sum(1 for row in rows if q(row['quantity']) < 0),
    }


def clear_stock_records(db) -> int:
    """Remove products and the ledger rows that point at them.

    Warehouses and suppliers stay. Purchase orders, receipts, and transfers
    are removed because their lines cannot exist without a product.
    """
    inventory._require_setup()
    removed = db.query(inventory.StockItem).count()
    for model in (
        inventory.AlertModel,
        inventory.TransactionLineModel,
        inventory.GoodsReceiptLineModel,
        inventory.PurchaseOrderLineModel,
        inventory.TransferLineModel,
        inventory.TransactionModel,
        inventory.GoodsReceiptModel,
        inventory.PurchaseOrderModel,
        inventory.TransferModel,
        inventory.BalanceModel,
    ):
        db.query(model).delete(synchronize_session=False)
    db.query(inventory.StockItem).delete(synchronize_session=False)
    db.flush()
    return removed


def _write_opening(db, created, warehouse, employee_id, actor_name, now) -> None:
    """Record opening quantities, including negatives.

    post_movement() rejects a negative inbound quantity. A Tally closing
    balance can be negative, so the import writes the opening lines itself.
    """
    moving = [(item, row) for item, row in created if q(row['quantity']) != 0]
    transaction = None
    if moving:
        transaction = inventory.TransactionModel(
            number=inventory._next_number(db, inventory.TransactionModel, 'MV'),
            idempotency_key=f'stock-import-{uuid.uuid4()}',
            movement_type='opening_balance',
            reference_type='stock_import',
            reference_label='Excel stock import',
            reason='Opening stock from Excel',
            actor_employee_id=employee_id,
            actor_name=actor_name,
            posted_at=now,
        )
        db.add(transaction)
        db.flush()
    for item, row in created:
        qty = q(row['quantity'])
        cost = money(row['rate'])
        db.add(inventory.BalanceModel(
            stock_item_id=item.id,
            warehouse_id=warehouse.id,
            on_hand=qty,
            reserved=q(0),
            damaged=q(0),
            incoming=q(0),
            avg_cost=cost,
        ))
        if transaction is not None and qty != 0:
            db.add(inventory.TransactionLineModel(
                transaction_id=transaction.id,
                stock_item_id=item.id,
                warehouse_id=warehouse.id,
                qty_before=q(0),
                qty_change=qty,
                qty_after=qty,
                unit_cost=cost,
                value_change=money(qty * cost),
                avg_cost_before=money(0),
                avg_cost_after=cost,
            ))
    db.flush()


def _destination_warehouse(db):
    active = db.query(inventory.WarehouseModel).filter(inventory.WarehouseModel.is_active == 1)
    default = active.filter(inventory.WarehouseModel.is_default == 1).order_by(inventory.WarehouseModel.name.asc()).first()
    if default:
        return default
    any_active = active.order_by(inventory.WarehouseModel.name.asc()).first()
    if any_active:
        return any_active
    return inventory.get_or_create_warehouse(db, 'Default')


def _find_sheet(workbook):
    for sheet in workbook.worksheets:
        header = _header_columns(sheet)
        if header is not None:
            return sheet, header
    raise InventoryError('This workbook is not a stock summary. It needs Quantity and Value columns.')


def _header_columns(sheet):
    for index, row in enumerate(sheet.iter_rows(min_row=1, max_row=40, max_col=8), start=1):
        labels = {}
        for col, cell in enumerate(row):
            label = _text(cell.value).lower()
            if label:
                labels[label] = col
        if 'quantity' in labels and 'value' in labels:
            return {
                'header_row': index,
                'name_col': labels.get('particulars', 0),
                'qty_col': labels['quantity'],
                'rate_col': labels.get('rate'),
                'value_col': labels['value'],
            }
    return None


def _parse_sheet(sheet, header: dict) -> dict:
    nodes = []
    grand_total = None
    for row in sheet.iter_rows(min_row=header['header_row'] + 1, max_col=8):
        name_cell = row[header['name_col']] if header['name_col'] < len(row) else None
        if name_cell is None:
            continue
        name = _text(name_cell.value)
        if not name:
            continue
        qty = _number(_cell(row, header['qty_col']))
        rate = _number(_cell(row, header['rate_col'])) if header['rate_col'] is not None else None
        value = _number(_cell(row, header['value_col']))
        if name.lower() in {'grand total', 'grand totals'}:
            grand_total = value
            continue
        nodes.append({
            'name': name,
            'indent': _indent(name_cell),
            'qty': qty,
            'rate': rate,
            'value': value,
            'children': [],
        })
    roots = _tree(nodes)
    items = _products(roots, [])
    return {'items': items, 'grand_total': grand_total}


def _tree(nodes: list) -> list:
    roots = []
    stack = []
    for node in nodes:
        while stack and stack[-1]['indent'] >= node['indent']:
            stack.pop()
        if stack:
            stack[-1]['children'].append(node)
        else:
            roots.append(node)
        stack.append(node)
    return roots


def _products(nodes: list, ancestors: list) -> list:
    items = []
    for node in nodes:
        children_have_amount = any(_branch_has_amount(child) for child in node['children'])
        if node['children'] and (children_have_amount or not _has_amount(node)):
            items.extend(_products(node['children'], [*ancestors, node['name']]))
        else:
            items.append(_to_item(node, ancestors))
    return items


def _to_item(node: dict, ancestors: list) -> dict:
    qty = node['qty'] if node['qty'] is not None else Decimal('0')
    value = node['value']
    rate = node['rate']
    if rate is None and qty != 0 and value is not None:
        rate = value / qty
    if rate is None:
        rate = Decimal('0')
    if value is None:
        value = qty * rate
    return {
        'name': node['name'][:255],
        'stock_group': _fit_group(ancestors),
        'quantity': qty,
        'rate': rate,
        'value': value,
    }


def _branch_has_amount(node: dict) -> bool:
    if _has_amount(node):
        return True
    return any(_branch_has_amount(child) for child in node['children'])


def _has_amount(node: dict) -> bool:
    return node['qty'] is not None or node['value'] is not None


def _fit_group(parts: list) -> Optional[str]:
    names = [part for part in parts if part]
    if not names:
        return None
    while len(names) > 1 and len(' / '.join(names)) > 255:
        names.pop(0)
    return ' / '.join(names)[:255]


def _cell(row, index):
    if index is None or index >= len(row):
        return None
    return row[index].value


def _indent(cell) -> int:
    raw = 0
    if cell.alignment is not None and cell.alignment.indent:
        raw = cell.alignment.indent
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _text(value) -> str:
    if value is None:
        return ''
    return ' '.join(str(value).replace('_x000D_', ' ').replace('\r', ' ').replace('\n', ' ').split())


def _number(value):
    if value is None or value == '':
        return None
    if isinstance(value, str):
        text = value.replace(',', '').strip()
        if text in {'', '-', '—', '--'}:
            return None
        try:
            return Decimal(text)
        except InvalidOperation:
            return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
