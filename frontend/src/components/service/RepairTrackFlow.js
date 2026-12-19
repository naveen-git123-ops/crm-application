import { SearchSelect } from '@/components/ui/search-select';
import React, { useState } from 'react';
import { ClipboardCheck, PackageCheck, PackageOpen, ShieldCheck, ShieldQuestion, Truck, UserCheck, Wrench } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { INPUT_CLASS } from '@/lib/serviceUtils';
import { FieldGrid, FormField, ReadRow } from '@/components/service/ServiceFields';
import { CLAIM_STATUSES, StageCard, repairTrackSteps } from '@/components/service/RepairFlow';
import { Choice, NoteCard, Problems, StepChips } from '@/components/service/InstallationFlow';

const today = () => new Date().toISOString().slice(0, 10);

/** One step of the track: a form that saves under repair_track[key] and shows as a summary afterwards. */
function StepForm({
  icon, title, description, fields, saved, defaults, button, canWork, vendors, onSave,
}) {
  const done = Boolean(saved?.saved);
  const [editing, setEditing] = useState(!done);
  const [form, setForm] = useState(() => {
    const start = {};
    fields.forEach((field) => { start[field.key] = saved?.[field.key] ?? defaults?.[field.key] ?? ''; });
    return start;
  });
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState([]);
  const set = (key) => (value) => setForm((prev) => ({ ...prev, [key]: value }));

  const save = async () => {
    const out = fields.filter((field) => field.required && !String(form[field.key] ?? '').trim()).map((field) => `${field.label} is required`);
    setProblems(out);
    if (out.length) return;
    const extra = {};
    const vendorField = fields.find((field) => field.type === 'vendor');
    if (vendorField) extra.vendor_name = vendors.find((item) => item.id === form[vendorField.key])?.company_name || saved?.vendor_name || '';
    setBusy(true);
    try {
      await onSave({ ...form, ...extra, saved: true });
      setEditing(false);
    } catch {
      /* the page shows the error */
    } finally {
      setBusy(false);
    }
  };

  const show = (field) => {
    if (field.type === 'vendor') return saved?.vendor_name;
    return saved?.[field.key];
  };

  return (
    <StageCard
      icon={icon}
      title={title}
      description={description}
      actions={canWork && done && !editing && <Button variant="outline" size="sm" onClick={() => setEditing(true)}>Edit</Button>}
      footer={canWork && editing && <Button className="min-w-[14rem]" disabled={busy} onClick={save}>{busy ? 'Saving…' : button}</Button>}
    >
      <Problems items={problems} />
      {editing && canWork ? (
        <FieldGrid>
          {fields.map((field) => (field.type === 'vendor' ? (
            <div key={field.key} className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground" htmlFor={`rt-${field.key}`}>
                {field.label}{field.required && <span className="text-rose-600"> *</span>}
              </label>
              <SearchSelect id={`rt-${field.key}`} className={INPUT_CLASS} value={form[field.key]} onChange={(event) => set(field.key)(event.target.value)}>
                <option value="">Select vendor…</option>
                {vendors.map((item) => <option key={item.id} value={item.id}>{item.company_name}</option>)}
              </SearchSelect>
            </div>
          ) : (
            <FormField
              key={field.key}
              field={{ key: `rt-${field.key}`, label: field.label, type: field.type || 'text', required: field.required, wide: field.wide }}
              value={form[field.key]}
              onChange={set(field.key)}
            />
          )))}
        </FieldGrid>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          {fields.map((field) => (
            <div key={field.key} className={field.wide ? 'sm:col-span-2' : undefined}>
              <ReadRow label={field.label}>{show(field)}</ReadRow>
            </div>
          ))}
        </div>
      )}
    </StageCard>
  );
}

