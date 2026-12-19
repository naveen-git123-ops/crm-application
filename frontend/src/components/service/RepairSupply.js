import { SearchSelect } from '@/components/ui/search-select';
import React, { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { INPUT_CLASS, serviceApi } from '@/lib/serviceUtils';
import { cn } from '@/lib/utils';
import { SearchableSelect } from '@/components/ui/searchable-select';
import { FieldGrid, FormField, ReadRow } from '@/components/service/ServiceFields';

const REPAIR_PRODUCT_TYPES = ['Repair and Troubleshooting', 'Repair and Trouble shooting'];

export function repairProductPath(workflows, types) {
  const names = Array.isArray(types) ? types : [];
  if (!names.some((item) => REPAIR_PRODUCT_TYPES.includes(String(item || '').trim()))) return false;
  const set = workflows instanceof Set ? workflows : new Set(workflows || []);
  return !set.has('installation') && !set.has('amc');
}

export function blankSupply() {
  return {
    product_available: null,
    stock_item_id: '',
    stock_item_name: '',
    available_qty: null,
    specification: '',
    vendor_id: '',
    vendor_name: '',
    vendor_email: '',
    inquiry_date: '',
    remarks: '',
    quote_amount: '',
    currency: 'INR',
    delivery_date: '',
    warranty: '',
    technical_notes: '',
  };
}

export function supplyFromDoc(doc) {
  const raw = doc && typeof doc.supply === 'object' && doc.supply ? doc.supply : {};
  const offer = raw.offer && typeof raw.offer === 'object' ? raw.offer : {};
  return {
    ...blankSupply(),
    product_available: raw.product_available === true ? true : raw.product_available === false ? false : null,
    stock_item_id: raw.stock_item_id || '',
    stock_item_name: raw.stock_item_name || '',
    available_qty: raw.available_qty ?? null,
    specification: raw.specification || '',
    vendor_id: raw.vendor_id || '',
    vendor_name: raw.vendor_name || '',
    vendor_email: offer.vendor_email || '',
    inquiry_date: offer.inquiry_date || '',
    remarks: offer.remarks || '',
    quote_amount: offer.quote_amount ?? '',
    currency: offer.currency || 'INR',
    delivery_date: offer.delivery_date || '',
    warranty: offer.warranty || '',
    technical_notes: offer.technical_notes || '',
  };
}

export function supplyPayload(supply, specification) {
  const inStock = supply.product_available === true;
  return {
    product_available: supply.product_available,
    stock_item_id: inStock ? supply.stock_item_id || '' : '',
    stock_item_name: inStock ? supply.stock_item_name || '' : '',
    available_qty: inStock ? supply.available_qty : null,
    specification: specification || supply.specification || '',
    vendor_id: inStock ? '' : supply.vendor_id || '',
    vendor_name: inStock ? '' : supply.vendor_name || '',
    offer: inStock ? {} : {
      inquiry_date: supply.inquiry_date || '',
      vendor_email: supply.vendor_email || '',
      remarks: supply.remarks || '',
      quote_amount: supply.quote_amount,
      currency: supply.currency || 'INR',
      delivery_date: supply.delivery_date || '',
      warranty: supply.warranty || '',
      technical_notes: supply.technical_notes || '',
    },
  };
}

export function repairSupplyErrors(step, classify, supply) {
  const out = [];
  if (step === 'classify' || step === 'all') {
    if (!String(classify.product_name || '').trim()) out.push('Product name is required');
    if (!(Number(classify.quantity) > 0)) out.push('Quantity must be greater than zero');
  }
  if (step === 'stock' || step === 'all') {
    if (supply.product_available == null) out.push('Say whether the product is in stock');
    if (supply.product_available === true) {
      if (!supply.stock_item_id) out.push('Select the product from stock');
      const onHand = Number(supply.available_qty);
      const needed = Number(classify.quantity);
      if (supply.stock_item_id && Number.isFinite(onHand) && Number.isFinite(needed) && needed > onHand) {
        out.push('Not enough stock — choose Not in stock and source it from a vendor');
      }
    }
  }
  if ((step === 'vendor' || step === 'all') && supply.product_available === false) {
    if (!supply.vendor_id) out.push('Select a vendor');
  }
  if ((step === 'offer' || step === 'all') && supply.product_available === false) {
    if (!(Number(supply.quote_amount) > 0)) out.push('Enter the vendor offer amount');
  }
  return out;
}

function ChoiceCard({ selected, onSelect, title, subtitle }) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        'rounded-xl border p-4 text-left transition-colors',
        selected ? 'border-indigo-400 bg-indigo-50' : 'border-border hover:bg-muted',
      )}
    >
      <div className="text-base font-semibold text-foreground">{title}</div>
      <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>
    </button>
  );
}

