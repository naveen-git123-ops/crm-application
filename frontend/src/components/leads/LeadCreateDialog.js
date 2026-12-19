import { SearchSelect } from '@/components/ui/search-select';
import React, { useEffect, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Check, ChevronsUpDown } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command';
import {
  LEAD_SOURCES,
  defaultLeadForm,
} from '@/lib/leadUtils';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { CgwMultiFilePicker, normalizeFileList } from '@/components/CgwMultiFilePicker';
import { LEAD_ATTACHMENT_ACCEPT, LEAD_ATTACHMENT_HINT } from '@/lib/leadAttachmentAccept';
import { cn } from '@/lib/utils';

const selectClass =
  'flex h-11 w-full rounded-lg border border-input bg-white px-4 py-2 text-sm text-foreground';

const labelClass = 'text-sm font-semibold text-foreground';

function customerSearchValue(customer) {
  return [
    customer?.company_name,
    customer?.customer_id,
    customer?.gst_number,
    customer?.city,
    customer?.phone,
    customer?.email,
  ]
    .filter(Boolean)
    .join(' ');
}

function SearchableCustomerSelect({ id, customers, value, onSelect, dialogOpen = true, placeholder = 'Select customer' }) {
  const [open, setOpen] = useState(false);
  const selected = customers.find((c) => c.id === value);

  useEffect(() => {
    if (!dialogOpen) setOpen(false);
  }, [dialogOpen]);

  return (
    <Popover open={open} onOpenChange={setOpen} modal>
      <PopoverTrigger asChild>
        <button
          id={id}
          type="button"
          role="combobox"
          aria-expanded={open}
          aria-controls="lead-customer-list"
          className={`${selectClass} items-center justify-between gap-2`}
        >
          <span className={cn('truncate', !selected && 'text-muted-foreground')}>
            {selected ? selected.company_name : placeholder}
          </span>
          <ChevronsUpDown className="h-4 w-4 shrink-0 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent
        className="z-[70] w-[var(--radix-popover-trigger-width)] p-0"
        align="start"
        onWheel={(e) => e.stopPropagation()}
      >
        <Command>
          <CommandInput placeholder="Search customer..." />
          <CommandList id="lead-customer-list">
            <CommandEmpty>No customer found.</CommandEmpty>
            <CommandGroup>
              {customers.map((customer) => (
                <CommandItem
                  key={customer.id}
                  value={`${customerSearchValue(customer)} ${customer.id}`}
                  onSelect={() => {
                    onSelect(customer);
                    setOpen(false);
                  }}
                >
                  <Check className={cn('h-4 w-4', value === customer.id ? 'opacity-100' : 'opacity-0')} />
                  <span className="flex min-w-0 flex-col">
                    <span className="truncate">{customer.company_name}</span>
                    {customer.customer_id ? (
                      <span className="font-mono text-xs text-muted-foreground">{customer.customer_id}</span>
                    ) : null}
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  );
}

export function LeadCreateDialog({
  open,
  onOpenChange,
  apiBase,
  authHeader,
  customers,
  vendors,
  assigneeOptions,
  onCreated,
}) {
  const [form, setForm] = useState(defaultLeadForm);
  const [customerId, setCustomerId] = useState('');
  const [vendorId, setVendorId] = useState('');
  const [customerContacts, setCustomerContacts] = useState([]);
  const [attachments, setAttachments] = useState([]);
  const [customSource, setCustomSource] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const reset = () => {
    setForm(defaultLeadForm());
    setCustomerId('');
    setVendorId('');
    setCustomerContacts([]);
    setAttachments([]);
    setCustomSource('');
  };

  const handleClose = (isOpen) => {
    if (!isOpen) reset();
    onOpenChange(isOpen);
  };

  const fetchContacts = async (id) => {
    try {
      const { data } = await axios.get(`${apiBase}/customers/${id}/contacts`, { headers: authHeader() });
      setCustomerContacts(data);
    } catch {
      setCustomerContacts([]);
    }
  };

  const submitLead = async () => {
    const resolvedSource =
      form.source === 'Other' ? customSource.trim() : (form.source || '').trim();
    if (!customerId) {
      toast.error('Please select a customer');
      return;
    }
    if (form.source === 'Other' && !resolvedSource) {
      toast.error('Please enter the source');
      return;
    }
    setSubmitting(true);
    try {
      const valueRaw = form.value;
      const payload = {
        contact_name: (form.contact_name || '').trim() || form.company,
        company: form.company,
        email: form.email,
        phone: form.phone || null,
        source: resolvedSource,
        status: 'New',
        value:
          valueRaw === '' || valueRaw == null || Number.isNaN(Number(valueRaw))
            ? null
            : Number(valueRaw),
        brief_of_enquiry: form.brief_of_enquiry || form.notes || null,
        assigned_to_employee_id: form.assigned_to_employee_id || null,
        assigned_to_name: form.assigned_to_name || null,
        enquiry_date: form.enquiry_date || null,
        otx_date_from: form.otx_date_from || form.enquiry_date || null,
        otx_date_to: form.otx_date_to || null,
        customer_id: customerId || null,
        category: null,
        sub_category: null,
        vendor_id: null,
        vendor_name: null,
        contacts: [],
      };
      const { data: created } = await axios.post(`${apiBase}/leads`, payload, { headers: authHeader() });
      const filesToUpload = normalizeFileList(attachments);
      if (filesToUpload.length && created?.id) {
        for (const file of filesToUpload) {
          const fd = new FormData();
          fd.append('file', file);
          await axios.post(`${apiBase}/leads/${created.id}/attachments`, fd, {
            headers: { ...authHeader(), 'Content-Type': 'multipart/form-data' },
          });
        }
      }
      toast.success('Enquiry created');
      handleClose(false);
      onCreated?.(created);
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Failed to create enquiry'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="max-w-lg bg-white rounded-xl border shadow-xl p-0 max-h-[90vh] overflow-y-auto">
        <div className="bg-gradient-to-r from-slate-900 to-indigo-900 text-white px-6 py-5 rounded-t-xl">
          <DialogHeader>
            <DialogTitle className="text-xl font-bold text-white tracking-tight">New enquiry</DialogTitle>
            <p className="text-slate-300 text-sm mt-1">Link a customer and capture enquiry details</p>
          </DialogHeader>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            submitLead();
          }}
          className="p-6 space-y-4 text-foreground"
        >
          <div className="space-y-2">
            <Label htmlFor="lead-customer" className={labelClass}>Customer *</Label>
            <SearchableCustomerSelect
              id="lead-customer"
              customers={customers}
              value={customerId}
              dialogOpen={open}
              onSelect={(cust) => {
                setCustomerId(cust.id);
                setForm((f) => ({
                  ...f,
                  company: cust.company_name,
                  phone: cust.phone || '',
                  email: cust.email || '',
                }));
                fetchContacts(cust.id);
              }}
            />
          </div>

          {customerContacts.length > 0 && (
            <div className="space-y-2">
              <Label htmlFor="lead-contact-person" className={labelClass}>Contact person</Label>
              <SearchSelect
                id="lead-contact-person"
                className={selectClass}
                defaultValue=""
                onChange={(e) => {
                  const c = customerContacts.find((x) => x.id === e.target.value);
                  if (c) {
                    setForm((f) => ({
                      ...f,
                      contact_name: c.contact_person_name,
                      phone: c.phone || f.phone,
                      email: c.email || f.email,
                    }));
                  }
                }}
              >
                <option value="">Optional</option>
                {customerContacts.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.contact_person_name}
                    {c.designation ? ` — ${c.designation}` : ''}
                  </option>
                ))}
              </SearchSelect>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="lead-company" className={labelClass}>Company</Label>
              <Input id="lead-company" value={form.company} readOnly className="h-11 bg-muted" />
            </div>
            <div className="space-y-2">
              <Label htmlFor="lead-contact-name" className={labelClass}>Contact name</Label>
              <Input
                id="lead-contact-name"
                value={form.contact_name}
                onChange={(e) => setForm({ ...form, contact_name: e.target.value })}
                className="h-11"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="lead-email" className={labelClass}>Email *</Label>
              <Input
                id="lead-email"
                type="email"
                required
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
                className="h-11"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="lead-phone" className={labelClass}>Phone</Label>
              <Input
                id="lead-phone"
                value={form.phone}
                onChange={(e) => setForm({ ...form, phone: e.target.value })}
                className="h-11"
              />
            </div>
          </div>

          <div className="space-y-2">
            <Label htmlFor="lead-source" className={labelClass}>Source</Label>
            <SearchSelect
              id="lead-source"
              value={form.source}
              onChange={(e) => {
                const next = e.target.value;
                setForm({ ...form, source: next });
                if (next !== 'Other') setCustomSource('');
              }}
              className={selectClass}
            >
              {LEAD_SOURCES.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </SearchSelect>
            {form.source === 'Other' && (
              <Input
                id="lead-source-other"
                value={customSource}
                onChange={(e) => setCustomSource(e.target.value)}
                placeholder="Type source"
                className="h-11 mt-2"
                required
              />
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="lead-assigned" className={labelClass}>Assigned to</Label>
              <SearchSelect
                id="lead-assigned"
                value={form.assigned_to_employee_id}
                onChange={(e) => {
                  const opt = assigneeOptions.find((o) => o.value === e.target.value);
                  setForm({
                    ...form,
                    assigned_to_employee_id: e.target.value,
                    assigned_to_name: opt ? opt.label.split(' (')[0] : '',
                  });
                }}
                className={selectClass}
              >
                <option value="">Unassigned</option>
                {assigneeOptions.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </SearchSelect>
            </div>
            <div className="space-y-2">
              <Label htmlFor="lead-enquiry-date" className={labelClass}>Enquiry date</Label>
              <Input
                id="lead-enquiry-date"
                type="date"
                value={form.enquiry_date}
                onChange={(e) => setForm({ ...form, enquiry_date: e.target.value })}
                className="h-11"
              />
            </div>
          </div>

          <div className="space-y-2">
            <Label htmlFor="lead-notes" className={labelClass}>Brief Of Enquiry</Label>
            <textarea
              id="lead-notes"
              value={form.brief_of_enquiry}
              onChange={(e) => setForm({ ...form, brief_of_enquiry: e.target.value })}
              rows={3}
              className="w-full rounded-lg border border-input px-3 py-2 text-sm resize-none"
            />
          </div>

          <CgwMultiFilePicker
            label="Attachment"
            accept={LEAD_ATTACHMENT_ACCEPT}
            hint={LEAD_ATTACHMENT_HINT}
            files={attachments}
            onChange={setAttachments}
            addLabel="Attach"
          />

          <div className="rounded-lg border border-border bg-muted/80 p-4 space-y-3">
            {/* <p className="text-sm font-semibold text-foreground">Enquiry validity (OTX)</p> */}
            {/* <p className="text-xs text-muted-foreground -mt-2">Optional — shown in the enquiry workflow step. If &quot;from&quot; is empty, enquiry date is used.</p> */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label htmlFor="lead-otx-from" className={labelClass}>
                  Enquiry Validity From <span className="font-normal text-muted-foreground"></span>
                </Label>
                <Input
                  id="lead-otx-from"
                  type="date"
                  value={form.otx_date_from}
                  onChange={(e) => setForm({ ...form, otx_date_from: e.target.value })}
                  className="h-11"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="lead-otx-to" className={labelClass}>
                  Enquiry Validity To <span className="font-normal text-muted-foreground"></span>
                </Label>
                <Input
                  id="lead-otx-to"
                  type="date"
                  value={form.otx_date_to}
                  onChange={(e) => setForm({ ...form, otx_date_to: e.target.value })}
                  className="h-11"
                />
              </div>
            </div>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={() => handleClose(false)} disabled={submitting}>
              Cancel
            </Button>
            <Button type="submit" className="bg-indigo-600 hover:bg-indigo-700 text-white" disabled={submitting}>
              Add enquiry
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
