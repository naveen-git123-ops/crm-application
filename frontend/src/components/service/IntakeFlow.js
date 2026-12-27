import React, { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Check, ClipboardList, MapPinned, NotebookPen, Pencil, Wrench } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { SITE_VISIT_ACK_CATEGORY, fmtDate, fmtDateTime, serviceApi } from '@/lib/serviceUtils';
import { cn } from '@/lib/utils';
import { FieldGrid, FormField, ReadRow, SectionCard } from '@/components/service/ServiceFields';
import { intakeSteps } from '@/components/service/RepairFlow';

const today = () => new Date().toISOString().slice(0, 10);

function errorText(err, fallback) {
  const detail = err?.response?.data?.detail;
  return Array.isArray(detail) ? detail.join('; ') : getApiErrorMessage(err, fallback);
}

function Choice({ selected, onSelect, title, subtitle }) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        'rounded-xl border-2 p-4 text-left transition-colors',
        selected ? 'border-primary bg-primary/5' : 'border-border hover:border-primary/40 hover:bg-muted/60',
      )}
    >
      <div className="text-base font-semibold text-foreground">{title}</div>
      <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>
    </button>
  );
}

function Summary({ icon: Icon, title, children, action }) {
  return (
    <div className="flex items-start gap-3 rounded-xl border border-border bg-card p-4 shadow-sm">
      <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-emerald-500 text-white">
        <Check className="h-4 w-4" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Icon className="h-4 w-4 text-muted-foreground" />{title}
        </div>
        <div className="mt-1 text-sm text-muted-foreground">{children}</div>
      </div>
      {action}
    </div>
  );
}

function Problems({ items }) {
  if (!items.length) return null;
  return (
    <div className="mb-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800" role="alert">
      {items.map((item) => <div key={item}>{item}</div>)}
    </div>
  );
}

/** Step 1: does this call need a site visit? */
function VisitPanel({ ctx, canRecord, onDone }) {
  const { detail, run } = ctx;
  const s = detail.service;
  const saved = detail.data?.intake?.site_visit_required;
  const [answer, setAnswer] = useState(typeof saved === 'boolean' ? saved : null);
  const [busy, setBusy] = useState(false);

  const save = async () => {
    setBusy(true);
    try {
      await run(() => serviceApi.post(`/service-requests/${s.id}/intake`, {
        site_visit_required: answer, answer_only: true,
      }), answer ? 'Site visit required' : 'No site visit needed');
      onDone();
    } catch {
      /* shown by run() */
    } finally {
      setBusy(false);
    }
  };

  return (
    <SectionCard title="Is a site visit required?" description="Choose Yes if someone has to go to the customer's site before the work is decided.">
      <div className="grid gap-3 md:grid-cols-2">
        <Choice selected={answer === true} onSelect={() => setAnswer(true)} title="Yes — site visit" subtitle="Record the visit details next, then the MOM notes." />
        <Choice selected={answer === false} onSelect={() => setAnswer(false)} title="No — no site visit" subtitle="Go straight to the MOM notes." />
      </div>
      {canRecord ? (
        <div className="mt-4 flex justify-center">
          <Button onClick={save} disabled={busy || answer == null} className="min-w-[12rem]">{busy ? 'Saving…' : 'Save and continue'}</Button>
        </div>
      ) : (
        <p className="mt-3 text-sm text-muted-foreground">A service coordinator records this step.</p>
      )}
    </SectionCard>
  );
}