export function RepairProductFields({ classify, onChange }) {
  const set = (key) => (value) => onChange({ [key]: value });
  return (
    <FieldGrid>
      <FormField field={{ key: 'product_name', label: 'Product name', type: 'text', required: true }} value={classify.product_name} onChange={set('product_name')} />
      <FormField field={{ key: 'product_model', label: 'Model', type: 'text' }} value={classify.product_model} onChange={set('product_model')} />
      <FormField field={{ key: 'serial_number', label: 'Serial number', type: 'text' }} value={classify.serial_number} onChange={set('serial_number')} />
      <FormField field={{ key: 'quantity', label: 'Quantity', type: 'number', required: true }} value={classify.quantity} onChange={set('quantity')} />
      <FormField field={{ key: 'product_category', label: 'Product category', type: 'text' }} value={classify.product_category} onChange={set('product_category')} />
      <FormField field={{ key: 'specification', label: 'Specification', type: 'textarea', wide: true }} value={classify.specification} onChange={set('specification')} />
    </FieldGrid>
  );
}

export function RepairStockStep({ supply, quantity, onChange }) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      setError('');
      try {
        const data = await serviceApi.get('/stock-items/lookup');
        if (!active) return;
        setItems((Array.isArray(data) ? data : []).filter((item) => item && item.id && item.name));
      } catch (err) {
        if (!active) return;
        setItems([]);
        setError(getApiErrorMessage(err, 'Could not load items from Stock Management'));
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => { active = false; };
  }, []);

  const needed = Number(quantity);
  const onHand = Number(supply.available_qty);
  const short = supply.stock_item_id && Number.isFinite(onHand) && Number.isFinite(needed) && needed > onHand;

  const pickItem = (id) => {
    const match = items.find((item) => item.id === id);
    onChange({
      stock_item_id: match?.id || '',
      stock_item_name: match?.name || '',
      available_qty: match ? Number(match.quantity || 0) : null,
    });
  };

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        Same as a lead: check whether this product is already in stock. If it is not, the next steps are the vendor and the offer to that vendor.
      </p>
      <div className="grid gap-3 md:grid-cols-2">
        <ChoiceCard
          selected={supply.product_available === true}
          onSelect={() => onChange({ product_available: true })}
          title="In stock"
          subtitle="Pick the item from Stock Management and continue."
        />
        <ChoiceCard
          selected={supply.product_available === false}
          onSelect={() => onChange({ product_available: false })}
          title="Not in stock"
          subtitle="Select a vendor, then record the offer sent to that vendor."
        />
      </div>
      {supply.product_available === true && (
        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground" htmlFor="svc-stock-item">
            Stock item <span className="text-rose-600">*</span>
          </label>
          <SearchableSelect
            id="svc-stock-item"
            value={supply.stock_item_id}
            onChange={pickItem}
            disabled={loading}
            placeholder={loading ? 'Loading stock…' : 'Select item from stock'}
            searchPlaceholder="Search by name or item code…"
            emptyText="No stock item matches."
            options={items.map((item) => ({
              value: item.id,
              label: `${item.name} — ${Number(item.quantity || 0)} ${item.unit || ''} available`,
              keywords: [item.item_code, item.alias, item.stock_group].filter(Boolean).join(' '),
            }))}
          />
          {supply.stock_item_id && (
            <p className="text-xs text-muted-foreground">
              {supply.stock_item_name}: {supply.available_qty ?? 0} available, {quantity || 0} needed.
            </p>
          )}
          {short && (
            <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              Only {onHand} in stock. Choose Not in stock so the shortfall is bought from a vendor.
            </p>
          )}
          {error && <p className="text-xs text-rose-700">{error}</p>}
          {!loading && !error && items.length === 0 && (
            <p className="text-xs text-amber-700">No items in Stock Management. Choose Not in stock and source the product from a vendor.</p>
          )}
        </div>
      )}
    </div>
  );
}

