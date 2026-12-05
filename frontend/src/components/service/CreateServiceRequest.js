import React, { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { AlertCircle, CheckCircle2, ChevronLeft, ChevronRight, Search, User, UserPlus, Users } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { CUSTOMER_TYPE_COPY, serviceApi, uid } from '@/lib/serviceUtils';
import { cn } from '@/lib/utils';
import { FieldGrid, FormField } from '@/components/service/ServiceFields';

// The call only creates the request number. The site visit, MOM notes and the service
// (installation, or repair / troubleshoot) are done on the request itself.
const STEP_IDS = ['type', 'customer', 'call'];
const STEP_LABEL = { type: 'Customer type', customer: 'Customer', call: 'Call details' };

// Fields of a draft saved by an older version of this form, sent back unchanged so submitting it loses nothing.
const DRAFT_KEEP = [
  'service_type', 'product_category', 'product_name', 'product_model', 'serial_number', 'quantity', 'planned_date',
  'installation_requirements', 'lead_id', 'product_id', 'amc_id', 'problem_category',
];

function customerFromService(service) {
  if (!service?.customer_id) return null;
  return {
    id: service.customer_id,
    customer_id: service.customer_code,
    company_name: service.customer_name,
    contact_person_name: service.contact_person,
    phone: service.mobile,
    email: service.email,
    address_line: service.site_address,
    city: service.city,
    state: service.state,
    pincode: service.pincode,
  };
}

const blankDetails = {
  priority: 'Medium', contact_person: '', mobile: '', email: '', site_address: '', city: '',
  state: '', pincode: '', customer_notes: '', problem_description: '',
};

const blankCustomer = {
  company_name: '', contact_person_name: '', phone: '', email: '', address_line: '', city: '', state: '',
  pincode: '', gst_number: '',
};

const validMobile = (v) => {
  const digits = String(v || '').replace(/\D/g, '');
  return digits.length >= 7 && digits.length <= 15;
};

function errorList(err, fallback) {
  const detail = err?.response?.data?.detail;
  if (Array.isArray(detail)) return detail.map(String);
  return [getApiErrorMessage(err, fallback)];
}

function ChoiceRow({ selected, onSelect, title, subtitle }) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        'flex w-full items-start gap-3 rounded-lg border px-3 py-2 text-left text-sm transition-colors',
        selected ? 'border-primary bg-primary/5' : 'border-border bg-card hover:bg-muted',
      )}
    >
      <span className={cn('mt-0.5 h-4 w-4 shrink-0 rounded-full border', selected ? 'border-primary bg-primary ring-2 ring-primary/20' : 'border-input')} />
      <span className="min-w-0 flex-1">
        <span className="block font-medium text-foreground">{title}</span>
        {subtitle && <span className="block text-xs text-muted-foreground">{subtitle}</span>}
      </span>
    </button>
  );
}

