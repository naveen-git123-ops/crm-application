import { SearchSelect } from '@/components/ui/search-select';
import React, { useState } from 'react';
import { ClipboardCheck, PackageCheck, Truck, UserCheck, Warehouse, Wrench } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { INPUT_CLASS } from '@/lib/serviceUtils';
import { cn } from '@/lib/utils';
import { FieldGrid, FormField, ReadRow } from '@/components/service/ServiceFields';
import {
  BomStage, FollowStage, OfferStage, StageCard, installationSteps,
} from '@/components/service/RepairFlow';

const today = () => new Date().toISOString().slice(0, 10);

const chip = (done, current) => cn(
  'rounded-full border px-2.5 py-0.5 text-xs font-medium',
  current && 'border-primary bg-primary/10 text-primary',
  !current && done && 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-300',
  !current && !done && 'border-border text-muted-foreground',
);

function useSave(onSave) {
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState([]);
  const run = async (check, value) => {
    const out = check();
    setProblems(out);
    if (out.length) return false;
    setBusy(true);
    try {
      await onSave(value);
      return true;
    } catch {
      return false; // the page shows the error
    } finally {
      setBusy(false);
    }
  };
  return { busy, problems, run };
}

/** Clickable step chips: finished steps and the current one can be opened. */
export function StepChips({ steps, currentIndex, active, onPick }) {
  return (
    <ol className="flex flex-wrap gap-1.5">
      {steps.map((step, index) => {
        const reachable = step.done || index <= currentIndex;
        return (
          <li key={step.id}>
            <button
              type="button"
              disabled={!reachable}
              onClick={() => onPick(step.id)}
              className={cn(chip(step.done, step.id === active), reachable ? 'cursor-pointer' : 'cursor-default')}
            >
              {index + 1}. {step.label}
            </button>
          </li>
        );
      })}
    </ol>
  );
}

export function Problems({ items }) {
  if (!items.length) return null;
  return (
    <div className="mb-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800" role="alert">
      {items.map((item) => <div key={item}>{item}</div>)}
    </div>
  );
}

export function Choice({ selected, onSelect, disabled, title, hint }) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onSelect}
      className={cn(
        'rounded-xl border-2 p-4 text-left transition-colors',
        selected ? 'border-primary bg-primary/5' : 'border-border hover:border-primary/40 hover:bg-muted/60',
      )}
    >
      <div className="font-semibold text-foreground">{title}</div>
      <p className="mt-1 text-sm text-muted-foreground">{hint}</p>
    </button>
  );
}

function AvailablePanel({ proc, canWork, onSave }) {
  const [value, setValue] = useState(proc.product_available ?? null);
  const { busy, problems, run } = useSave(onSave);
  return (
    <StageCard
      icon={Warehouse}
      title="Product available?"
      description="Is the product already available to install?"
      footer={canWork && (
        <Button
          className="min-w-[14rem]"
          disabled={busy || value == null}
          onClick={() => run(() => [], { product_available: value })}
        >
          {busy ? 'Saving…' : 'Save and continue'}
        </Button>
      )}
    >
      <Problems items={problems} />
      <div className="grid gap-3 md:grid-cols-2">
        <Choice disabled={!canWork} selected={value === true} onSelect={() => setValue(true)} title="Yes — product is available" hint="Go to the site visit and installation." />
        <Choice disabled={!canWork} selected={value === false} onSelect={() => setValue(false)} title="No — source from a vendor" hint="Select the vendor, then costing, offer, follow-up and receiving the product." />
      </div>
    </StageCard>
  );
}