function WarrantyPanel({ track, canWork, onSave }) {
  const info = track.warranty_info || {};
  const [value, setValue] = useState(track.in_warranty ?? null);
  const [form, setForm] = useState({
    invoice_no: info.invoice_no || '', warranty_until: info.warranty_until || '', notes: info.notes || '',
  });
  const [busy, setBusy] = useState(false);
  const set = (key) => (next) => setForm((prev) => ({ ...prev, [key]: next }));
  const save = async () => {
    setBusy(true);
    try {
      await onSave({ in_warranty: value, warranty_info: form });
    } catch {
      /* the page shows the error */
    } finally {
      setBusy(false);
    }
  };
  return (
    <StageCard
      icon={ShieldQuestion}
      title="Is the product in warranty?"
      description="In warranty: bring it from the client and send it to the vendor for a claim. Not in warranty: bring it to our warehouse and repair it."
      footer={canWork && <Button className="min-w-[14rem]" disabled={busy || value == null} onClick={save}>{busy ? 'Saving…' : 'Save and continue'}</Button>}
    >
      <div className="grid gap-3 md:grid-cols-2">
        <Choice disabled={!canWork} selected={value === true} onSelect={() => setValue(true)} title="Yes — in warranty" hint="Collect it from the client, then send it to the vendor for the warranty claim." />
        <Choice disabled={!canWork} selected={value === false} onSelect={() => setValue(false)} title="No — out of warranty" hint="Bring it to our warehouse and repair it ourselves." />
      </div>
      {value != null && (
        <div className="mt-4">
          <FieldGrid>
            <FormField field={{ key: 'rt-invoice', label: 'Invoice / warranty reference', type: 'text' }} value={form.invoice_no} onChange={set('invoice_no')} disabled={!canWork} />
            <FormField field={{ key: 'rt-until', label: 'Warranty valid until', type: 'date' }} value={form.warranty_until} onChange={set('warranty_until')} disabled={!canWork} />
            <FormField field={{ key: 'rt-wnotes', label: 'Notes', type: 'textarea', wide: true }} value={form.notes} onChange={set('notes')} disabled={!canWork} />
          </FieldGrid>
        </div>
      )}
    </StageCard>
  );
}

/** The claim is tracked by status updates, each kept with its date. It is done once repaired or replaced. */
function ClaimPanel({ track, canWork, onSave }) {
  const claim = track.claim || {};
  const updates = Array.isArray(claim.updates) ? claim.updates : [];
  const [form, setForm] = useState({ status: claim.status || 'Submitted', date: today(), notes: '' });
  const [busy, setBusy] = useState(false);
  const set = (key) => (next) => setForm((prev) => ({ ...prev, [key]: next }));
  const rejected = claim.status === 'Rejected';

  const save = async () => {
    setBusy(true);
    try {
      await onSave({ claim: { status: form.status, date: form.date, notes: form.notes, updates: [...updates, { status: form.status, date: form.date, notes: form.notes }] } });
      setForm((prev) => ({ ...prev, notes: '' }));
    } catch {
      /* the page shows the error */
    } finally {
      setBusy(false);
    }
  };

  return (
    <StageCard
      icon={ShieldCheck}
      title="Warranty claim"
      description="Add an update each time the vendor tells you something. This step is done once the product is repaired or replaced."
      footer={canWork && <Button className="min-w-[14rem]" disabled={busy || !form.date} onClick={save}>{busy ? 'Saving…' : 'Save update'}</Button>}
    >
      <div className="mb-3 text-sm">
        Current status: <span className="font-semibold text-foreground">{claim.status || 'Not updated yet'}</span>
      </div>
      <FieldGrid>
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground" htmlFor="rt-claim-status">Claim status</label>
          <SearchSelect id="rt-claim-status" className={INPUT_CLASS} value={form.status} disabled={!canWork} onChange={(event) => set('status')(event.target.value)}>
            {CLAIM_STATUSES.map((item) => <option key={item} value={item}>{item}</option>)}
          </SearchSelect>
        </div>
        <FormField field={{ key: 'rt-claim-date', label: 'Date', type: 'date', required: true }} value={form.date} onChange={set('date')} disabled={!canWork} />
        <FormField field={{ key: 'rt-claim-notes', label: 'What the vendor said', type: 'textarea', wide: true }} value={form.notes} onChange={set('notes')} disabled={!canWork} />
      </FieldGrid>
      {rejected && canWork && (
        <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          The vendor rejected the claim.
          <Button
            variant="outline"
            size="sm"
            className="ml-3"
            onClick={() => onSave({ in_warranty: false }).catch(() => {})}
          >
            Repair it ourselves (out of warranty)
          </Button>
        </div>
      )}
      {updates.length > 0 && (
        <ol className="mt-4 space-y-2 border-t border-border pt-3 text-sm">
          {[...updates].reverse().map((item, index) => (
            <li key={`${item.date}-${item.status}-${index}`} className="flex gap-3">
              <span className="w-24 shrink-0 text-xs text-muted-foreground">{item.date}</span>
              <span><span className="font-medium text-foreground">{item.status}</span>{item.notes ? ` — ${item.notes}` : ''}</span>
            </li>
          ))}
        </ol>
      )}
    </StageCard>
  );
}