export function RepairVendorStep({ supply, onChange }) {
  const [vendors, setVendors] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      try {
        const data = await serviceApi.get('/service/lookups');
        if (!active) return;
        setVendors(Array.isArray(data?.vendors) ? data.vendors : []);
      } catch (err) {
        if (active) {
          setVendors([]);
          toast.error(getApiErrorMessage(err, 'Could not load vendors'));
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => { active = false; };
  }, []);

  const pick = (id) => {
    const vendor = vendors.find((item) => item.id === id);
    onChange({
      vendor_id: vendor?.id || '',
      vendor_name: vendor?.company_name || '',
      vendor_email: vendor?.email || '',
    });
  };

  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        The product is not in stock. Assign a vendor, the same way Vendor management works on a lead.
      </p>
      <div className="space-y-1">
        <label className="text-xs font-medium text-muted-foreground" htmlFor="svc-repair-vendor">
          Vendor <span className="text-rose-600">*</span>
        </label>
        <SearchSelect
          id="svc-repair-vendor"
          className={INPUT_CLASS}
          value={supply.vendor_id}
          disabled={loading}
          onChange={(event) => pick(event.target.value)}
        >
          <option value="">{loading ? 'Loading vendors…' : 'Select vendor'}</option>
          {vendors.map((vendor) => (
            <option key={vendor.id} value={vendor.id}>{vendor.company_name}</option>
          ))}
        </SearchSelect>
      </div>
      {supply.vendor_id && (
        <p className="text-xs text-muted-foreground">
          {supply.vendor_name}{supply.vendor_email ? ` · ${supply.vendor_email}` : ' · no email on the vendor record'}
        </p>
      )}
      {!loading && vendors.length === 0 && (
        <p className="text-xs text-rose-700">No vendors found. Add them on the Vendors screen, then come back.</p>
      )}
    </div>
  );
}

export function RepairOfferStep({ supply, onChange }) {
  const set = (key) => (value) => onChange({ [key]: value });
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Offer to {supply.vendor_name || 'the vendor'}: the inquiry you send, then the price, delivery and warranty they quote back.
      </p>
      <FieldGrid>
        <FormField field={{ key: 'inquiry_date', label: 'Inquiry date', type: 'date' }} value={supply.inquiry_date} onChange={set('inquiry_date')} />
        <FormField field={{ key: 'vendor_email', label: 'Vendor email', type: 'text' }} value={supply.vendor_email} onChange={set('vendor_email')} />
        <FormField field={{ key: 'remarks', label: 'Remarks / covering note', type: 'textarea', wide: true }} value={supply.remarks} onChange={set('remarks')} />
        <FormField field={{ key: 'quote_amount', label: 'Vendor offer amount', type: 'number', required: true }} value={supply.quote_amount} onChange={set('quote_amount')} />
        <FormField field={{ key: 'currency', label: 'Currency', type: 'text' }} value={supply.currency} onChange={set('currency')} />
        <FormField field={{ key: 'delivery_date', label: 'Expected delivery', type: 'date' }} value={supply.delivery_date} onChange={set('delivery_date')} />
        <FormField field={{ key: 'warranty', label: 'Warranty', type: 'text' }} value={supply.warranty} onChange={set('warranty')} />
        <FormField field={{ key: 'technical_notes', label: 'Technical data / discussion', type: 'textarea', wide: true }} value={supply.technical_notes} onChange={set('technical_notes')} />
      </FieldGrid>
    </div>
  );
}

export function RepairSupplySummary({ product, supply }) {
  if (!product && supply?.product_available == null) return null;
  const inStock = supply?.product_available === true;
  const offer = supply || {};
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
      {product?.product_name && <ReadRow label="Product">{[product.product_name, product.product_model].filter(Boolean).join(' · ')}</ReadRow>}
      {product?.product_category && <ReadRow label="Product category">{product.product_category}</ReadRow>}
      {product?.serial_number && <ReadRow label="Serial number">{product.serial_number}</ReadRow>}
      {product?.quantity != null && product.quantity !== '' && <ReadRow label="Quantity">{product.quantity}</ReadRow>}
      {product?.specification && <div className="md:col-span-2"><ReadRow label="Specification">{product.specification}</ReadRow></div>}
      <ReadRow label="Stock">{supply?.product_available == null ? '—' : inStock ? 'In stock' : 'Not in stock'}</ReadRow>
      {inStock && <ReadRow label="Stock item">{supply.stock_item_name}</ReadRow>}
      {!inStock && supply?.vendor_name && <ReadRow label="Vendor">{supply.vendor_name}</ReadRow>}
      {!inStock && offer.quote_amount !== '' && offer.quote_amount != null && (
        <ReadRow label="Vendor offer">{[offer.currency || 'INR', offer.quote_amount].filter(Boolean).join(' ')}</ReadRow>
      )}
      {!inStock && offer.delivery_date && <ReadRow label="Expected delivery">{offer.delivery_date}</ReadRow>}
      {!inStock && offer.warranty && <ReadRow label="Warranty">{offer.warranty}</ReadRow>}
      {!inStock && offer.remarks && <div className="md:col-span-2"><ReadRow label="Offer notes">{offer.remarks}</ReadRow></div>}
    </div>
  );
}