function VendorPanel({ proc, vendors, canWork, done, onSave }) {
  const [editing, setEditing] = useState(!done);
  const [form, setForm] = useState({
    vendor_id: proc.vendor_id || '',
    quote_amount: proc.quote_amount || '',
    currency: proc.currency || 'INR',
    delivery_date: proc.delivery_date || '',
    notes: proc.notes || '',
  });
  const set = (key) => (value) => setForm((prev) => ({ ...prev, [key]: value }));
  const { busy, problems, run } = useSave(onSave);
  const vendor = vendors.find((item) => item.id === form.vendor_id);

  const save = async () => {
    const ok = await run(() => {
      const out = [];
      if (!form.vendor_id) out.push('Select a vendor');
      if (!(Number(form.quote_amount) > 0)) out.push('Enter the vendor price');
      return out;
    }, { ...form, vendor_name: vendor?.company_name || proc.vendor_name || '' });
    if (ok) setEditing(false);
  };

  return (
    <StageCard
      icon={Truck}
      title="Vendor selected"
      description="The product is not available, so choose the vendor and record their price."
      actions={canWork && !editing && <Button variant="outline" size="sm" onClick={() => setEditing(true)}>Edit</Button>}
      footer={canWork && editing && (
        <Button className="min-w-[14rem]" disabled={busy} onClick={save}>{busy ? 'Saving…' : 'Save vendor and continue'}</Button>
      )}
    >
      <Problems items={problems} />
      {editing && canWork ? (
        <div className="space-y-3">
          <div className="space-y-1">
            <label className="text-xs font-medium text-muted-foreground" htmlFor="inst-vendor">Vendor <span className="text-rose-600">*</span></label>
            <SearchSelect id="inst-vendor" className={INPUT_CLASS} value={form.vendor_id} onChange={(event) => set('vendor_id')(event.target.value)}>
              <option value="">Select vendor…</option>
              {vendors.map((item) => <option key={item.id} value={item.id}>{item.company_name}</option>)}
            </SearchSelect>
          </div>
          <FieldGrid>
            <FormField field={{ key: 'inst-price', label: 'Vendor price', type: 'number', required: true }} value={form.quote_amount} onChange={set('quote_amount')} />
            <FormField field={{ key: 'inst-currency', label: 'Currency', type: 'text' }} value={form.currency} onChange={set('currency')} />
            <FormField field={{ key: 'inst-delivery', label: 'Expected delivery', type: 'date' }} value={form.delivery_date} onChange={set('delivery_date')} />
            <FormField field={{ key: 'inst-notes', label: 'Vendor / pricing notes', type: 'textarea', wide: true }} value={form.notes} onChange={set('notes')} />
          </FieldGrid>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <ReadRow label="Vendor">{proc.vendor_name}</ReadRow>
          <ReadRow label="Vendor price">{proc.quote_amount ? `${proc.currency || 'INR'} ${Number(proc.quote_amount).toLocaleString('en-IN')}` : ''}</ReadRow>
          <ReadRow label="Expected delivery">{proc.delivery_date}</ReadRow>
          {proc.notes && <div className="sm:col-span-2"><ReadRow label="Notes">{proc.notes}</ReadRow></div>}
        </div>
      )}
    </StageCard>
  );
}

function ReceivedPanel({ proc, canWork, done, onSave }) {
  const [date, setDate] = useState(proc.received_date || today());
  const { busy, problems, run } = useSave(onSave);
  return (
    <StageCard
      icon={PackageCheck}
      title="Product received"
      description="Mark the product received once it has reached you. The site visit and installation open after this."
      footer={canWork && !done && (
        <Button
          className="min-w-[14rem]"
          disabled={busy}
          onClick={() => run(() => (date ? [] : ['Enter the date it was received']), { product_received: true, received_date: date })}
        >
          {busy ? 'Saving…' : 'Mark received and continue'}
        </Button>
      )}
    >
      <Problems items={problems} />
      {done ? (
        <ReadRow label="Received on">{proc.received_date || 'Yes'}</ReadRow>
      ) : (
        <FieldGrid>
          <FormField field={{ key: 'inst-received', label: 'Received on', type: 'date', required: true }} value={date} onChange={setDate} disabled={!canWork} />
        </FieldGrid>
      )}
    </StageCard>
  );
}

