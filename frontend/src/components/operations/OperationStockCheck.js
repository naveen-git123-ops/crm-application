import React, { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { SearchableSelect } from '@/components/ui/searchable-select';
import { SectionCard } from '@/components/service/ServiceFields';
import { API_ENDPOINT } from '@/lib/apiConfig';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { cn } from '@/lib/utils';

const RESULT_LABEL = {
  in_stock: 'In stock',
  short: 'Short',
  not_found: 'Not in stock list',
  not_in_stock: 'Not in stock',
};

const RESULT_STYLE = {
  in_stock: 'bg-emerald-50 text-emerald-800 border-emerald-200',
  short: 'bg-amber-50 text-amber-900 border-amber-200',
  not_found: 'bg-rose-50 text-rose-800 border-rose-200',
  not_in_stock: 'bg-rose-50 text-rose-800 border-rose-200',
};

function blankLine() {
  return {
    key: `manual-${Date.now()}`,
    product_name: '',
    specification: '',
    quantity: 1,
    uom: 'Nos',
    stock_item_id: '',
    manual_pick: false,
    manual_result: '',
    vendor_name: '',
    vendor_po: '',
    vendor_ship_date: '',
    target_delivery_date: '',
    arrived_date: '',
    dispatch_date: '',
    customer_delivery_date: '',
    notes: '',
    source: 'manual',
  };
}

function withStock(line, catalog) {
  const item = catalog.find((row) => row.id === line.stock_item_id);
  const available = item ? Number(item.quantity || 0) : line.available_qty;
  const needed = Number(line.quantity || 0);
  let result = 'not_found';
  if (line.manual_result === 'in_stock' || line.manual_result === 'not_in_stock') result = line.manual_result;
  else if (item || line.matched) result = needed > 0 && Number(available || 0) >= needed ? 'in_stock' : 'short';
  return {
    ...line,
    available_qty: item ? available : line.available_qty,
    stock_item_name: item ? item.name : line.stock_item_name,
    matched: Boolean(item || line.matched),
    result,
  };
}

export function OperationStockCheck({ operationId, closed, onSaved }) {
  const authHeader = () => ({ Authorization: `Bearer ${localStorage.getItem('token')}` });
  const [check, setCheck] = useState(null);
  const [lines, setLines] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const { data } = await axios.get(`${API_ENDPOINT}/operations/${operationId}/stock-check`, { headers: authHeader() });
      setCheck(data);
      setLines(Array.isArray(data.lines) ? data.lines : []);
    } catch (err) {
      const message = getApiErrorMessage(err, 'Could not check stock');
      setError(err?.response?.status === 404 ? 'Stock check needs the updated server. Deploy the backend, then recheck.' : message);
    } finally {
      setLoading(false);
    }
  }, [operationId]);

  useEffect(() => { load(); }, [load]);

  const update = (key, patch) => {
    setLines((prev) => prev.map((line) => (line.key === key ? { ...line, ...patch } : line)));
  };

  const save = async (action) => {
    const missing = lines.filter((line) => !String(line.product_name || '').trim());
    if (!lines.length || missing.length) {
      toast.error('Each line needs a product name');
      return;
    }
    setSaving(true);
    try {
      const { data } = await axios.post(
        `${API_ENDPOINT}/operations/${operationId}/stock-check`,
        { action, lines: lines.map((line) => ({ ...line, quantity: Number(line.quantity || 0) })) },
        { headers: authHeader() },
      );
      setCheck(data);
      setLines(data.lines || []);
      toast.success(action === 'save' ? 'Stock check saved' : 'Ready to pack and dispatch');
      if (onSaved) await onSaved();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Could not save the stock check'));
    } finally {
      setSaving(false);
    }
  };

  const catalog = check?.catalog || [];
  const shown = lines.map((line) => withStock(line, catalog));
  const allInStock = shown.length > 0 && shown.every((line) => line.result === 'in_stock');
  const waiting = shown.filter((line) => line.result !== 'in_stock');
  const allArrived = waiting.length > 0 && waiting.every((line) => line.arrived_date);

  return (
    <SectionCard
      title="Stock check"
      description="Product name and quantity come from the lead PO. Stock is matched automatically. Use the manual check when the shelf count is different."
      actions={!closed && (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" disabled={loading || saving} onClick={load}>Recheck stock</Button>
          <Button size="sm" variant="outline" disabled={closed} onClick={() => setLines((prev) => [...prev, blankLine()])}>Add product</Button>
        </div>
      )}
    >
      {loading && <p className="text-sm text-muted-foreground">Checking the lead PO against stock…</p>}
      {error && <p className="text-sm text-rose-700">{error}</p>}
      {!loading && !error && (
        <div className="space-y-3">
          <p className="text-sm text-muted-foreground">
            {check?.po_number ? `PO ${check.po_number}. ` : ''}
            {check?.checked_at ? `Last saved ${check.checked_at.replace('T', ' ')}${check.checked_by ? ` by ${check.checked_by}` : ''}.` : 'Not saved yet.'}
          </p>
          {lines.length === 0 && (
            <p className="text-sm text-amber-800">No products were found on the lead. Add the product name and quantity to check stock.</p>
          )}
          {shown.map((line) => {
            const result = line.result;
            const short = result !== 'in_stock';
            return (
              <div key={line.key} className="rounded-lg border border-border p-3">
                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
                  <label className="text-xs text-muted-foreground">
                    Product
                    <Input className="mt-1" disabled={closed || line.source === 'lead'} value={line.product_name || ''} onChange={(e) => update(line.key, { product_name: e.target.value })} />
                  </label>
                  <label className="text-xs text-muted-foreground">
                    PO quantity
                    <Input className="mt-1" type="number" disabled={closed} value={line.quantity ?? ''} onChange={(e) => update(line.key, { quantity: e.target.value })} />
                  </label>
                  <div className="text-xs text-muted-foreground">
                    Stock item
                    <div className="mt-1">
                      <SearchableSelect
                        value={line.stock_item_id || ''}
                        disabled={closed}
                        placeholder="Match or pick from stock"
                        searchPlaceholder="Search stock…"
                        emptyText="No stock item matches."
                        options={catalog.map((item) => ({
                          value: item.id,
                          label: `${item.name} — ${item.quantity} ${item.unit || ''}`,
                          keywords: item.item_code || '',
                        }))}
                        onChange={(id) => update(line.key, { stock_item_id: id, manual_pick: true, manual_result: '' })}
                      />
                    </div>
                  </div>
                  <div className="flex flex-col justify-end gap-1">
                    <span className={cn('inline-flex w-fit rounded-full border px-2 py-0.5 text-xs font-semibold', RESULT_STYLE[result] || RESULT_STYLE.not_found)}>
                      {RESULT_LABEL[result] || result}
                    </span>
                    <span className="text-xs text-muted-foreground">
                      {line.available_qty == null ? 'No stock match' : `${line.available_qty} available`}
                      {line.match === 'auto' ? ' · matched automatically' : ''}
                      {line.match === 'manual' ? ' · picked manually' : ''}
                    </span>
                  </div>
                </div>
                {!closed && (
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button size="sm" variant={line.manual_result === 'in_stock' ? 'default' : 'outline'} onClick={() => update(line.key, { manual_result: 'in_stock' })}>
                      Checked manually: in stock
                    </Button>
                    <Button size="sm" variant={line.manual_result === 'not_in_stock' ? 'default' : 'outline'} onClick={() => update(line.key, { manual_result: 'not_in_stock' })}>
                      Checked manually: not in stock
                    </Button>
                    {line.manual_result && (
                      <Button size="sm" variant="ghost" onClick={() => update(line.key, { manual_result: '' })}>Use stock count</Button>
                    )}
                  </div>
                )}
                {short && (
                  <div className="mt-3 grid gap-3 rounded-lg bg-muted/50 p-3 md:grid-cols-2 xl:grid-cols-3">
                    <label className="text-xs text-muted-foreground">Vendor
                      <Input className="mt-1" disabled={closed} value={line.vendor_name || ''} onChange={(e) => update(line.key, { vendor_name: e.target.value })} />
                    </label>
                    <label className="text-xs text-muted-foreground">Vendor PO
                      <Input className="mt-1" disabled={closed} value={line.vendor_po || ''} onChange={(e) => update(line.key, { vendor_po: e.target.value })} />
                    </label>
                    <label className="text-xs text-muted-foreground">Vendor will send on
                      <Input className="mt-1" type="date" disabled={closed} value={line.vendor_ship_date || ''} onChange={(e) => update(line.key, { vendor_ship_date: e.target.value })} />
                    </label>
                    <label className="text-xs text-muted-foreground">Targeted delivery date
                      <Input className="mt-1" type="date" disabled={closed} value={line.target_delivery_date || ''} onChange={(e) => update(line.key, { target_delivery_date: e.target.value })} />
                    </label>
                    <label className="text-xs text-muted-foreground">Came here on
                      <Input className="mt-1" type="date" disabled={closed} value={line.arrived_date || ''} onChange={(e) => update(line.key, { arrived_date: e.target.value })} />
                    </label>
                    <label className="text-xs text-muted-foreground">Goes to customer on
                      <Input className="mt-1" type="date" disabled={closed} value={line.dispatch_date || ''} onChange={(e) => update(line.key, { dispatch_date: e.target.value })} />
                    </label>
                    <label className="text-xs text-muted-foreground md:col-span-2 xl:col-span-3">Customer delivery date
                      <Input className="mt-1" type="date" disabled={closed} value={line.customer_delivery_date || ''} onChange={(e) => update(line.key, { customer_delivery_date: e.target.value })} />
                    </label>
                    <label className="text-xs text-muted-foreground md:col-span-2 xl:col-span-3">Notes
                      <Input className="mt-1" disabled={closed} value={line.notes || ''} onChange={(e) => update(line.key, { notes: e.target.value })} />
                    </label>
                  </div>
                )}
              </div>
            );
          })}
          {!closed && lines.length > 0 && (
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" disabled={saving} onClick={() => save('save')}>{saving ? 'Saving…' : 'Save stock check'}</Button>
              {allInStock && <Button disabled={saving} onClick={() => save('pack')}>In stock — pack and dispatch</Button>}
              {!allInStock && allArrived && <Button disabled={saving} onClick={() => save('received')}>Received — pack and dispatch</Button>}
            </div>
          )}
        </div>
      )}
    </SectionCard>
  );
}