/** Step 2 (only when a visit is needed): acknowledgement, the visit itself and what was found. */
function VisitDetailsPanel({ ctx, canRecord }) {
  const { detail, run, reload } = ctx;
  const s = detail.service;
  const intake = detail.data?.intake || {};
  const ack = intake.acknowledgement || {};
  const ackFiles = (detail.attachments || []).filter((file) => file.category === SITE_VISIT_ACK_CATEGORY);
  const [form, setForm] = useState({
    acknowledged: Boolean(ack.acknowledged),
    name: ack.name || s.contact_person || '',
    notes: ack.notes || '',
    site: ack.site || s.site_address || '',
    visit_date: intake.site_visit_date || today(),
    visited_by: intake.site_visited_by || '',
    findings: intake.site_visit_findings || '',
  });
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState([]);
  const set = (key) => (value) => setForm((prev) => ({ ...prev, [key]: value }));

  const save = async () => {
    const out = [];
    if (!form.acknowledged) out.push('Tick that the customer acknowledged the site visit');
    if (!form.name.trim()) out.push('Enter who acknowledged the site visit');
    if (!form.notes.trim()) out.push('Acknowledgement notes are required');
    if (!form.site.trim()) out.push('Enter the site where the acknowledgement was made');
    if (!file && ackFiles.length === 0) out.push('Attach the customer acknowledgement file');
    if (!form.visit_date) out.push('Enter the visit date');
    if (!form.findings.trim()) out.push('Write what was found on the visit');
    setProblems(out);
    if (out.length) return;
    setBusy(true);
    try {
      await run(() => serviceApi.post(`/service-requests/${s.id}/intake`, {
        site_visit_required: true,
        site_visit_acknowledgement: { acknowledged: true, name: form.name, notes: form.notes, site: form.site },
      }));
      if (file) {
        const upload = new FormData();
        upload.append('file', file);
        upload.append('category', SITE_VISIT_ACK_CATEGORY);
        upload.append('description', form.notes);
        try {
          await serviceApi.upload(`/service-requests/${s.id}/attachments`, upload);
        } catch (err) {
          toast.error(errorText(err, 'The acknowledgement file did not upload'));
          return;
        }
        setFile(null);
        await reload();
      }
      await run(() => serviceApi.post(`/service-requests/${s.id}/site-visit`, {
        findings: form.findings, visit_date: form.visit_date, visited_by: form.visited_by,
      }), 'Site visit saved');
    } catch {
      /* shown by run() */
    } finally {
      setBusy(false);
    }
  };

  return (
    <SectionCard title="Site visit details" description="Record the customer's agreement to the visit, then what was found on site.">
      <Problems items={problems} />
      <div className="space-y-3">
        <label className="flex items-start gap-2 text-sm text-foreground">
          <input type="checkbox" className="mt-0.5" checked={form.acknowledged} disabled={!canRecord} onChange={(event) => set('acknowledged')(event.target.checked)} />
          The customer acknowledged the site visit.
        </label>
        <FieldGrid>
          <FormField field={{ key: 'sv-ack-name', label: 'Acknowledged by', type: 'text', required: true }} value={form.name} onChange={set('name')} />
          <FormField field={{ key: 'sv-ack-notes', label: 'Acknowledgement notes', type: 'textarea', required: true, wide: true }} value={form.notes} onChange={set('notes')} />
          <FormField field={{ key: 'sv-ack-site', label: 'Site', type: 'text', required: true }} value={form.site} onChange={set('site')} />
        </FieldGrid>
        <div>
          <label className="block text-xs font-medium text-muted-foreground" htmlFor="sv-ack-file">
            Acknowledgement file <span className="text-rose-600">*</span>
          </label>
          <input id="sv-ack-file" type="file" className="mt-1 block w-full text-sm text-foreground" disabled={!canRecord} onChange={(event) => setFile(event.target.files?.[0] || null)} />
          {ackFiles.length > 0 && !file && <p className="mt-1 text-xs text-muted-foreground">On record: {ackFiles.map((item) => item.file_name).join(', ')}</p>}
        </div>
        <FieldGrid>
          <FormField field={{ key: 'sv-date', label: 'Visit date', type: 'date', required: true }} value={form.visit_date} onChange={set('visit_date')} />
          <FormField field={{ key: 'sv-by', label: 'Visited by', type: 'text' }} value={form.visited_by} onChange={set('visited_by')} />
          <FormField field={{ key: 'sv-findings', label: 'What was found on the visit', type: 'textarea', required: true, wide: true }} value={form.findings} onChange={set('findings')} />
        </FieldGrid>
      </div>
      {canRecord ? (
        <div className="mt-4 flex justify-center">
          <Button onClick={save} disabled={busy} className="min-w-[12rem]">{busy ? 'Saving…' : 'Save site visit and continue'}</Button>
        </div>
      ) : (
        <p className="mt-3 text-sm text-muted-foreground">A service coordinator records this step.</p>
      )}
    </SectionCard>
  );
}

/** Step 3: minutes of the meeting. */
function MomPanel({ ctx, canRecord, onSaved }) {
  const { detail, run } = ctx;
  const s = detail.service;
  const mom = detail.data?.intake?.mom || {};
  const [form, setForm] = useState({
    meeting_date: mom.meeting_date || today(),
    attendees: mom.attendees || '',
    notes: mom.notes || '',
  });
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState([]);
  const set = (key) => (value) => setForm((prev) => ({ ...prev, [key]: value }));

  const save = async () => {
    const out = [];
    if (!form.meeting_date) out.push('Enter the meeting date');
    if (form.notes.trim().length < 5) out.push('Write the MOM notes');
    setProblems(out);
    if (out.length) return;
    setBusy(true);
    try {
      await run(() => serviceApi.post(`/service-requests/${s.id}/mom`, form), 'MOM notes saved');
      onSaved?.();
    } catch {
      /* shown by run() */
    } finally {
      setBusy(false);
    }
  };

  return (
    <SectionCard title="MOM notes" description="Minutes of the meeting: what was discussed and agreed with the customer.">
      <Problems items={problems} />
      <FieldGrid>
        <FormField field={{ key: 'mom-date', label: 'Meeting date', type: 'date', required: true }} value={form.meeting_date} onChange={set('meeting_date')} />
        <FormField field={{ key: 'mom-attendees', label: 'Attendees', type: 'text' }} value={form.attendees} onChange={set('attendees')} />
        <FormField field={{ key: 'mom-notes', label: 'MOM notes', type: 'textarea', required: true, wide: true }} value={form.notes} onChange={set('notes')} />
      </FieldGrid>
      {canRecord ? (
        <div className="mt-4 flex justify-center">
          <Button onClick={save} disabled={busy} className="min-w-[12rem]">{busy ? 'Saving…' : 'Save MOM and continue'}</Button>
        </div>
      ) : (
        <p className="mt-3 text-sm text-muted-foreground">A service coordinator records this step.</p>
      )}
    </SectionCard>
  );
}