export function CreateServiceRequest({ open, onClose, meta, onCreated, draftId = null }) {
  const [step, setStep] = useState(0);
  const [customerType, setCustomerType] = useState('');
  const [query, setQuery] = useState('');
  const [results, setResults] = useState([]);
  const [searching, setSearching] = useState(false);
  const [customer, setCustomer] = useState(null);
  const [newCustomerOpen, setNewCustomerOpen] = useState(false);
  const [newCustomer, setNewCustomer] = useState(blankCustomer);
  const [details, setDetails] = useState(blankDetails);
  const [draftService, setDraftService] = useState(null);
  const [errors, setErrors] = useState([]);
  const [busy, setBusy] = useState(false);
  const requestId = useRef(uid());
  const loadedDraft = useRef(null);

  const reset = useCallback(() => {
    setStep(0); setCustomerType(''); setQuery(''); setResults([]); setCustomer(null);
    setNewCustomerOpen(false); setNewCustomer(blankCustomer); setDetails(blankDetails);
    setDraftService(null); setErrors([]);
    requestId.current = uid();
    loadedDraft.current = null;
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    if (!draftId) {
      reset();
      return undefined;
    }
    if (loadedDraft.current === draftId) return undefined;
    let cancelled = false;
    (async () => {
      try {
        const detail = await serviceApi.get(`/service-requests/${draftId}`);
        if (cancelled) return;
        const service = detail.service || {};
        setCustomerType(service.customer_type || '');
        setCustomer(customerFromService(service));
        setDetails({
          priority: service.priority || 'Medium',
          contact_person: service.contact_person || '',
          mobile: service.mobile || '',
          email: service.email || '',
          site_address: service.site_address || '',
          city: service.city || '',
          state: service.state || '',
          pincode: service.pincode || '',
          customer_notes: service.customer_notes || '',
          problem_description: service.problem_description || '',
        });
        setDraftService(service);
        loadedDraft.current = service.id;
        setErrors([]);
        requestId.current = service.client_request_id || uid();
        setStep(STEP_IDS.length - 1);
      } catch (err) {
        if (!cancelled) setErrors(errorList(err, 'Could not open this draft'));
      }
    })();
    return () => { cancelled = true; };
  }, [open, draftId, reset]);

  const current = STEP_IDS[Math.min(step, STEP_IDS.length - 1)];

  useEffect(() => {
    if (!open || current !== 'customer' || newCustomerOpen) return undefined;
    setSearching(true);
    const timer = setTimeout(async () => {
      try {
        setResults(await serviceApi.get('/service/customers', { q: query }));
      } catch (err) {
        toast.error(getApiErrorMessage(err, 'Could not search customers'));
      } finally {
        setSearching(false);
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [open, current, query, newCustomerOpen]);

  const pickCustomer = (c) => {
    setCustomer(c);
    setDetails((prev) => ({
      ...prev,
      contact_person: c.contact_person_name || prev.contact_person || '',
      mobile: c.phone || prev.mobile || '',
      email: c.email || prev.email || '',
      site_address: c.address_line || prev.site_address || '',
      city: c.city || prev.city || '',
      state: c.state || prev.state || '',
      pincode: c.pincode || prev.pincode || '',
    }));
  };

  const createCustomer = async () => {
    setBusy(true);
    setErrors([]);
    try {
      const created = await serviceApi.post('/service/customers', newCustomer);
      toast.success(`Customer ${created.customer_id} added`);
      setNewCustomerOpen(false);
      setNewCustomer(blankCustomer);
      pickCustomer(created);
    } catch (err) {
      setErrors(errorList(err, 'Could not add the customer'));
    } finally {
      setBusy(false);
    }
  };

  const setDetail = (key) => (value) => setDetails((prev) => ({ ...prev, [key]: value }));

  const stepErrors = (id) => {
    const out = [];
    if (id === 'type' && !customerType) out.push('Choose New or Existing customer');
    if (id === 'customer' && !customer) out.push('Select a customer, or add a new one');
    if (id === 'call') {
      if (!details.contact_person.trim()) out.push('Name is required');
      if (!validMobile(details.mobile)) out.push('A valid phone number is required');
      if (!details.site_address.trim()) out.push('Address is required');
      if (details.pincode && !/^\d{6}$/.test(details.pincode)) out.push('PIN code must be 6 digits');
      if (details.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(details.email)) out.push('Email address is not valid');
      if (details.problem_description.trim().length < 5) out.push('Describe the problem the customer reported');
    }
    return out;
  };

  const next = () => {
    const problems = stepErrors(current);
    setErrors(problems);
    if (problems.length === 0) setStep((s) => Math.min(s + 1, STEP_IDS.length - 1));
  };

  const back = () => {
    setErrors([]);
    setStep((s) => Math.max(0, s - 1));
  };

  const submitExistingDraft = async (id) => {
    try {
      const submitted = await serviceApi.post(`/service-requests/${id}/submit`, {});
      if (submitted?.service?.status && submitted.service.status !== 'Draft') return submitted;
    } catch (err) {
      if (err?.response?.status && err.response.status !== 404) throw err;
    }
    const submitted = await serviceApi.post(`/service-requests/${id}/status`, { status: 'New' });
    if (submitted?.service?.status && submitted.service.status !== 'Draft') return submitted;
    throw new Error('The draft was saved, but it could not be submitted');
  };

  const submit = async () => {
    const problems = STEP_IDS.flatMap((id) => stepErrors(id));
    if (problems.length > 0) {
      setErrors(problems);
      return;
    }
    setBusy(true);
    setErrors([]);
    try {
      const existingId = draftService?.id || draftId || null;
      const kept = {};
      if (draftService) {
        DRAFT_KEEP.forEach((key) => { if (draftService[key] != null && draftService[key] !== '') kept[key] = draftService[key]; });
        if (draftService.service_types?.length) kept.service_types = draftService.service_types;
        if (draftService.product_types?.length) kept.product_types = draftService.product_types;
      }
      let detail = await serviceApi.post('/service-requests', {
        ...kept,
        ...details,
        customer_type: customerType,
        customer_id: customer.id,
        client_request_id: requestId.current,
        draft_id: existingId,
        save_as_draft: false,
      });
      if (detail?.service?.status === 'Draft') {
        detail = await submitExistingDraft(detail.service.id || existingId);
      }
      toast.success(`Service request ${detail.service.service_code} created`, {
        description: 'Open it from the list to start with the site visit.',
      });
      onCreated?.(detail.service.id, { draft: false, service: detail.service });
    } catch (err) {
      setErrors(errorList(err, 'Could not create the service request'));
    } finally {
      setBusy(false);
    }
  };

  const stepNo = STEP_IDS.indexOf(current);

  return (
    <Dialog open={open} onOpenChange={(value) => { if (!value && !busy) onClose(); }}>
      <DialogContent className="max-h-[92vh] max-w-3xl overflow-y-auto" data-testid="create-service-dialog">
        <DialogHeader>
          <DialogTitle>Create service request</DialogTitle>
          <DialogDescription className="sr-only">
            Step {stepNo + 1} of {STEP_IDS.length}: {STEP_LABEL[current]}
          </DialogDescription>
        </DialogHeader>

        <ol className="flex items-start pb-1">
          {STEP_IDS.map((id, idx) => {
            const done = idx < stepNo;
            const isCurrent = idx === stepNo;
            return (
              <li key={id} className="relative flex min-w-[4.5rem] flex-1 flex-col items-center text-center">
                {idx > 0 && (
                  <span
                    aria-hidden
                    className={cn('absolute right-1/2 top-3.5 h-0.5 w-full -translate-y-1/2', idx <= stepNo ? 'bg-emerald-500' : 'bg-border')}
                  />
                )}
                <span
                  className={cn(
                    'relative z-10 flex h-7 w-7 items-center justify-center rounded-full border-2 text-xs font-bold',
                    done && 'border-emerald-500 bg-emerald-500 text-white',
                    isCurrent && 'border-primary bg-primary text-primary-foreground ring-4 ring-primary/15',
                    !done && !isCurrent && 'border-border bg-card text-muted-foreground',
                  )}
                >
                  {done ? <CheckCircle2 className="h-4 w-4" /> : idx + 1}
                </span>
                <span className={cn('mt-1.5 px-1 text-[11px] leading-tight', isCurrent ? 'font-semibold text-foreground' : 'text-muted-foreground')}>
                  {STEP_LABEL[id]}
                </span>
              </li>
            );
          })}
        </ol>

        <div className="flex items-center justify-between gap-2 border-t border-border pt-4">
          <h3 className="text-base font-semibold text-foreground">{stepNo + 1}. {STEP_LABEL[current]}</h3>
          <span className="text-xs text-muted-foreground">Step {stepNo + 1} of {STEP_IDS.length}</span>
        </div>

        {errors.length > 0 && (
          <div className="flex gap-2 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-200" role="alert">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <ul className="space-y-0.5">{errors.map((e) => <li key={e}>{e}</li>)}</ul>
          </div>
        )}

        {current === 'type' && (
          <div className="grid gap-3 md:grid-cols-2">
            {['New', 'Existing'].map((type) => {
              const Icon = type === 'New' ? User : Users;
              const on = customerType === type;
              return (
                <button
                  key={type}
                  type="button"
                  onClick={() => { setCustomerType(type); setErrors([]); }}
                  className={cn(
                    'flex flex-col items-center gap-2 rounded-xl border-2 p-5 text-center transition-colors',
                    on ? 'border-primary bg-primary/5' : 'border-border hover:border-primary/40 hover:bg-muted/60',
                  )}
                >
                  <span className={cn('flex h-11 w-11 items-center justify-center rounded-full', on ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground')}>
                    <Icon className="h-5 w-5" />
                  </span>
                  <div className="text-base font-semibold text-foreground">{CUSTOMER_TYPE_COPY[type].title}</div>
                  <p className="text-sm text-muted-foreground">{CUSTOMER_TYPE_COPY[type].hint}</p>
                </button>
              );
            })}
          </div>
        )}

        {current === 'customer' && (
          <div className="space-y-4">
            {!customer && !newCustomerOpen && (
              <div className="space-y-2">
                <div className="flex gap-2">
                  <div className="relative flex-1">
                    <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                    <Input aria-label="Search customer name, ID, phone or contact" className="pl-8" placeholder="Search customer name, ID, phone or contact" value={query} onChange={(e) => setQuery(e.target.value)} autoFocus />
                  </div>
                  <Button variant="outline" onClick={() => { setNewCustomerOpen(true); setErrors([]); }}>
                    <UserPlus className="mr-1 h-4 w-4" />New customer
                  </Button>
                </div>
                {searching && <p className="text-xs text-muted-foreground">Searching…</p>}
                <div className="max-h-64 space-y-1.5 overflow-y-auto">
                  {results.map((c) => (
                    <ChoiceRow
                      key={c.id}
                      selected={false}
                      onSelect={() => pickCustomer(c)}
                      title={c.company_name}
                      subtitle={[c.customer_id, c.contact_person_name, c.phone, c.city].filter(Boolean).join(' · ')}
                    />
                  ))}
                  {!searching && results.length === 0 && <p className="text-sm text-muted-foreground">No customers match. Add a new customer instead.</p>}
                </div>
              </div>
            )}

            {newCustomerOpen && (
              <div className="space-y-3 rounded-lg border border-border p-3">
                <h4 className="text-sm font-semibold">New customer</h4>
                <p className="text-xs text-muted-foreground">This adds the customer to the Customers ledger. Duplicate names are not allowed.</p>
                <FieldGrid>
                  {[
                    { key: 'company_name', label: 'Company name', type: 'text', required: true },
                    { key: 'contact_person_name', label: 'Contact person', type: 'text' },
                    { key: 'phone', label: 'Mobile', type: 'text' },
                    { key: 'email', label: 'Email', type: 'text' },
                    { key: 'gst_number', label: 'GST number', type: 'text' },
                    { key: 'pincode', label: 'PIN code', type: 'text', maxLength: 6 },
                    { key: 'address_line', label: 'Address', type: 'text', wide: true },
                    { key: 'city', label: 'City', type: 'text' },
                    { key: 'state', label: 'State', type: 'text' },
                  ].map((field) => (
                    <FormField key={field.key} field={field} value={newCustomer[field.key]} onChange={(v) => setNewCustomer((p) => ({ ...p, [field.key]: v }))} />
                  ))}
                </FieldGrid>
                <div className="flex justify-end gap-2">
                  <Button variant="outline" onClick={() => { setNewCustomerOpen(false); setErrors([]); }} disabled={busy}>Cancel</Button>
                  <Button onClick={createCustomer} disabled={busy || !newCustomer.company_name.trim()}>
                    {busy ? 'Adding…' : 'Add customer'}
                  </Button>
                </div>
              </div>
            )}

            {customer && (
              <div className="flex items-start justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-3">
                <div>
                  <div className="flex items-center gap-1.5 text-sm font-semibold text-emerald-900">
                    <CheckCircle2 className="h-4 w-4" />{customer.company_name}
                  </div>
                  <div className="text-xs text-emerald-800">
                    {[customer.customer_id, customer.contact_person_name, customer.phone, customer.city].filter(Boolean).join(' · ')}
                  </div>
                  <p className="mt-2 text-xs text-emerald-900">Next, record what they said on the call.</p>
                </div>
                <Button variant="outline" size="sm" onClick={() => setCustomer(null)}>Change</Button>
              </div>
            )}
          </div>
        )}

        {current === 'call' && (
          <div className="space-y-4">
            <p className="text-sm text-muted-foreground">
              Write down the name, address, number and the problem in the customer&apos;s words. Creating the request gives it a service number; the site visit and the rest are done on the request.
            </p>
            <FieldGrid>
              <FormField field={{ key: 'contact_person', label: 'Name', type: 'text', required: true }} value={details.contact_person} onChange={setDetail('contact_person')} />
              <FormField field={{ key: 'mobile', label: 'Phone number', type: 'text', required: true }} value={details.mobile} onChange={setDetail('mobile')} />
              <FormField field={{ key: 'email', label: 'Email', type: 'text' }} value={details.email} onChange={setDetail('email')} />
              <FormField
                field={{ key: 'priority', label: 'Priority', type: 'select' }}
                value={details.priority}
                options={meta?.priorities || []}
                onChange={setDetail('priority')}
              />
              <FormField field={{ key: 'site_address', label: 'Address', type: 'textarea', required: true, wide: true }} value={details.site_address} onChange={setDetail('site_address')} />
              <FormField field={{ key: 'city', label: 'City', type: 'text' }} value={details.city} onChange={setDetail('city')} />
              <FormField field={{ key: 'state', label: 'State', type: 'text' }} value={details.state} onChange={setDetail('state')} />
              <FormField field={{ key: 'pincode', label: 'PIN code', type: 'text', maxLength: 6 }} value={details.pincode} onChange={setDetail('pincode')} />
              <FormField field={{ key: 'problem_description', label: 'Problem', type: 'textarea', required: true, wide: true }} value={details.problem_description} onChange={setDetail('problem_description')} />
              <FormField field={{ key: 'customer_notes', label: 'Notes', type: 'textarea', wide: true }} value={details.customer_notes} onChange={setDetail('customer_notes')} />
            </FieldGrid>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
          <Button variant="outline" onClick={current === 'type' ? onClose : back} disabled={busy}>
            {current === 'type' ? 'Cancel' : (<><ChevronLeft className="mr-1 h-4 w-4" />Back</>)}
          </Button>
          {current !== 'call' ? (
            <Button onClick={next} disabled={busy} className="min-w-[7rem]">Next<ChevronRight className="ml-1 h-4 w-4" /></Button>
          ) : (
            <Button onClick={submit} disabled={busy}>{busy ? 'Creating…' : 'Create service request'}</Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

export default CreateServiceRequest;