/** The repair job on the Overview for a repair request: warranty first, then the steps for that route. */
export function RepairTrackFlow({ ctx }) {
  const { detail, lookups, saveSection, canWork } = ctx;
  const s = detail.service;
  const data = detail.data || {};
  const track = data.repair_track || {};
  const steps = repairTrackSteps(s, data);
  const firstOpen = steps.findIndex((step) => !step.done);
  const currentIndex = firstOpen === -1 ? steps.length - 1 : firstOpen;
  const current = steps[currentIndex].id;
  const [picked, setPicked] = useState('');
  const pickedIndex = steps.findIndex((step) => step.id === picked);
  const active = picked && pickedIndex >= 0 && (steps[pickedIndex].done || pickedIndex <= currentIndex) ? picked : current;
  const done = (id) => Boolean(steps.find((step) => step.id === id)?.done);
  const vendors = lookups?.vendors || [];
  const inWarranty = track.in_warranty === true;

  const save = async (value) => {
    await saveSection('repair_track', value);
    setPicked('');
  };
  const saveStep = (key) => (value) => save({ [key]: value });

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
      {active === 'warranty' && <WarrantyPanel key={active} track={track} canWork={canWork} onSave={save} />}
      {active === 'collected' && (
        <StepForm
          key={`${active}-${inWarranty}`}
          icon={PackageOpen}
          title={inWarranty ? 'Collected from client' : 'Brought to warehouse'}
          description={inWarranty
            ? 'Record when the product was collected from the client.'
            : 'Record when the product was brought from the client to our warehouse.'}
          fields={[
            { key: 'date', label: inWarranty ? 'Collected on' : 'Brought on', type: 'date', required: true },
            { key: 'by', label: inWarranty ? 'Collected by' : 'Brought by', type: 'text' },
            { key: 'condition', label: 'Condition of the product', type: 'textarea', wide: true },
            { key: 'notes', label: 'Notes', type: 'textarea', wide: true },
          ]}
          defaults={{ date: today(), by: s.assigned_name || '' }}
          saved={track.collected}
          button="Save and continue"
          canWork={canWork}
          vendors={vendors}
          onSave={saveStep('collected')}
        />
      )}
      {active === 'sent' && (
        <StepForm
          key={active}
          icon={Truck}
          title="Sent to vendor"
          description="Send the product to the vendor for the warranty claim and note the claim details."
          fields={[
            { key: 'date', label: 'Sent on', type: 'date', required: true },
            { key: 'vendor_id', label: 'Vendor', type: 'vendor', required: true },
            { key: 'claim_no', label: 'Claim / RMA number', type: 'text' },
            { key: 'courier', label: 'Courier / tracking no.', type: 'text' },
            { key: 'notes', label: 'Notes', type: 'textarea', wide: true },
          ]}
          defaults={{ date: today() }}
          saved={track.sent}
          button="Save and continue"
          canWork={canWork}
          vendors={vendors}
          onSave={saveStep('sent')}
        />
      )}
      {active === 'claim' && <ClaimPanel key={active} track={track} canWork={canWork} onSave={save} />}
      {active === 'from_vendor' && (
        <StepForm
          key={active}
          icon={PackageCheck}
          title="Received from vendor"
          description={`The vendor ${track.claim?.status === 'Replaced' ? 'replaced' : 'repaired'} the product. Record when it came back.`}
          fields={[
            { key: 'date', label: 'Received on', type: 'date', required: true },
            { key: 'condition', label: 'Condition / what was done', type: 'textarea', wide: true },
            { key: 'notes', label: 'Notes', type: 'textarea', wide: true },
          ]}
          defaults={{ date: today() }}
          saved={track.from_vendor}
          button="Save and continue"
          canWork={canWork}
          vendors={vendors}
          onSave={saveStep('from_vendor')}
        />
      )}
      {active === 'repair' && (
        <StepForm
          key={active}
          icon={Wrench}
          title="Repair work"
          description="The repair done in our warehouse."
          fields={[
            { key: 'start_date', label: 'Started on', type: 'date' },
            { key: 'end_date', label: 'Finished on', type: 'date', required: true },
            { key: 'work_done', label: 'Work done', type: 'textarea', required: true, wide: true },
            { key: 'parts_used', label: 'Parts used', type: 'textarea', wide: true },
            { key: 'cost', label: 'Repair cost (₹)', type: 'number' },
          ]}
          defaults={{ start_date: today(), end_date: today() }}
          saved={track.repair}
          button="Save and continue"
          canWork={canWork}
          vendors={vendors}
          onSave={saveStep('repair')}
        />
      )}
      {active === 'delivered' && (
        <StepForm
          key={active}
          icon={PackageCheck}
          title="Returned to client"
          description="Record the product going back to the client."
          fields={[
            { key: 'date', label: 'Returned on', type: 'date', required: true },
            { key: 'received_by', label: 'Received by', type: 'text', required: true },
            { key: 'notes', label: 'Notes', type: 'textarea', wide: true },
          ]}
          defaults={{ date: today(), received_by: s.contact_person || '' }}
          saved={track.delivered}
          button="Save and continue"
          canWork={canWork}
          vendors={vendors}
          onSave={saveStep('delivered')}
        />
      )}
      {active === 'resolve' && (
        <NoteCard icon={ClipboardCheck} title="Resolve ticket">
          Submit the final service report on the Service Report tab, then complete the request from the Status card below.
        </NoteCard>
      )}
    </div>
  );
}