/**
 * Overview of a request that has no service type yet: call details, then the steps in order. Finished steps collapse to
 * a summary. `serviceStep` is the form that picks the service and saves it.
 */
export function IntakeFlow({ ctx, serviceStep, assignStep }) {
  const { detail, caps } = ctx;
  const s = detail.service;
  const intake = detail.data?.intake || {};
  const mom = intake.mom || {};
  const ack = intake.acknowledgement || {};
  const steps = intakeSteps(s, detail.data);
  const done = Object.fromEntries(steps.map((step) => [step.id, step.done]));
  const current = (steps.find((step) => !step.done) || steps[steps.length - 1]).id;
  const closed = ['Closed', 'Cancelled'].includes(s.status);
  const canRecord = Boolean(caps.coordinate) && !closed && (!detail.locked || caps.manage);
  const [changing, setChanging] = useState('');

  useEffect(() => { setChanging(''); }, [current]);

  return (
    <div className="space-y-4">
      <SectionCard title="Call details" description="Taken on the call that created this request.">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <ReadRow label="Service ID">{s.service_code}</ReadRow>
          <ReadRow label="Customer">{s.customer_name}</ReadRow>
          <ReadRow label="Customer type">{s.customer_type}</ReadRow>
          <ReadRow label="Name">{s.contact_person}</ReadRow>
          <ReadRow label="Phone">{s.mobile}</ReadRow>
          <ReadRow label="Request date">{fmtDate(s.request_date)}</ReadRow>
          <div className="md:col-span-3"><ReadRow label="Address">{[s.site_address, s.city, s.state, s.pincode].filter(Boolean).join(', ')}</ReadRow></div>
          <div className="md:col-span-3"><ReadRow label="Problem reported">{s.problem_description}</ReadRow></div>
          {s.customer_notes && <div className="md:col-span-3"><ReadRow label="Notes">{s.customer_notes}</ReadRow></div>}
        </div>
      </SectionCard>

      {done.visit && changing !== 'visit' && (
        <Summary
          icon={MapPinned}
          title="Site visit"
          action={canRecord && current !== 'service' && !intake.site_visit_done && (
            <Button variant="outline" size="sm" onClick={() => setChanging('visit')}>Change</Button>
          )}
        >
          {intake.site_visit_required ? 'Required' : 'Not required'}
          {intake.site_visit_required && ack.name ? ` · acknowledged by ${ack.name}` : ''}
          {intake.site_visit_required && ack.site ? ` · ${ack.site}` : ''}
        </Summary>
      )}
      {(current === 'visit' || changing === 'visit') && (
        <VisitPanel ctx={ctx} canRecord={canRecord} onDone={() => setChanging('')} />
      )}

      {intake.site_visit_required === true && done.visit_details && (
        <Summary icon={ClipboardList} title="Site visit details">
          {[intake.site_visit_date ? fmtDate(intake.site_visit_date) : fmtDateTime(intake.site_visit_done_at), intake.site_visited_by || intake.site_visit_done_by]
            .filter(Boolean).join(' · ')}
          {intake.site_visit_findings && <p className="mt-1 whitespace-pre-wrap text-foreground">{intake.site_visit_findings}</p>}
        </Summary>
      )}
      {current === 'visit_details' && changing !== 'visit' && <VisitDetailsPanel ctx={ctx} canRecord={canRecord} />}

      {done.mom && changing !== 'mom' && (
        <Summary
          icon={NotebookPen}
          title="MOM notes"
          action={canRecord && current === 'service' && (
            <Button variant="outline" size="sm" onClick={() => setChanging('mom')}><Pencil className="mr-1 h-3.5 w-3.5" />Edit</Button>
          )}
        >
          {[mom.meeting_date ? fmtDate(mom.meeting_date) : '', mom.attendees].filter(Boolean).join(' · ')}
          {mom.notes && <p className="mt-1 whitespace-pre-wrap text-foreground">{mom.notes}</p>}
        </Summary>
      )}
      {(current === 'mom' || changing === 'mom') && <MomPanel ctx={ctx} canRecord={canRecord} onSaved={() => setChanging('')} />}

      {done.assign && s.assigned_name && (
        <Summary icon={NotebookPen} title="Assigned engineer">{s.assigned_name}</Summary>
      )}
      {current === 'assign' && changing === '' && assignStep}

      {current === 'service' && changing === '' && (
        <>
          {!canRecord && (
            <p className="flex items-center gap-2 text-sm text-muted-foreground"><Wrench className="h-4 w-4" />A service coordinator chooses the service.</p>
          )}
          {serviceStep}
        </>
      )}
    </div>
  );
}
