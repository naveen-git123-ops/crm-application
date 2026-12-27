import React, { useState } from 'react';
import {
  Box, Calculator, Check, ClipboardList, FileSignature, Lock, MessageSquareText, PhoneCall, Trophy, Truck, Warehouse,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { FieldGrid, FormField, ReadRow } from '@/components/service/ServiceFields';
import {
  RepairOfferStep, RepairProductFields, RepairStockStep, RepairVendorStep, repairSupplyErrors, supplyFromDoc,
} from '@/components/service/RepairSupply';

const LATER = [
  { id: 'bom', label: 'BOM & costing', icon: Calculator },
  { id: 'offer_revision', label: 'Offer & revision', icon: FileSignature },
  { id: 'follow_up', label: 'Follow-up', icon: PhoneCall },
];

const COST_KEYS = ['material_cost', 'service_cost', 'other_cost'];

function money(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return '—';
  return `₹${amount.toLocaleString('en-IN', { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;
}

export function repairProgress(service, supply, pipeline) {
  const doc = pipeline && typeof pipeline === 'object' ? pipeline : {};
  const stages = [
    { id: 'product', label: 'Product', icon: Box },
    { id: 'stock', label: 'Stock', icon: Warehouse },
  ];
  if (supply.product_available === false) {
    stages.push({ id: 'vendor', label: 'Vendor', icon: Truck }, { id: 'offer', label: 'Offer to vendor', icon: ClipboardList });
  }
  stages.push(...LATER, { id: 'close', label: 'Won / Lost', icon: Trophy });
  const close = doc.close?.result === 'won' || doc.close?.result === 'lost' ? doc.close.result : '';
  const done = {
    product: Boolean(String(service.product_name || '').trim()),
    stock: supply.product_available === true || supply.product_available === false,
    vendor: Boolean(supply.vendor_id),
    offer: Number(supply.quote_amount) > 0,
    bom: Boolean(doc.bom?.saved),
    offer_revision: Boolean(doc.offer_revision?.saved),
    follow_up: Boolean(doc.follow_up?.saved),
    close: Boolean(close),
  };
  const current = stages.find((stage) => !done[stage.id])?.id || 'close';
  const finished = stages.filter((stage) => done[stage.id]).length;
  return {
    stages,
    done,
    current,
    close,
    percent: Math.round((finished / stages.length) * 100),
  };
}

/**
 * The steps every request starts with: site visit (Yes/No), the visit details when there is one, MOM notes, then the
 * service (installation for a new customer, repair or troubleshoot for an existing one). A request that already has a
 * service type predates these steps, so they count as done.
 */
export function intakeSteps(service, data) {
  const doc = data && typeof data === 'object' ? data : {};
  const intake = doc.intake && typeof doc.intake === 'object' ? doc.intake : {};
  const classified = Boolean(service.service_type);
  const visit = intake.site_visit_required;
  const steps = [{ id: 'visit', label: 'Site visit', done: classified || visit === true || visit === false }];
  if (visit === true) {
    steps.push({ id: 'visit_details', label: 'Site visit details', done: classified || Boolean(intake.site_visit_done) });
  }
  steps.push({ id: 'mom', label: 'MOM notes', done: classified || Boolean(intake.mom?.notes) });
  if (service.customer_type !== 'New') {
    steps.push({ id: 'assign', label: 'Assigned engineer', done: classified || Boolean(service.assigned_employee_id) });
  }
  steps.push({ id: 'service', label: service.customer_type === 'New' ? 'Installation' : 'Repair or troubleshoot', done: classified });
  return steps;
}

/**
 * Installation: assign the technician, is the product available? If not: vendor, BOM & costing, offer & revision,
 * follow-up and product received. Then the site visit / installation, then resolve.
 */
export function installationSteps(service, data) {
  const doc = data && typeof data === 'object' ? data : {};
  const proc = doc.procurement || {};
  const pipeline = doc.pipeline || {};
  const ex = doc.execution || {};
  const com = doc.commissioning || {};
  const steps = [
    { id: 'assign', label: 'Assign technician', done: Boolean(service.assigned_employee_id) },
    { id: 'available', label: 'Product available?', done: proc.product_available === true || proc.product_available === false },
  ];
  if (proc.product_available === false) {
    steps.push(
      { id: 'vendor', label: 'Vendor selected', done: Boolean(proc.vendor_id && proc.quote_amount) },
      { id: 'bom', label: 'BOM & costing', done: Boolean(pipeline.bom?.saved) },
      { id: 'offer_revision', label: 'Offer & revision', done: Boolean(pipeline.offer_revision?.saved) },
      { id: 'follow_up', label: 'Follow-up', done: Boolean(pipeline.follow_up?.saved) },
      { id: 'received', label: 'Product received', done: Boolean(proc.product_received) },
    );
  }
  steps.push(
    { id: 'site', label: 'Site visit / installation', done: ex.status === 'Completed' && com.status === 'Successful' },
    { id: 'resolve', label: 'Resolve ticket', done: ['Completed', 'Closed'].includes(service.status) },
  );
  return steps;
}

export const CLAIM_STATUSES = ['Submitted', 'Under review', 'Approved', 'Repaired', 'Replaced', 'Rejected'];
const CLAIM_DONE = ['Repaired', 'Replaced'];

/** Repair requests follow the warranty / warehouse track, unless they were already worked the on-site way. */
export function usesRepairTrack(service, data) {
  if (service.workflow !== 'repair') return false;
  const types = service.service_types?.length ? service.service_types : [service.service_type];
  if (types.some((item) => item === 'Repair and Troubleshooting' || item === 'Repair and Trouble shooting')) return false;
  const doc = data && typeof data === 'object' ? data : {};
  const warranty = doc.repair_track?.in_warranty;
  if (warranty === true || warranty === false) return true;
  const worked = (list) => (Array.isArray(list) ? list.length > 0 : Boolean(list && Object.keys(list).length));
  return !(worked(doc.troubleshooting) || worked(doc.work) || worked(doc.final_test));
}

function legacyRepairTrack(track) {
  if (track.arrival_mode === 'client' || track.arrival_mode === 'resoline') return false;
  const saved = (key) => Boolean(track[key]?.saved);
  return track.in_warranty === true || track.in_warranty === false || saved('collected') || saved('sent') || saved('repair');
}

export function isLegacyRepairTrack(data) {
  const track = data?.repair_track && typeof data.repair_track === 'object' ? data.repair_track : {};
  return legacyRepairTrack(track);
}

function legacyRepairTrackSteps(service, track) {
  const saved = (key) => Boolean(track[key]?.saved);
  const warranty = track.in_warranty;
  const steps = [
    { id: 'assign', label: 'Assign technician', done: Boolean(service.assigned_employee_id) },
    { id: 'warranty', label: 'In warranty?', done: warranty === true || warranty === false },
  ];
  if (warranty === true) {
    steps.push(
      { id: 'collected', label: 'Collected from client', done: saved('collected') },
      { id: 'sent', label: 'Sent to vendor', done: saved('sent') },
      { id: 'claim', label: 'Warranty claim', done: CLAIM_DONE.includes(track.claim?.status) },
      { id: 'from_vendor', label: 'Received from vendor', done: saved('from_vendor') },
    );
  } else if (warranty === false) {
    steps.push(
      { id: 'collected', label: 'Brought to warehouse', done: saved('collected') },
      { id: 'repair', label: 'Repair work', done: saved('repair') },
    );
  } else {
    steps.push({ id: 'collected', label: 'Collected from client', done: saved('collected') });
  }
  steps.push(
    { id: 'delivered', label: 'Returned to client', done: saved('delivered') },
    { id: 'resolve', label: 'Resolve ticket', done: ['Completed', 'Closed'].includes(service.status) },
  );
  return steps;
}

/**
 * Repair steps from the service flow: arrival, office inspection, warranty, standby, vendor, return.
 * Mirrors repair_track_steps() on the server. Jobs already on the earlier track keep that order.
 */
export function repairTrackSteps(service, data) {
  const doc = data && typeof data === 'object' ? data : {};
  const track = doc.repair_track || {};
  if (legacyRepairTrack(track)) return legacyRepairTrackSteps(service, track);
  const saved = (key) => Boolean(track[key]?.saved);
  const arrival = track.arrival_mode;
  const warranty = track.in_warranty;
  const standby = track.standby_required;
  const steps = [
    { id: 'arrival', label: 'Collect from client or Resoline', done: arrival === 'client' || arrival === 'resoline' },
  ];
  if (arrival === 'resoline') {
    steps.push({
      id: 'assign',
      label: 'Assign technician and schedule',
      done: Boolean(service.assigned_employee_id) && saved('schedule'),
    });
  }
  if (arrival === 'client' || arrival === 'resoline') {
    steps.push(
      { id: 'collection', label: arrival === 'client' ? 'Collection and received copy' : 'Product reached office', done: saved('collected') },
      { id: 'office', label: 'Office inspection', done: saved('office') },
    );
  }
  steps.push({ id: 'warranty', label: 'In warranty?', done: warranty === true || warranty === false });
  if (warranty === true) {
    const standbyDone = (standby === true || standby === false) && (standby === false || saved('standby'));
    steps.push(
      { id: 'standby', label: 'Stand by product', done: standbyDone },
      { id: 'sent', label: 'Sent to vendor', done: saved('sent') },
      { id: 'from_vendor', label: 'Received from vendor', done: saved('from_vendor') },
    );
  } else if (warranty === false) {
    steps.push(
      { id: 'sent', label: 'Sent to vendor', done: saved('sent') },
      { id: 'damage', label: 'Damage component details and price', done: saved('damage') },
      { id: 'expected', label: 'Expected date and time', done: saved('expected') },
      { id: 'quote', label: 'Generate service quote', done: saved('quote') },
      { id: 'quote_sent', label: 'Send quote to customer', done: saved('quote_sent') },
      { id: 'from_vendor', label: 'Received from vendor', done: saved('from_vendor') },
    );
  }
  if (warranty === true || warranty === false) {
    steps.push(
      { id: 'delivered', label: 'Returned to client', done: saved('delivered') },
      { id: 'resolve', label: 'Token close', done: ['Completed', 'Closed'].includes(service.status) },
    );
  }
  return steps;
}

/** Steps for requests that are not on the repair supply path. Mirrors progress_of() on the server. */
export function serviceSteps(service, data) {
  const first = intakeSteps(service, data);
  if (!service.service_type) return first;
  return [...first, ...workflowSteps(service, data)];
}

function workflowSteps(service, data) {
  const doc = data && typeof data === 'object' ? data : {};
  const finished = ['Completed', 'Closed'].includes(service.status);
  const assigned = Boolean(service.assigned_employee_id);
  if (service.workflow === 'installation') {
    return installationSteps(service, doc);
  }
  if (usesRepairTrack(service, doc)) return repairTrackSteps(service, doc);
  if (service.workflow === 'repair') {
    const entries = Array.isArray(doc.troubleshooting) ? doc.troubleshooting : [];
    return [
      { id: 'assign', label: 'Assigned engineer', done: assigned },
      { id: 'diagnose', label: 'Troubleshoot', done: entries.some((entry) => entry.fault_identified) && Boolean((doc.work || {}).repair_actions || (doc.work || {}).troubleshooting_performed) },
      { id: 'test', label: 'Testing / trial', done: (doc.final_test || {}).outcome === 'Passed' },
      { id: 'report', label: 'Generate service report', done: doc.report?.status === 'Submitted' || finished },
      { id: 'resolve', label: 'Token close', done: finished },
    ];
  }
  return [
    { id: 'assign', label: 'Assign technician', done: assigned },
    { id: 'work', label: 'Service visit', done: Boolean(doc.amc && Object.keys(doc.amc).length) },
    { id: 'resolve', label: 'Resolve ticket', done: finished },
  ];
}

const STEP_TABS = {
  installation: {
    assign: 'overview', available: 'overview', vendor: 'overview', bom: 'overview', offer_revision: 'overview',
    follow_up: 'overview', received: 'overview', site: 'inspection', resolve: 'overview',
  },
  repair: {
    assign: 'overview', diagnose: 'inspection', work: 'worklog', test: 'worklog', report: 'report', resolve: 'overview',
    warranty: 'overview', collected: 'overview', sent: 'overview', claim: 'overview', from_vendor: 'overview',
    repair: 'overview', delivered: 'overview', arrival: 'overview', collection: 'overview', office: 'overview',
    standby: 'overview', damage: 'overview', expected: 'overview', quote: 'overview', quote_sent: 'overview',
  },
  amc: { assign: 'overview', work: 'inspection', resolve: 'overview' },
};

/** The detail tab where a step from serviceSteps() is completed. */
export function tabForStep(workflow, stepId) {
  return (STEP_TABS[workflow] || STEP_TABS.amc)[stepId] || 'overview';
}

/** Circle stepper, the same look as the repair progress bar. With onOpen, steps open where they are completed. */
export function ProgressSteps({ steps, title = 'Request progress', onOpen }) {
  const currentIndex = Math.max(0, steps.findIndex((step) => !step.done));
  const allDone = steps.every((step) => step.done);
  const doneCount = steps.filter((step) => step.done).length;
  const percent = steps.length ? Math.round((doneCount / steps.length) * 100) : 0;
  const current = steps[currentIndex];
  return (
    <section className="rounded-xl border border-border bg-card p-4 shadow-sm">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          {title} · Now at <span className="font-semibold text-foreground">{allDone ? 'Done' : current?.label}</span>
        </p>
        <div className="flex items-center gap-3">
          {onOpen && !allDone && current && (
            <Button size="sm" onClick={() => onOpen(current)}>Next: {current.label}</Button>
          )}
          <span className="text-sm font-bold tabular-nums text-foreground">{percent}%</span>
        </div>
      </div>
      <div className="mb-4 h-2 overflow-hidden rounded-full bg-muted" aria-hidden>
        <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${percent}%` }} />
      </div>
      <ol className="flex items-start overflow-x-auto pb-1">
        {steps.map((step, index) => {
          const isCurrent = !allDone && index === currentIndex;
          const reachable = Boolean(onOpen) && (step.done || isCurrent);
          return (
            <li key={step.id} className="relative flex min-w-[5.5rem] flex-1 flex-col items-center">
              {index > 0 && (
                <span aria-hidden className={cn('absolute right-1/2 top-4 h-0.5 w-full -translate-y-1/2', step.done || isCurrent ? 'bg-emerald-500' : 'bg-border')} />
              )}
              <button
                type="button"
                disabled={!reachable}
                onClick={() => onOpen(step)}
                className={cn('relative z-10 flex flex-col items-center rounded-lg', reachable ? 'cursor-pointer hover:opacity-80' : 'cursor-default')}
              >
                <span
                  className={cn(
                    'relative z-10 flex h-8 w-8 items-center justify-center rounded-full border-2 text-xs font-bold',
                    step.done && 'border-emerald-500 bg-emerald-500 text-white',
                    isCurrent && 'border-primary bg-primary text-primary-foreground ring-4 ring-primary/20',
                    !step.done && !isCurrent && 'border-border bg-card text-muted-foreground',
                  )}
                >
                  {step.done ? <Check className="h-4 w-4" /> : !isCurrent ? <Lock className="h-3.5 w-3.5" /> : index + 1}
                </span>
                <span className={cn('mt-1.5 px-1 text-center text-xs leading-tight', isCurrent ? 'font-semibold text-foreground' : step.done ? 'text-foreground' : 'text-muted-foreground')}>
                  {step.label}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function RepairStepper({ progress, active, onOpen }) {
  const currentIndex = progress.stages.findIndex((stage) => stage.id === progress.current);
  return (
    <section className="rounded-xl border border-border bg-card p-4 shadow-sm">
      <div className="mb-2 flex items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          Now at <span className="font-semibold text-foreground">{progress.stages[currentIndex]?.label}</span>
          {progress.close && <span className="ml-1 font-semibold text-foreground">· Marked {progress.close === 'won' ? 'Won' : 'Lost'}</span>}
        </p>
        <span className="text-sm font-bold tabular-nums text-foreground">{progress.percent}%</span>
      </div>
      <div className="mb-4 h-2 overflow-hidden rounded-full bg-muted" aria-hidden>
        <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${progress.percent}%` }} />
      </div>
      <ol className="flex items-start overflow-x-auto pb-1">
        {progress.stages.map((stage, index) => {
          const done = progress.done[stage.id];
          const isCurrent = stage.id === progress.current && !done;
          const reachable = done || index <= currentIndex;
          const selected = active === stage.id;
          return (
            <li key={stage.id} className="relative flex min-w-[5.5rem] flex-1 flex-col items-center">
              {index > 0 && (
                <span
                  aria-hidden
                  className={cn('absolute right-1/2 top-4 h-0.5 w-full -translate-y-1/2', index <= currentIndex ? 'bg-emerald-500' : 'bg-border')}
                />
              )}
              <button
                type="button"
                onClick={() => reachable && onOpen(stage.id)}
                disabled={!reachable}
                aria-current={selected ? 'step' : undefined}
                className={cn(
                  'relative z-10 flex h-8 w-8 items-center justify-center rounded-full border-2 text-xs font-bold transition-all',
                  done && 'border-emerald-500 bg-emerald-500 text-white hover:bg-emerald-600',
                  isCurrent && 'border-primary bg-primary text-primary-foreground',
                  !reachable && 'cursor-not-allowed border-border bg-card text-muted-foreground',
                  selected && 'ring-4 ring-primary/20',
                )}
                title={stage.label}
              >
                {done ? <Check className="h-4 w-4" /> : !reachable ? <Lock className="h-3.5 w-3.5" /> : index + 1}
              </button>
              <span
                className={cn(
                  'mt-1.5 px-1 text-center text-xs leading-tight',
                  selected ? 'font-semibold text-foreground' : reachable ? 'text-foreground' : 'text-muted-foreground',
                )}
              >
                {stage.label}
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

export function StageCard({ icon: Icon, title, description, actions, children, footer }) {
  return (
    <section className="rounded-xl border border-border bg-card shadow-sm">
      <div className="flex items-start justify-between gap-3 border-b border-border px-5 py-4">
        <div className="flex items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <Icon className="h-[18px] w-[18px]" />
          </span>
          <div>
            <h3 className="text-base font-semibold text-foreground">{title}</h3>
            {description && <p className="text-xs text-muted-foreground">{description}</p>}
          </div>
        </div>
        {actions}
      </div>
      <div className="px-5 py-4">{children}</div>
      {footer && <div className="flex justify-center border-t border-border px-5 py-4">{footer}</div>}
    </section>
  );
}

function Line({ label, value, strong }) {
  return (
    <div className={cn('flex items-center justify-between gap-4 py-1.5 text-sm', strong && 'mt-1 border-t border-border pt-3 text-base font-bold')}>
      <span className={strong ? 'text-foreground' : 'text-muted-foreground'}>{label}</span>
      <span className="tabular-nums text-foreground">{value}</span>
    </div>
  );
}

export function RepairProgress({ ctx, sidebar }) {
  const { detail, saveSection, canWork } = ctx;
  const s = detail.service;
  const supply = supplyFromDoc(detail.data);
  const pipeline = detail.data?.pipeline || {};
  const progress = repairProgress(s, supply, pipeline);
  const [picked, setPicked] = useState('');
  const currentIndex = progress.stages.findIndex((stage) => stage.id === progress.current);
  const pickedIndex = progress.stages.findIndex((stage) => stage.id === picked);
  const active = picked && pickedIndex >= 0 && (progress.done[picked] || pickedIndex <= currentIndex) ? picked : progress.current;

  const save = async (value) => {
    await saveSection('pipeline', value);
    setPicked('');
  };

  const saveSupply = async (value) => {
    await saveSection('supply', value);
    setPicked('');
  };

  return (
    <div className="space-y-4">
      <RepairStepper progress={progress} active={active} onOpen={setPicked} />
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <StagePanel
            key={active}
            stage={active}
            service={s}
            supply={supply}
            pipeline={pipeline}
            canWork={canWork}
            done={progress.done[active]}
            onSave={save}
            onSaveSupply={saveSupply}
          />
          {detail.locked && (
            <div className="flex items-center gap-2 rounded-xl border border-border bg-muted/60 px-4 py-3 text-sm text-foreground">
              <Lock className="h-4 w-4 shrink-0" />
              Request {s.status.toLowerCase()}. {ctx.caps.manage ? 'You can still change it as a service manager; every change needs a reason.' : 'Only a service manager can change it; every change needs a reason.'}
            </div>
          )}
        </div>
        <aside className="space-y-4">{sidebar}</aside>
      </div>
    </div>
  );
}

const SUPPLY_STAGES = {
  product: { icon: Box, title: 'Product', description: 'The product to repair or supply.', button: 'Save product and continue' },
  stock: { icon: Warehouse, title: 'Stock', description: 'Is the product already in stock?', button: 'Save stock and continue' },
  vendor: { icon: Truck, title: 'Vendor', description: 'Not in stock — choose the vendor to source it from.', button: 'Save vendor and continue' },
  offer: { icon: ClipboardList, title: 'Offer to vendor', description: 'The inquiry sent to the vendor and the quote that came back.', button: 'Save vendor offer and continue' },
};

function SupplyStage({ stage, service, supply, canWork, done, onSave }) {
  const config = SUPPLY_STAGES[stage];
  const [editing, setEditing] = useState(!done);
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState([]);
  const [product, setProduct] = useState(() => ({
    product_name: service.product_name || '',
    product_model: service.product_model || '',
    serial_number: service.serial_number || '',
    quantity: service.quantity || '1',
    product_category: service.product_category || '',
    specification: supply.specification || '',
  }));
  const [draft, setDraft] = useState(supply);
  const change = (patch) => setDraft((prev) => ({ ...prev, ...patch }));

  const payload = () => {
    if (stage === 'product') return { product };
    if (stage === 'stock') {
      return {
        product_available: draft.product_available,
        stock_item_id: draft.stock_item_id,
        stock_item_name: draft.stock_item_name,
        available_qty: draft.available_qty,
      };
    }
    if (stage === 'vendor') {
      return { vendor_id: draft.vendor_id, vendor_name: draft.vendor_name, offer: { vendor_email: draft.vendor_email } };
    }
    return {
      offer: {
        inquiry_date: draft.inquiry_date,
        vendor_email: draft.vendor_email,
        remarks: draft.remarks,
        quote_amount: draft.quote_amount,
        currency: draft.currency || 'INR',
        delivery_date: draft.delivery_date,
        warranty: draft.warranty,
        technical_notes: draft.technical_notes,
      },
    };
  };

  const save = async () => {
    const problems = stage === 'product'
      ? repairSupplyErrors('classify', product, draft)
      : repairSupplyErrors(stage, { quantity: service.quantity }, draft);
    if (problems.length) {
      setErrors(problems);
      return;
    }
    setErrors([]);
    setBusy(true);
    try {
      await onSave(payload());
      setEditing(false);
    } catch {
      /* the page shows the error */
    } finally {
      setBusy(false);
    }
  };

  const inStock = supply.product_available === true;
  return (
    <StageCard
      icon={config.icon}
      title={config.title}
      description={config.description}
      actions={canWork && !editing && <Button variant="outline" size="sm" onClick={() => setEditing(true)}>Edit</Button>}
      footer={canWork && editing && (
        <Button onClick={save} disabled={busy} className="min-w-[14rem]">{busy ? 'Saving…' : config.button}</Button>
      )}
    >
      {errors.length > 0 && (
        <div className="mb-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800" role="alert">
          {errors.map((item) => <div key={item}>{item}</div>)}
        </div>
      )}
      {editing && canWork ? (
        <>
          {stage === 'product' && <RepairProductFields classify={product} onChange={(patch) => setProduct((prev) => ({ ...prev, ...patch }))} />}
          {stage === 'stock' && <RepairStockStep supply={draft} quantity={service.quantity} onChange={change} />}
          {stage === 'vendor' && <RepairVendorStep supply={draft} onChange={change} />}
          {stage === 'offer' && <RepairOfferStep supply={draft} onChange={change} />}
        </>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          {stage === 'product' && (
            <>
              <ReadRow label="Product">{[service.product_name, service.product_model].filter(Boolean).join(' · ')}</ReadRow>
              <ReadRow label="Quantity">{service.quantity}</ReadRow>
              <ReadRow label="Serial number">{service.serial_number}</ReadRow>
              <ReadRow label="Category">{service.product_category}</ReadRow>
              {supply.specification && <div className="sm:col-span-2"><ReadRow label="Specification">{supply.specification}</ReadRow></div>}
            </>
          )}
          {stage === 'stock' && (
            <>
              <ReadRow label="Stock">
                {supply.product_available == null ? 'Not answered' : (
                  <span className={cn('inline-flex rounded-full border px-2 py-0.5 text-xs font-semibold', inStock ? 'border-emerald-200 bg-emerald-50 text-emerald-800' : 'border-amber-200 bg-amber-50 text-amber-800')}>
                    {inStock ? 'In stock' : 'Not in stock'}
                  </span>
                )}
              </ReadRow>
              {inStock && <ReadRow label="Stock item">{supply.stock_item_name}</ReadRow>}
              {inStock && supply.available_qty != null && <ReadRow label="Available quantity">{supply.available_qty}</ReadRow>}
            </>
          )}
          {stage === 'vendor' && (
            <>
              <ReadRow label="Vendor">{supply.vendor_name}</ReadRow>
              <ReadRow label="Email">{supply.vendor_email}</ReadRow>
            </>
          )}
          {stage === 'offer' && (
            <>
              <ReadRow label="Inquiry date">{supply.inquiry_date}</ReadRow>
              <ReadRow label="Vendor offer">{supply.quote_amount ? `${supply.currency || 'INR'} ${Number(supply.quote_amount).toLocaleString('en-IN')}` : ''}</ReadRow>
              <ReadRow label="Expected delivery">{supply.delivery_date}</ReadRow>
              <ReadRow label="Warranty">{supply.warranty}</ReadRow>
              {supply.remarks && <div className="sm:col-span-2"><ReadRow label="Remarks">{supply.remarks}</ReadRow></div>}
              {supply.technical_notes && <div className="sm:col-span-2"><ReadRow label="Technical notes">{supply.technical_notes}</ReadRow></div>}
            </>
          )}
        </div>
      )}
    </StageCard>
  );
}

function StagePanel({ stage, service, supply, pipeline, canWork, done, onSave, onSaveSupply }) {
  if (SUPPLY_STAGES[stage]) {
    return <SupplyStage stage={stage} service={service} supply={supply} canWork={canWork} done={done} onSave={onSaveSupply} />;
  }
  if (stage === 'bom') return <BomStage saved={pipeline.bom} canWork={canWork} onSave={(value) => onSave({ bom: value })} />;
  if (stage === 'offer_revision') return <OfferStage saved={pipeline.offer_revision} canWork={canWork} onSave={(value) => onSave({ offer_revision: value })} />;
  if (stage === 'follow_up') return <FollowStage saved={pipeline.follow_up} canWork={canWork} onSave={(value) => onSave({ follow_up: value })} />;
  return <CloseStage saved={pipeline.close} canWork={canWork} onSave={(value) => onSave({ close: value })} />;
}

function useStageForm(saved, initial) {
  const [editing, setEditing] = useState(!saved?.saved);
  const [form, setForm] = useState(initial);
  const [busy, setBusy] = useState(false);
  const set = (key) => (value) => setForm((prev) => ({ ...prev, [key]: value }));
  const run = async (fn) => {
    setBusy(true);
    try {
      await fn();
      setEditing(false);
    } catch {
      /* shown by the caller */
    } finally {
      setBusy(false);
    }
  };
  return { editing, setEditing, form, set, busy, run };
}

function EditButton({ show, onClick }) {
  if (!show) return null;
  return <Button variant="outline" size="sm" onClick={onClick}>Edit</Button>;
}

export function BomStage({ saved, canWork, onSave }) {
  const stage = useStageForm(saved, {
    material_cost: saved?.material_cost ?? '',
    service_cost: saved?.service_cost ?? '',
    other_cost: saved?.other_cost ?? '',
    notes: saved?.notes || '',
  });
  const { form, set, editing } = stage;
  const total = COST_KEYS.reduce((sum, key) => sum + (Number(form[key]) || 0), 0);
  return (
    <StageCard
      icon={Calculator}
      title="BOM & costing"
      description="Material, service and other cost for this job."
      actions={<EditButton show={canWork && !editing} onClick={() => stage.setEditing(true)} />}
      footer={canWork && editing && (
        <Button onClick={() => stage.run(() => onSave({ ...form, total, saved: true }))} disabled={stage.busy} className="min-w-[14rem]">
          {stage.busy ? 'Saving…' : 'Save costing and continue'}
        </Button>
      )}
    >
      {editing ? (
        <FieldGrid>
          <FormField field={{ key: 'material_cost', label: 'Material cost (₹)', type: 'number' }} value={form.material_cost} onChange={set('material_cost')} />
          <FormField field={{ key: 'service_cost', label: 'Service cost (₹)', type: 'number' }} value={form.service_cost} onChange={set('service_cost')} />
          <FormField field={{ key: 'other_cost', label: 'Other cost (₹)', type: 'number' }} value={form.other_cost} onChange={set('other_cost')} />
          <div className="flex items-end justify-between rounded-lg bg-muted/60 px-3 py-2">
            <span className="text-sm font-semibold text-foreground">Total cost</span>
            <span className="text-lg font-bold tabular-nums text-foreground">{money(total)}</span>
          </div>
          <FormField field={{ key: 'bom-notes', label: 'Notes', type: 'textarea', wide: true }} value={form.notes} onChange={set('notes')} />
        </FieldGrid>
      ) : (
        <div className="max-w-md">
          <Line label="Material cost" value={money(form.material_cost || 0)} />
          <Line label="Service cost" value={money(form.service_cost || 0)} />
          <Line label="Other cost" value={money(form.other_cost || 0)} />
          <Line label="Total cost" value={money(total)} strong />
          {form.notes && <div className="mt-4"><ReadRow label="Notes">{form.notes}</ReadRow></div>}
        </div>
      )}
    </StageCard>
  );
}

export function OfferStage({ saved, canWork, onSave }) {
  const stage = useStageForm(saved, {
    amount: saved?.amount ?? '',
    revision: saved?.revision || '1',
    offer_date: saved?.offer_date || '',
    valid_until: saved?.valid_until || '',
    notes: saved?.notes || '',
  });
  const { form, set, editing } = stage;
  const ready = Number(form.amount) > 0;
  return (
    <StageCard
      icon={FileSignature}
      title="Offer & revision"
      description="The offer sent to the customer after costing."
      actions={<EditButton show={canWork && !editing} onClick={() => stage.setEditing(true)} />}
      footer={canWork && editing && (
        <Button onClick={() => stage.run(() => onSave({ ...form, saved: true }))} disabled={stage.busy || !ready} className="min-w-[14rem]">
          {stage.busy ? 'Saving…' : 'Save offer and continue'}
        </Button>
      )}
    >
      {editing ? (
        <FieldGrid>
          <FormField field={{ key: 'offer-amount', label: 'Offer amount (₹)', type: 'number', required: true }} value={form.amount} onChange={set('amount')} />
          <FormField field={{ key: 'offer-rev', label: 'Revision', type: 'text' }} value={form.revision} onChange={set('revision')} />
          <FormField field={{ key: 'offer_date', label: 'Offer date', type: 'date' }} value={form.offer_date} onChange={set('offer_date')} />
          <FormField field={{ key: 'valid_until', label: 'Valid until', type: 'date' }} value={form.valid_until} onChange={set('valid_until')} />
          <FormField field={{ key: 'offer-notes', label: 'Revision notes', type: 'textarea', wide: true }} value={form.notes} onChange={set('notes')} />
        </FieldGrid>
      ) : (
        <div className="max-w-md">
          <Line label="Offer amount" value={money(form.amount)} strong />
          <Line label="Revision" value={form.revision || '—'} />
          <Line label="Offer date" value={form.offer_date || '—'} />
          <Line label="Valid until" value={form.valid_until || '—'} />
          {form.notes && <div className="mt-4"><ReadRow label="Notes">{form.notes}</ReadRow></div>}
        </div>
      )}
    </StageCard>
  );
}

export function FollowStage({ saved, canWork, onSave }) {
  const stage = useStageForm(saved, {
    follow_up_date: saved?.follow_up_date || '',
    next_date: saved?.next_date || '',
    notes: saved?.notes || '',
  });
  const { form, set, editing } = stage;
  const ready = Boolean(String(form.notes || '').trim() || form.follow_up_date);
  return (
    <StageCard
      icon={PhoneCall}
      title="Follow-up"
      description="What was discussed with the customer, and when to check again."
      actions={<EditButton show={canWork && !editing} onClick={() => stage.setEditing(true)} />}
      footer={canWork && editing && (
        <Button onClick={() => stage.run(() => onSave({ ...form, saved: true }))} disabled={stage.busy || !ready} className="min-w-[14rem]">
          {stage.busy ? 'Saving…' : 'Save follow-up and continue'}
        </Button>
      )}
    >
      {editing ? (
        <FieldGrid>
          <FormField field={{ key: 'follow_up_date', label: 'Follow-up date', type: 'date' }} value={form.follow_up_date} onChange={set('follow_up_date')} />
          <FormField field={{ key: 'next_date', label: 'Next follow-up', type: 'date' }} value={form.next_date} onChange={set('next_date')} />
          <FormField field={{ key: 'follow-notes', label: 'Notes', type: 'textarea', wide: true }} value={form.notes} onChange={set('notes')} />
        </FieldGrid>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <ReadRow label="Follow-up date">{form.follow_up_date}</ReadRow>
          <ReadRow label="Next follow-up">{form.next_date}</ReadRow>
          <div className="sm:col-span-2"><ReadRow label="Notes">{form.notes}</ReadRow></div>
        </div>
      )}
    </StageCard>
  );
}

function CloseStage({ saved, canWork, onSave }) {
  const [result, setResult] = useState(saved?.result || '');
  const [reason, setReason] = useState(saved?.reason || '');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await onSave({ result, reason, saved: true });
    } catch {
      /* shown by the caller */
    } finally {
      setBusy(false);
    }
  };
  return (
    <StageCard
      icon={Trophy}
      title="Won / Lost"
      description="Close the repair once the customer has decided."
      footer={canWork && (
        <Button onClick={save} disabled={busy || !result} variant={result === 'lost' ? 'destructive' : 'default'} className="min-w-[14rem]">
          {busy ? 'Saving…' : result === 'lost' ? 'Mark as lost' : 'Mark as won'}
        </Button>
      )}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        {[
          { id: 'won', label: 'Won', hint: 'The customer accepted the offer.' },
          { id: 'lost', label: 'Lost', hint: 'The customer did not go ahead.' },
        ].map((option) => (
          <button
            key={option.id}
            type="button"
            disabled={!canWork}
            onClick={() => setResult(option.id)}
            className={cn(
              'rounded-xl border-2 p-4 text-left transition-colors',
              result === option.id
                ? option.id === 'won' ? 'border-emerald-500 bg-emerald-50 dark:bg-emerald-950/30' : 'border-rose-500 bg-rose-50 dark:bg-rose-950/30'
                : 'border-border hover:bg-muted/60',
            )}
          >
            <div className="font-semibold text-foreground">{option.label}</div>
            <p className="mt-1 text-sm text-muted-foreground">{option.hint}</p>
          </button>
        ))}
      </div>
      <div className="mt-4">
        <FormField field={{ key: 'close-reason', label: result === 'lost' ? 'Why was it lost?' : 'Notes', type: 'textarea', wide: true }} value={reason} onChange={setReason} disabled={!canWork} />
      </div>
    </StageCard>
  );
}

export function SideCard({ icon: Icon = MessageSquareText, title, actions, children }) {
  return (
    <section className="rounded-xl border border-border bg-card shadow-sm">
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Icon className="h-4 w-4 text-primary" />
          {title}
        </h3>
        {actions}
      </div>
      <div className="px-4 py-3">{children}</div>
    </section>
  );
}
