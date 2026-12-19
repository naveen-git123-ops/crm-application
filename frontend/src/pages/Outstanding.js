import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import {
  AlertTriangle,
  ExternalLink,
  FileText,
  Link2,
  Paperclip,
  Pencil,
  Search,
  Trash2,
  Upload,
  Wallet,
  X,
} from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { EmptyState } from '@/components/ui/page';
import { SearchSelect } from '@/components/ui/search-select';
import { SearchableSelect } from '@/components/ui/searchable-select';
import { useRegisterPageHeader } from '@/contexts/PageHeaderContext';
import { API_ENDPOINT, BACKEND_BASE_URL } from '@/lib/apiConfig';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { cn } from '@/lib/utils';

const API = API_ENDPOINT;
const authHeaders = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('token')}` } });

const PAGE_SIZE_OPTIONS = [25, 50, 100, 200];
const STATUS_OPTIONS = [
  { value: 'Open', label: 'Open bills' },
  { value: 'Cleared', label: 'Cleared bills' },
  { value: 'All', label: 'All bills' },
];
const MAPPING_OPTIONS = [
  { value: '', label: 'All mapping' },
  { value: 'mapped', label: 'Mapped' },
  { value: 'unmapped', label: 'Not mapped' },
];
const AGE_OPTIONS = [
  { value: '', label: 'Any age' },
  { value: '0-30', label: '0 – 30 days' },
  { value: '31-60', label: '31 – 60 days' },
  { value: '61-90', label: '61 – 90 days' },
  { value: '90+', label: 'Over 90 days' },
];
const DEFAULT_ATTACHMENT_TYPES = [
  { value: 'invoice', label: 'Invoice' },
  { value: 'purchase_order', label: 'Purchase Order' },
  { value: 'receive_copy', label: 'Receive Copy' },
  { value: 'service_note', label: 'Service Note' },
  { value: 'other', label: 'Other' },
];
const FILE_ACCEPT = '.pdf,.jpg,.jpeg,.png,.webp,.gif,.doc,.docx,.xls,.xlsx';

const money = (value) =>
  `₹${Number(value || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function formatDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '');
  if (!m) return '—';
  return `${m[3]}-${MONTHS[Number(m[2]) - 1] || m[2]}-${m[1]}`;
}

function formatDateTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function ageInDays(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '');
  if (!m) return null;
  const billDay = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const today = new Date();
  const todayDay = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.max(0, Math.round((todayDay - billDay) / 86400000));
}

function ageBucket(days) {
  if (days == null) return '';
  if (days <= 30) return '0-30';
  if (days <= 60) return '31-60';
  if (days <= 90) return '61-90';
  return '90+';
}

const AGE_TONES = {
  '0-30': 'bg-emerald-50 text-emerald-800',
  '31-60': 'bg-yellow-50 text-yellow-800',
  '61-90': 'bg-orange-50 text-orange-800',
  '90+': 'bg-red-50 text-red-700',
};

function fileHref(url) {
  if (!url) return '#';
  return /^https?:\/\//i.test(url) ? url : `${BACKEND_BASE_URL}${url}`;
}

const normName = (value) => String(value || '').trim().replace(/\s+/g, ' ').toLowerCase();

function StatTile({ label, value, hint, tone }) {
  return (
    <Card className="p-3 sm:p-4">
      <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className={cn('mt-1 text-lg sm:text-xl font-bold text-foreground', tone)}>{value}</p>
      {hint ? <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p> : null}
    </Card>
  );
}