function SitePanel({ data, openTab }) {
  const insp = data.inspection || {};
  const ex = data.execution || {};
  const com = data.commissioning || {};
  return (
    <StageCard
      icon={Wrench}
      title="Site visit / installation"
      description="Inspect the site, install and commission the product."
      footer={(
        <div className="flex flex-wrap justify-center gap-2">
          <Button variant="outline" onClick={() => openTab('inspection')}>Open site inspection</Button>
          <Button onClick={() => openTab('worklog')}>Open installation and commissioning</Button>
        </div>
      )}
    >
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <ReadRow label="Site inspection">{insp.inspection_date ? `Done on ${insp.inspection_date}` : 'Not recorded'}</ReadRow>
        <ReadRow label="Installation">{ex.status || 'Not started'}</ReadRow>
        <ReadRow label="Commissioning">{com.status || 'Pending'}</ReadRow>
      </div>
    </StageCard>
  );
}

export function NoteCard({ icon, title, children }) {
  return (
    <StageCard icon={icon} title={title}>
      <p className="text-sm text-muted-foreground">{children}</p>
    </StageCard>
  );
}

/** The installation job on the Overview: one panel per step, in order. */
export function InstallationFlow({ ctx }) {
  const { detail, lookups, saveSection, canWork, openTab } = ctx;
  const s = detail.service;
  const data = detail.data || {};
  const proc = data.procurement || {};
  const pipeline = data.pipeline || {};
  const steps = installationSteps(s, data);
  const firstOpen = steps.findIndex((step) => !step.done);
  const currentIndex = firstOpen === -1 ? steps.length - 1 : firstOpen;
  const current = steps[currentIndex].id;
  const [picked, setPicked] = useState('');
  const pickedIndex = steps.findIndex((step) => step.id === picked);
  const active = picked && pickedIndex >= 0 && (steps[pickedIndex].done || pickedIndex <= currentIndex) ? picked : current;
  const done = (id) => Boolean(steps.find((step) => step.id === id)?.done);

  const saveProc = async (value) => {
    await saveSection('procurement', value);
    setPicked('');
  };
  const savePipeline = (key) => async (value) => {
    await saveSection('pipeline', { [key]: value });
    setPicked('');
  };

  return (
    <div className="space-y-4">
      <StepChips steps={steps} currentIndex={currentIndex} active={active} onPick={setPicked} />

      {active === 'assign' && (
        <NoteCard icon={UserCheck} title="Assign technician">
          {done('assign')
            ? `Assigned to ${s.assigned_name || 'the technician'}.`
            : 'Assign the technician in the Assign technician card on this page. The next step opens once someone is assigned.'}
        </NoteCard>
      )}
      {active === 'available' && <AvailablePanel key={active} proc={proc} canWork={canWork} onSave={saveProc} />}
      {active === 'vendor' && <VendorPanel key={active} proc={proc} vendors={lookups?.vendors || []} canWork={canWork} done={done('vendor')} onSave={saveProc} />}
      {active === 'bom' && <BomStage key={active} saved={pipeline.bom} canWork={canWork} onSave={savePipeline('bom')} />}
      {active === 'offer_revision' && <OfferStage key={active} saved={pipeline.offer_revision} canWork={canWork} onSave={savePipeline('offer_revision')} />}
      {active === 'follow_up' && <FollowStage key={active} saved={pipeline.follow_up} canWork={canWork} onSave={savePipeline('follow_up')} />}
      {active === 'received' && <ReceivedPanel key={active} proc={proc} canWork={canWork} done={done('received')} onSave={saveProc} />}
      {active === 'site' && <SitePanel data={data} openTab={openTab} />}
      {active === 'resolve' && (
        <NoteCard icon={ClipboardCheck} title="Resolve ticket">
          Use the Status card below to complete the request once installation and commissioning are done.
        </NoteCard>
      )}
    </div>
  );
}
