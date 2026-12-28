export const HEALTH_STYLES = {
  green: { dot: 'bg-emerald-500', badge: 'bg-emerald-50 text-emerald-800 ring-1 ring-emerald-200', label: 'On track' },
  yellow: { dot: 'bg-amber-500', badge: 'bg-amber-50 text-amber-800 ring-1 ring-amber-200', label: 'At risk' },
  red: { dot: 'bg-rose-500', badge: 'bg-rose-50 text-rose-800 ring-1 ring-rose-200', label: 'Overdue' },
};

export const TAB_LABELS = {
  overview: 'Overview',
  tasks: 'Tasks',
  procurement: 'Procurement',
  vendor: 'Vendor',
  material: 'Material',
  site: 'Site / Service',
  dispatch: 'Dispatch',
  installation: 'Installation',
  expenses: 'Expenses',
  documents: 'Documents',
  invoice: 'Invoice & Payment',
  followups: 'Follow-ups',
  timeline: 'Timeline',
  closure: 'Closure',
};

export const CLOSURE_LABELS = {
  customer_po_completed: 'Customer PO completed',
  quantity_verified: 'Quantity verified',
  material_delivered: 'Material delivered',
  installation_completed: 'Installation completed',
  testing_completed: 'Testing completed',
  commissioning_completed: 'Commissioning completed',
  customer_acceptance: 'Customer acceptance obtained',
  delivery_documents: 'Delivery documents uploaded',
  service_report: 'Service / installation report uploaded',
  invoice_raised: 'Invoice raised',
  payment_status_recorded: 'Payment status recorded',
  outstanding_recorded: 'Outstanding amount recorded',
  warranty_recorded: 'Warranty recorded',
  amc_evaluated: 'AMC opportunity evaluated',
  final_expenses_recorded: 'Final expenses recorded',
  final_cost_calculated: 'Final actual cost calculated',
};

export function formatMoney(value) {
  if (value == null || value === '') return '—';
  const n = Number(value);
  if (Number.isNaN(n)) return '—';
  return `₹${n.toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
}

/** Where each stage's work is recorded. Falls back to Overview when that tab is hidden for the type. */
const STAGE_TABS = {
  'PO Received': 'overview',
  Confirmation: 'overview',
  'Service Order': 'overview',
  Planning: 'tasks',
  'Engineer Assignment': 'tasks',
  'Stock Check': 'material',
  Packing: 'material',
  'Material Ready': 'material',
  'Vendor PO': 'vendor',
  'Vendor Confirmation': 'vendor',
  Procurement: 'procurement',
  Dispatch: 'dispatch',
  Delivery: 'dispatch',
  'Site Delivery': 'dispatch',
  Technical: 'site',
  'Site Visit': 'site',
  Diagnosis: 'site',
  'Repair/Service': 'site',
  Fabrication: 'procurement',
  Inspection: 'material',
  Installation: 'installation',
  Testing: 'installation',
  Commissioning: 'installation',
  Handover: 'installation',
  'Customer Acceptance': 'site',
  'Service Report': 'documents',
  'Data Collection': 'documents',
  'Technical Work': 'tasks',
  'Report/Deliverable': 'documents',
  'Customer Approval': 'documents',
  Invoice: 'invoice',
  Payment: 'invoice',
};

export function tabForStage(stage, visibleTabs) {
  const tabs = visibleTabs || [];
  const wanted = STAGE_TABS[stage] || 'overview';
  if (tabs.includes(wanted)) return wanted;
  if (wanted === 'procurement' && tabs.includes('material')) return 'material';
  if (wanted === 'vendor' && tabs.includes('procurement')) return 'procurement';
  return tabs.includes('overview') ? 'overview' : (tabs[0] || 'overview');
}

/** Stages as ProgressSteps expects them. Earlier stages are done; a closed job has every stage done. */
export function operationSteps(operation) {
  const stages = Array.isArray(operation?.stages) ? operation.stages : [];
  const closed = operation?.status && operation.status !== 'Active';
  const index = stages.indexOf(operation?.current_stage);
  return stages.map((stage, i) => ({
    id: stage,
    label: stage,
    done: Boolean(closed) || (index >= 0 && i < index),
  }));
}

export function stageProgress(operation) {
  const steps = operationSteps(operation);
  if (!steps.length) return null;
  const done = steps.filter((step) => step.done).length;
  const current = steps.find((step) => !step.done);
  return {
    step: Math.min(done + 1, steps.length),
    steps: steps.length,
    done,
    stage: current ? current.label : (operation.status || 'Closed'),
  };
}

export function todayIso() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
}

export function isDueToday(row, today = todayIso()) {
  return row?.next_action_date === today || row?.target_date === today;
}

export function isPaymentPending(row) {
  const outstanding = Number(row?.cost_summary?.outstanding ?? row?.outstanding_amount ?? 0);
  return ['Invoice Raised', 'Partial', 'Pending'].includes(row?.payment_status || '') && outstanding > 0;
}

/** Open the operation in this window, the same way a service number opens its request. */
export function openOperationTab(operationId, navigate) {
  if (!operationId) return;
  if (typeof navigate === 'function') navigate(`/operations/${operationId}`);
  else window.location.assign(`/operations/${operationId}`);
}