function BillDialog({ bill, partyBillCount, customers, attachmentTypes, onClose, onBillsChanged, onAttachmentsChanged }) {
  const [draftCustomerId, setDraftCustomerId] = useState(bill.customer?.id || '');
  const [applyToParty, setApplyToParty] = useState(partyBillCount > 1);
  const [savingMap, setSavingMap] = useState(false);

  const [attType, setAttType] = useState('');
  const [attCustomName, setAttCustomName] = useState('');
  const [attFiles, setAttFiles] = useState([]);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [uploading, setUploading] = useState(false);

  const customerOptions = useMemo(
    () =>
      customers
        .map((c) => ({
          value: c.id,
          label: c.company_name || c.customer_id,
          hint: [c.customer_id, c.phone].filter(Boolean).join(' · '),
          keywords: [c.customer_id, c.phone, c.email, c.contact_person_name, c.gst_number].filter(Boolean).join(' '),
        }))
        .sort((a, b) => String(a.label).localeCompare(String(b.label))),
    [customers],
  );

  const days = ageInDays(bill.bill_date);
  const bucket = ageBucket(days);
  const mappingChanged = (bill.customer?.id || '') !== draftCustomerId;

  const saveMapping = async (customerId) => {
    setSavingMap(true);
    try {
      const { data } = await axios.put(
        `${API}/outstanding/bills/${bill.id}/customer`,
        { customer_id: customerId || null, apply_to_party: applyToParty },
        authHeaders(),
      );
      onBillsChanged(data.bills || []);
      if (!customerId) setDraftCustomerId('');
      const n = data.updated || 1;
      toast.success(
        customerId
          ? `Customer mapped${n > 1 ? ` to ${n} bills of this party` : ''}`
          : `Mapping removed${n > 1 ? ` from ${n} bills of this party` : ''}`,
      );
    } catch (error) {
      toast.error(getApiErrorMessage(error, 'Could not save the customer mapping'));
    } finally {
      setSavingMap(false);
    }
  };

  const uploadAttachments = async () => {
    if (!attType) {
      toast.error('Choose the attachment name');
      return;
    }
    if (attType === 'other' && !attCustomName.trim()) {
      toast.error('Type the attachment name');
      return;
    }
    if (!attFiles.length) {
      toast.error('Choose at least one file');
      return;
    }
    const form = new FormData();
    form.append('attachment_type', attType);
    if (attType === 'other') form.append('custom_name', attCustomName.trim());
    attFiles.forEach((f) => form.append('files', f));
    setUploading(true);
    try {
      const { data } = await axios.post(`${API}/outstanding/bills/${bill.id}/attachments`, form, authHeaders());
      onAttachmentsChanged(bill.id, data);
      toast.success(attFiles.length > 1 ? `${attFiles.length} files attached` : 'File attached');
      setAttType('');
      setAttCustomName('');
      setAttFiles([]);
      setFileInputKey((k) => k + 1);
    } catch (error) {
      toast.error(getApiErrorMessage(error, 'Could not upload the attachment'));
    } finally {
      setUploading(false);
    }
  };

  const deleteAttachment = async (att) => {
    if (!window.confirm(`Delete "${att.attachment_name}" (${att.file_name || 'file'})?`)) return;
    try {
      const { data } = await axios.delete(`${API}/outstanding/bills/${bill.id}/attachments/${att.id}`, authHeaders());
      onAttachmentsChanged(bill.id, data);
      toast.success('Attachment deleted');
    } catch (error) {
      toast.error(getApiErrorMessage(error, 'Could not delete the attachment'));
    }
  };

  const mapped = bill.customer;

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-w-3xl" data-testid="outstanding-bill-dialog">
        <DialogHeader>
          <DialogTitle className="pr-6 leading-snug">{bill.party_name}</DialogTitle>
        </DialogHeader>

        <section aria-label="Bill summary" className="grid grid-cols-2 gap-3 rounded-lg border border-border bg-muted/30 p-3 sm:grid-cols-4">
          <div>
            <p className="text-xs text-muted-foreground">Bill reference</p>
            <p className="text-sm font-semibold break-all">{bill.bill_ref}</p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Bill date</p>
            <p className="text-sm font-semibold">{formatDate(bill.bill_date)}</p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Pending amount</p>
            <p className="text-sm font-bold text-foreground">{money(bill.pending_amount)}</p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Age</p>
            <p className="text-sm font-semibold">
              {days == null ? '—' : (
                <span className={cn('inline-flex rounded-full px-2 py-0.5 text-xs font-semibold', AGE_TONES[bucket])}>
                  {days} {days === 1 ? 'day' : 'days'}
                </span>
              )}
              {bill.status === 'Cleared' ? (
                <span className="ml-1.5 inline-flex rounded-full bg-muted px-2 py-0.5 text-xs font-semibold text-muted-foreground">Cleared</span>
              ) : null}
            </p>
          </div>
        </section>

        <section aria-label="Customer mapping" className="space-y-3">
          <h3 className="text-sm font-semibold text-foreground">Map to ledger customer</h3>
          {mapped ? (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50/60 p-3 text-sm">
              <p className="font-semibold text-emerald-900">
                {mapped.customer_id} · {mapped.company_name}
              </p>
              <p className="mt-0.5 text-xs text-emerald-900/80">
                {[mapped.contact_person_name, mapped.phone, mapped.email].filter(Boolean).join(' · ') || 'No contact details in the ledger'}
              </p>
              {bill.mapped_by_name ? (
                <p className="mt-0.5 text-xs text-emerald-900/70">
                  Mapped by {bill.mapped_by_name}{bill.mapped_at ? ` on ${formatDateTime(bill.mapped_at)}` : ''}
                </p>
              ) : null}
            </div>
          ) : (
            <p className="rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-sm text-amber-900">
              Not mapped yet. Pick the customer from Create Ledger so you know whom to follow up with.
            </p>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="outstanding-customer">Customer from Create Ledger</Label>
            <SearchableSelect
              id="outstanding-customer"
              value={draftCustomerId}
              onChange={setDraftCustomerId}
              options={customerOptions}
              placeholder={customers.length ? 'Search and select a customer' : 'No customers found in Create Ledger'}
              searchPlaceholder="Search name, code, phone, email…"
              emptyText="No customer matches"
              data-testid="outstanding-customer-select"
            />
          </div>
          {partyBillCount > 1 ? (
            <label className="flex cursor-pointer items-start gap-2 text-sm text-foreground">
              <input
                type="checkbox"
                checked={applyToParty}
                onChange={(e) => setApplyToParty(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-input"
              />
              <span>Apply to all {partyBillCount} bills of “{bill.party_name}”</span>
            </label>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button type="button" disabled={!draftCustomerId || !mappingChanged || savingMap} onClick={() => saveMapping(draftCustomerId)}>
              <Link2 className="mr-1.5 h-4 w-4" aria-hidden="true" />
              {savingMap ? 'Saving…' : mapped ? 'Change mapping' : 'Save mapping'}
            </Button>
            {mapped ? (
              <Button type="button" variant="outline" disabled={savingMap} onClick={() => saveMapping('')}>
                <X className="mr-1.5 h-4 w-4" aria-hidden="true" />
                Remove mapping
              </Button>
            ) : null}
          </div>
        </section>

        <section aria-label="Vouchers" className="space-y-2">
          <h3 className="text-sm font-semibold text-foreground">Vouchers on this bill</h3>
          {bill.transactions.length ? (
            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="app-table min-w-[420px]">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Type</th>
                    <th>Voucher no.</th>
                    <th className="text-right">Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {bill.transactions.map((t) => (
                    <tr key={t.id}>
                      <td className="whitespace-nowrap">{formatDate(t.txn_date)}</td>
                      <td>{t.voucher_type || '—'}</td>
                      <td className="break-all">{t.voucher_ref || '—'}</td>
                      <td className="text-right whitespace-nowrap tabular-nums">{money(t.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">No vouchers were listed for this bill in the sheet.</p>
          )}
        </section>

        <section aria-label="Attachments" className="space-y-3">
          <h3 className="text-sm font-semibold text-foreground">Attachments</h3>
          {bill.attachments.length ? (
            <ul className="divide-y divide-border rounded-lg border border-border">
              {bill.attachments.map((att) => (
                <li key={att.id} className="flex items-center gap-3 px-3 py-2">
                  <FileText className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium text-foreground">{att.attachment_name}</p>
                    <p className="truncate text-xs text-muted-foreground">
                      {att.file_name}
                      {att.uploaded_by_name ? ` · ${att.uploaded_by_name}` : ''}
                      {att.created_at ? ` · ${formatDateTime(att.created_at)}` : ''}
                    </p>
                  </div>
                  <a
                    href={fileHref(att.url)}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                    aria-label={`Open ${att.attachment_name}`}
                    title="Open"
                  >
                    <ExternalLink className="h-4 w-4" />
                  </a>
                  <button
                    type="button"
                    onClick={() => deleteAttachment(att)}
                    className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground hover:bg-red-50 hover:text-red-600"
                    aria-label={`Delete ${att.attachment_name}`}
                    title="Delete"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">No attachments yet.</p>
          )}

          <div className="space-y-3 rounded-lg border border-border bg-muted/30 p-3">
            <p className="text-sm font-medium text-foreground">Add attachment</p>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor="outstanding-att-type">Attachment name</Label>
                <SearchSelect
                  id="outstanding-att-type"
                  value={attType}
                  onChange={(e) => setAttType(e.target.value)}
                  className="w-full h-10 rounded-md border border-input bg-card px-2 text-sm"
                  data-testid="outstanding-attachment-name"
                >
                  <option value="">Select attachment name</option>
                  {attachmentTypes.map((t) => (
                    <option key={t.value} value={t.value}>{t.label}</option>
                  ))}
                </SearchSelect>
              </div>
              {attType === 'other' ? (
                <div className="space-y-1.5">
                  <Label htmlFor="outstanding-att-custom">Type the attachment name</Label>
                  <Input
                    id="outstanding-att-custom"
                    value={attCustomName}
                    maxLength={100}
                    onChange={(e) => setAttCustomName(e.target.value)}
                    placeholder="e.g. Delivery challan"
                    className="h-10"
                    data-testid="outstanding-attachment-custom-name"
                  />
                </div>
              ) : null}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="outstanding-att-files">File{attFiles.length > 1 ? 's' : ''}</Label>
              <Input
                key={fileInputKey}
                id="outstanding-att-files"
                type="file"
                multiple
                accept={FILE_ACCEPT}
                onChange={(e) => setAttFiles(Array.from(e.target.files || []))}
                className="h-auto cursor-pointer py-2 text-sm file:mr-3 file:cursor-pointer"
              />
              <p className="text-xs text-muted-foreground">PDF, images, Word or Excel · up to 25 MB each</p>
            </div>
            <Button type="button" onClick={uploadAttachments} disabled={uploading}>
              <Upload className="mr-1.5 h-4 w-4" aria-hidden="true" />
              {uploading ? 'Uploading…' : 'Upload'}
            </Button>
          </div>
        </section>
      </DialogContent>
    </Dialog>
  );
}

export const Outstanding = () => {
  const [bills, setBills] = useState([]);
  const [lastImport, setLastImport] = useState(null);
  const [attachmentTypes, setAttachmentTypes] = useState(DEFAULT_ATTACHMENT_TYPES);
  const [customers, setCustomers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [importing, setImporting] = useState(false);

  const [searchTerm, setSearchTerm] = useState('');
  const [statusFilter, setStatusFilter] = useState('Open');
  const [mappingFilter, setMappingFilter] = useState('');
  const [ageFilter, setAgeFilter] = useState('');
  const [pageSize, setPageSize] = useState(50);
  const [page, setPage] = useState(1);
  const [selectedId, setSelectedId] = useState(null);

  const importInputRef = useRef(null);

  const fetchBills = useCallback(async (status) => {
    setLoadError('');
    try {
      const { data } = await axios.get(`${API}/outstanding`, { ...authHeaders(), params: { status } });
      setBills(Array.isArray(data?.bills) ? data.bills : []);
      setLastImport(data?.last_import || null);
      if (Array.isArray(data?.attachment_types) && data.attachment_types.length) {
        setAttachmentTypes(data.attachment_types);
      }
    } catch (error) {
      setLoadError(getApiErrorMessage(error, 'Could not load outstanding balances'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    fetchBills(statusFilter);
  }, [fetchBills, statusFilter]);

  useEffect(() => {
    let active = true;
    axios
      .get(`${API}/customers?entity_type=0`, authHeaders())
      .then((r) => {
        if (active) setCustomers(Array.isArray(r.data) ? r.data : []);
      })
      .catch(() => {
        if (active) toast.error('Could not load customers from Create Ledger');
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    setPage(1);
  }, [searchTerm, statusFilter, mappingFilter, ageFilter, pageSize]);

  const filtered = useMemo(() => {
    const words = searchTerm.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return bills.filter((b) => {
      if (mappingFilter === 'mapped' && !b.customer) return false;
      if (mappingFilter === 'unmapped' && b.customer) return false;
      if (ageFilter && ageBucket(ageInDays(b.bill_date)) !== ageFilter) return false;
      if (!words.length) return true;
      const haystack = [
        b.party_name,
        b.bill_ref,
        b.customer?.company_name,
        b.customer?.customer_id,
        String(b.pending_amount),
        formatDate(b.bill_date),
      ].join(' ').toLowerCase();
      return words.every((w) => haystack.includes(w));
    });
  }, [bills, searchTerm, mappingFilter, ageFilter]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pageRows = useMemo(
    () => filtered.slice((safePage - 1) * pageSize, safePage * pageSize),
    [filtered, safePage, pageSize],
  );

  const stats = useMemo(() => {
    const open = bills.filter((b) => b.status !== 'Cleared');
    const total = open.reduce((sum, b) => sum + (b.pending_amount || 0), 0);
    const overdue = open
      .filter((b) => (ageInDays(b.bill_date) ?? 0) > 90)
      .reduce((sum, b) => sum + (b.pending_amount || 0), 0);
    return {
      total,
      overdue,
      parties: new Set(open.map((b) => normName(b.party_name))).size,
      bills: open.length,
      mapped: open.filter((b) => b.customer).length,
    };
  }, [bills]);

  const partyBillCounts = useMemo(() => {
    const counts = new Map();
    bills.forEach((b) => counts.set(normName(b.party_name), (counts.get(normName(b.party_name)) || 0) + 1));
    return counts;
  }, [bills]);

  const selectedBill = useMemo(() => bills.find((b) => b.id === selectedId) || null, [bills, selectedId]);

  const mergeBills = useCallback((updated) => {
    const byId = new Map(updated.map((b) => [b.id, b]));
    setBills((prev) => prev.map((b) => byId.get(b.id) || b));
  }, []);

  const setBillAttachments = useCallback((billId, attachments) => {
    setBills((prev) => prev.map((b) => (b.id === billId ? { ...b, attachments } : b)));
  }, []);

  const handleImportFile = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    if (
      !window.confirm(
        `Import "${file.name}"?\n\nAmounts and vouchers are updated. Customer mappings and attachments are kept. Bills that are not in this file are marked Cleared.`,
      )
    ) {
      return;
    }
    const form = new FormData();
    form.append('file', file);
    setImporting(true);
    try {
      const { data } = await axios.post(`${API}/outstanding/import`, form, authHeaders());
      toast.success(
        `Imported ${data.bills} bills from ${data.parties} parties — ${data.new_bills} new, ${data.updated_bills} updated, ${data.cleared_bills} cleared`,
      );
      if (data.warnings?.length) {
        toast.warning(`${data.warnings.length} warning${data.warnings.length === 1 ? '' : 's'}: ${data.warnings[0]}`);
      }
      await fetchBills(statusFilter);
    } catch (error) {
      toast.error(getApiErrorMessage(error, 'Could not import the file'));
    } finally {
      setImporting(false);
    }
  };

  const pageHeaderSubtitle = useMemo(() => {
    if (loading) return null;
    return `${stats.bills} open ${stats.bills === 1 ? 'bill' : 'bills'} · ${money(stats.total)}`;
  }, [loading, stats.bills, stats.total]);

  const pageHeaderActions = useMemo(
    () => (
      <>
        <div className="relative w-40 sm:w-56 lg:w-72">
          <Label htmlFor="outstanding-search" className="sr-only">Search outstanding bills</Label>
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input
            id="outstanding-search"
            type="search"
            autoComplete="off"
            placeholder="Search party, bill, customer…"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="h-9 pl-9 pr-9 text-sm sm:h-10 [&::-webkit-search-cancel-button]:appearance-none"
          />
          {searchTerm ? (
            <button
              type="button"
              onClick={() => setSearchTerm('')}
              aria-label="Clear search"
              className="absolute right-1.5 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          ) : null}
        </div>
        <SearchSelect
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          aria-label="Filter by bill status"
          className="hidden sm:block h-10 w-36 rounded-lg border border-input bg-card px-3 text-sm"
        >
          {STATUS_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </SearchSelect>
        <SearchSelect
          value={mappingFilter}
          onChange={(e) => setMappingFilter(e.target.value)}
          aria-label="Filter by customer mapping"
          className="hidden sm:block h-10 w-36 rounded-lg border border-input bg-card px-3 text-sm"
        >
          {MAPPING_OPTIONS.map((o) => <option key={o.value || 'all'} value={o.value}>{o.label}</option>)}
        </SearchSelect>
        <SearchSelect
          value={ageFilter}
          onChange={(e) => setAgeFilter(e.target.value)}
          aria-label="Filter by age"
          className="hidden sm:block h-10 w-36 rounded-lg border border-input bg-card px-3 text-sm"
        >
          {AGE_OPTIONS.map((o) => <option key={o.value || 'any'} value={o.value}>{o.label}</option>)}
        </SearchSelect>
        <Button
          type="button"
          size="sm"
          className="h-9 sm:h-10"
          disabled={importing}
          onClick={() => importInputRef.current?.click()}
          data-testid="outstanding-import-button"
        >
          <Upload className="h-4 w-4 sm:mr-1.5" aria-hidden="true" />
          <span className="hidden sm:inline">{importing ? 'Importing…' : 'Import Excel'}</span>
        </Button>
      </>
    ),
    [searchTerm, statusFilter, mappingFilter, ageFilter, importing],
  );

  useRegisterPageHeader({ subtitle: pageHeaderSubtitle, actions: pageHeaderActions, enabled: true });

  const hasFilters = !!searchTerm.trim() || !!mappingFilter || !!ageFilter;
  const clearFilters = () => {
    setSearchTerm('');
    setMappingFilter('');
    setAgeFilter('');
  };

  return (
    <div className="space-y-4" data-testid="outstanding-page">
      <input
        ref={importInputRef}
        type="file"
        accept=".xlsx,.xlsm"
        className="hidden"
        onChange={handleImportFile}
        aria-label="Import Tally outstanding Excel file"
      />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="Total outstanding" value={money(stats.total)} hint={`${stats.bills} open ${stats.bills === 1 ? 'bill' : 'bills'}`} />
        <StatTile label="Parties" value={stats.parties} hint="with pending bills" />
        <StatTile
          label="Mapped to customer"
          value={`${stats.mapped} of ${stats.bills}`}
          hint={stats.bills - stats.mapped > 0 ? `${stats.bills - stats.mapped} still to map` : 'All bills mapped'}
        />
        <StatTile label="Over 90 days" value={money(stats.overdue)} tone={stats.overdue > 0 ? 'text-red-700' : undefined} hint="follow up first" />
      </div>

      {lastImport ? (
        <p className="text-xs text-muted-foreground">
          Last import: <span className="font-medium text-foreground">{lastImport.file_name}</span>
          {lastImport.imported_at ? ` · ${formatDateTime(lastImport.imported_at)}` : ''}
          {lastImport.imported_by ? ` · by ${lastImport.imported_by}` : ''}
          {lastImport.warnings?.length ? (
            <span className="ml-2 inline-flex items-center gap-1 text-amber-700" title={lastImport.warnings.join('\n')}>
              <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
              {lastImport.warnings.length} warning{lastImport.warnings.length === 1 ? '' : 's'}
            </span>
          ) : null}
        </p>
      ) : null}

      {loading ? (
        <Card className="p-8 text-center text-sm text-muted-foreground" role="status">Loading outstanding balances…</Card>
      ) : loadError ? (
        <EmptyState
          icon={AlertTriangle}
          title="Could not load outstanding balances"
          description={loadError}
          action={<Button type="button" variant="outline" onClick={() => { setLoading(true); fetchBills(statusFilter); }}>Try again</Button>}
        />
      ) : filtered.length ? (
        <Card className="overflow-hidden">
          <div className="table-scroll max-h-[calc(100vh-330px)] min-h-[260px] overflow-y-auto">
            <table className="app-table min-w-[980px]">
              <thead>
                <tr>
                  <th>Party (as in Tally)</th>
                  <th>Bill date</th>
                  <th>Bill ref.</th>
                  <th className="text-right">Pending amount</th>
                  <th>Age</th>
                  <th>Ledger customer</th>
                  <th>Attachments</th>
                  <th className="text-right">Details</th>
                </tr>
              </thead>
              <tbody>
                {pageRows.map((b) => {
                  const days = ageInDays(b.bill_date);
                  const bucket = ageBucket(days);
                  return (
                    <tr key={b.id} className={cn(b.status === 'Cleared' && 'opacity-60')}>
                      <td className="max-w-[260px]">
                        <button
                          type="button"
                          onClick={() => setSelectedId(b.id)}
                          className="block max-w-full truncate text-left font-medium text-foreground hover:text-primary hover:underline"
                          title={b.party_name}
                        >
                          {b.party_name}
                        </button>
                      </td>
                      <td className="whitespace-nowrap">{formatDate(b.bill_date)}</td>
                      <td className="whitespace-nowrap">{b.bill_ref}</td>
                      <td className="whitespace-nowrap text-right font-semibold tabular-nums">{money(b.pending_amount)}</td>
                      <td className="whitespace-nowrap">
                        {days == null ? '—' : (
                          <span className={cn('inline-flex rounded-full px-2 py-0.5 text-xs font-semibold', AGE_TONES[bucket])}>
                            {days}d
                          </span>
                        )}
                        {b.status === 'Cleared' ? (
                          <span className="ml-1.5 inline-flex rounded-full bg-muted px-2 py-0.5 text-xs font-semibold text-muted-foreground">Cleared</span>
                        ) : null}
                      </td>
                      <td className="max-w-[240px]">
                        {b.customer ? (
                          <button
                            type="button"
                            onClick={() => setSelectedId(b.id)}
                            className="group flex max-w-full items-center gap-1.5 text-left"
                            title="Change mapped customer"
                          >
                            <span className="min-w-0">
                              <span className="block truncate text-sm font-medium text-foreground">{b.customer.company_name}</span>
                              <span className="block text-xs text-muted-foreground">{b.customer.customer_id}</span>
                            </span>
                            <Pencil className="h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-0 group-hover:opacity-100" aria-hidden="true" />
                          </button>
                        ) : (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-8 border-amber-300 text-amber-800 hover:bg-amber-50"
                            onClick={() => setSelectedId(b.id)}
                          >
                            <Link2 className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                            Map customer
                          </Button>
                        )}
                      </td>
                      <td className="whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() => setSelectedId(b.id)}
                          className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
                          aria-label={`${b.attachments.length} attachments for ${b.bill_ref}`}
                        >
                          <Paperclip className="h-4 w-4" aria-hidden="true" />
                          {b.attachments.length}
                        </button>
                      </td>
                      <td className="text-right">
                        <Button type="button" size="sm" variant="outline" className="h-8" onClick={() => setSelectedId(b.id)}>
                          Open
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-4 py-3">
            <p className="text-sm text-muted-foreground" role="status" aria-live="polite">
              {(safePage - 1) * pageSize + 1}–{Math.min(safePage * pageSize, filtered.length)} of {filtered.length} {filtered.length === 1 ? 'bill' : 'bills'}
            </p>
            <div className="flex flex-wrap items-center gap-2" role="navigation" aria-label="Pagination">
              <SearchSelect
                value={String(pageSize)}
                onChange={(e) => setPageSize(Number(e.target.value))}
                aria-label="Rows per page"
                className="h-9 w-28 rounded-md border border-input bg-card px-2 text-sm"
              >
                {PAGE_SIZE_OPTIONS.map((n) => <option key={n} value={n}>{n} / page</option>)}
              </SearchSelect>
              <Button type="button" variant="outline" size="sm" disabled={safePage <= 1} onClick={() => setPage(safePage - 1)}>Previous</Button>
              <span className="text-sm text-muted-foreground">Page {safePage} of {totalPages}</span>
              <Button type="button" variant="outline" size="sm" disabled={safePage >= totalPages} onClick={() => setPage(safePage + 1)}>Next</Button>
            </div>
          </div>
        </Card>
      ) : hasFilters ? (
        <EmptyState
          icon={Search}
          title="No bills match your filters"
          description="Try a different search, or clear the filters to see every bill again."
          action={<Button type="button" variant="outline" onClick={clearFilters}>Clear search &amp; filters</Button>}
        />
      ) : (
        <EmptyState
          icon={Wallet}
          title={statusFilter === 'Cleared' ? 'No cleared bills' : 'No outstanding bills yet'}
          description={
            statusFilter === 'Cleared'
              ? 'Bills that disappear from a newer Tally export are listed here.'
              : 'Import the Tally “Bills Receivable / Pending Bills” Excel to load the outstanding balances.'
          }
          action={
            statusFilter === 'Cleared' ? null : (
              <Button type="button" onClick={() => importInputRef.current?.click()} disabled={importing}>
                <Upload className="mr-1.5 h-4 w-4" aria-hidden="true" />
                Import Excel
              </Button>
            )
          }
        />
      )}

      {selectedBill ? (
        <BillDialog
          key={selectedBill.id}
          bill={selectedBill}
          partyBillCount={partyBillCounts.get(normName(selectedBill.party_name)) || 1}
          customers={customers}
          attachmentTypes={attachmentTypes}
          onClose={() => setSelectedId(null)}
          onBillsChanged={mergeBills}
          onAttachmentsChanged={setBillAttachments}
        />
      ) : null}
    </div>
  );
};

export default Outstanding;
