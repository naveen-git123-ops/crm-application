import { SearchSelect } from '@/components/ui/search-select';
import React, { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import axios from 'axios';
import { toast } from 'sonner';
import { AlertCircle, ArrowLeft, Lock } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useRegisterPageHeader } from '@/contexts/PageHeaderContext';
import { API_ENDPOINT } from '@/lib/apiConfig';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { PriorityBadge, ReadRow, SectionCard } from '@/components/service/ServiceFields';
import { ProgressSteps } from '@/components/service/RepairFlow';
import { OperationStockCheck } from '@/components/operations/OperationStockCheck';
import {
  CLOSURE_LABELS, HEALTH_STYLES, TAB_LABELS, formatMoney, operationSteps, tabForStage, todayIso,
} from '@/lib/operationUtils';
import { cn } from '@/lib/utils';

const API = API_ENDPOINT;

const DIALOG_TITLES = {
  edit: 'Update this operation',
  task: 'Add task',
  update: 'Record a follow-up',
  vendor: 'Add vendor',
  material: 'Add material',
  dispatch: 'Add dispatch',
  site: 'Add site visit',
  install: 'Add installation',
  expense: 'Add expense',
  invoice: 'Create invoice',
  payment: 'Record payment',
  followup: 'Add follow-up',
  document: 'Add document',
};

const COST_LABELS = {
  po_value: 'PO value',
  estimated_cost: 'Estimated cost',
  actual_cost: 'Actual cost',
  cost_variance: 'Cost variance',
  invoiced: 'Invoiced',
  received: 'Received',
  outstanding: 'Outstanding',
  expected_contribution: 'Expected contribution',
  actual_contribution: 'Actual contribution',
};

function Field({ label, children }) {
  return (
    <div>
      <Label className="text-xs text-muted-foreground">{label}</Label>
      <div className="mt-1">{children}</div>
    </div>
  );
}

function initials(name) {
  const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  return parts.slice(0, 2).map((part) => part[0].toUpperCase()).join('');
}

function HealthBadge({ health }) {
  const style = HEALTH_STYLES[health] || HEALTH_STYLES.green;
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-semibold', style.badge)}>
      <span className={cn('h-1.5 w-1.5 rounded-full', style.dot)} />
      {style.label}
    </span>
  );
}

function SimpleTable({ columns, rows, emptyText }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="min-w-full text-sm">
        <thead className="bg-muted/60">
          <tr className="text-left text-xs font-semibold text-muted-foreground">
            {columns.map((col) => <th key={col} className="whitespace-nowrap px-3 py-2.5">{col}</th>)}
          </tr>
        </thead>
        <tbody>
          {(rows || []).map((row) => (
            <tr key={row._key} className="border-t border-border align-top">
              {row.cells.map((cell, i) => <td key={i} className="px-3 py-2.5">{cell}</td>)}
            </tr>
          ))}
          {(!rows || rows.length === 0) && (
            <tr><td colSpan={columns.length} className="px-3 py-10 text-center text-muted-foreground">{emptyText}</td></tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

export function OperationWorkspace() {
  const { operationId } = useParams();
  const navigate = useNavigate();
  const authHeader = useCallback(() => ({ Authorization: `Bearer ${localStorage.getItem('token')}` }), []);
  const [data, setData] = useState(null);
  const [meta, setMeta] = useState({});
  const [tab, setTab] = useState('overview');
  const [loading, setLoading] = useState(true);
  const [dialog, setDialog] = useState(null);
  const [form, setForm] = useState({});
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const [opRes, metaRes] = await Promise.all([
        axios.get(`${API}/operations/${operationId}`, { headers: authHeader() }),
        axios.get(`${API}/operations/meta`, { headers: authHeader() }),
      ]);
      setData(opRes.data);
      setMeta(metaRes.data || {});
      const tabs = opRes.data.visible_tabs || ['overview'];
      setTab((current) => (tabs.includes(current) ? current : tabs[0]));
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Failed to load operation'));
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [authHeader, operationId]);

  useEffect(() => {
    setLoading(true);
    setData(null);
    setTab('overview');
    load();
  }, [load]);

  const setF = (key, value) => setForm((prev) => ({ ...prev, [key]: value }));

  const post = async (path, payload, success) => {
    setSaving(true);
    try {
      await axios.post(`${API}/operations/${data.id}${path}`, payload, { headers: authHeader() });
      toast.success(success);
      setDialog(null);
      setForm({});
      await load();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Save failed'));
    } finally {
      setSaving(false);
    }
  };

  const put = async (path, payload, success) => {
    setSaving(true);
    try {
      await axios.put(`${API}/operations/${data.id}${path}`, payload, { headers: authHeader() });
      toast.success(success);
      setDialog(null);
      await load();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Update failed'));
    } finally {
      setSaving(false);
    }
  };

  const openEdit = () => {
    setForm({
      next_action: data.next_action || '',
      next_action_date: data.next_action_date || '',
      blocker_category: data.blocker_category || '',
      blocker_description: data.blocker_description || '',
      current_stage: data.current_stage || '',
      priority: data.priority || 'Medium',
      target_date: data.target_date || '',
    });
    setDialog('edit');
  };

  useRegisterPageHeader({
    subtitle: data ? `${data.operation_code} · ${data.customer_name}` : 'Operation',
    enabled: !loading,
  });

  const tabs = data?.visible_tabs || ['overview'];
  const activeTab = tabs.includes(tab) ? tab : (tabs[0] || 'overview');
  const steps = operationSteps(data);
  const closed = Boolean(data?.status && data.status !== 'Active');
  const today = todayIso();
  const overdue = !closed && Boolean(
    (data?.target_date && data.target_date < today)
    || (data?.next_action_date && data.next_action_date < today)
    || data?.health_status === 'red',
  );

  const input = (key, type = 'text', extra = {}) => (
    <Input type={type} value={form[key] ?? ''} onChange={(e) => setF(key, e.target.value)} {...extra} />
  );

  const openStage = (step) => {
    setTab(tabForStage(step.id, tabs));
  };

  if (loading) {
    return <div className="flex h-64 items-center justify-center"><div role="status" aria-label="Loading" className="h-8 w-8 animate-spin rounded-full border-2 border-muted border-t-primary" /></div>;
  }
  if (!data) {
    return (
      <Card className="m-4 space-y-3 p-8 text-center md:m-6">
        <p className="font-semibold">Operation not found</p>
        <Button asChild variant="outline"><Link to="/operations">Back to all operations</Link></Button>
      </Card>
    );
  }

  return (
    <div className="space-y-4 p-4 md:p-6" data-testid="operation-workspace">
      <div className="rounded-xl border border-border bg-card p-4 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-wrap items-center gap-3">
            <Button variant="outline" size="sm" onClick={() => navigate('/operations')}>
              <ArrowLeft className="mr-1 h-4 w-4" />Back to all operations
            </Button>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-xl font-bold text-foreground">{data.operation_code}</h2>
                {closed
                  ? <span className="inline-flex rounded-full border border-border bg-muted px-2 py-0.5 text-xs font-semibold">{data.status}</span>
                  : <HealthBadge health={data.health_status} />}
                <PriorityBadge priority={data.priority} />
                {overdue && data.health_status !== 'red' && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 text-xs font-semibold text-rose-700">
                    <AlertCircle className="h-3 w-3" />Overdue
                  </span>
                )}
              </div>
              <p className="mt-0.5 truncate text-sm text-muted-foreground">
                {[data.customer_name, data.project_name, data.operation_type].filter(Boolean).join(' · ')}
                {data.lead_id && (
                  <>
                    {' · '}
                    <Link className="text-primary hover:underline" to={`/viewlead/${data.lead_id}`}>Open lead</Link>
                  </>
                )}
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 items-center justify-center rounded-full bg-primary/10 text-sm font-semibold text-primary">
                {initials(data.responsible_name)}
              </span>
              <div className="text-sm leading-tight">
                <div className="font-semibold text-foreground">{data.responsible_name || 'Unassigned'}</div>
                <div className="text-xs text-muted-foreground">Responsible</div>
              </div>
            </div>
            {!closed && (
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="outline" onClick={openEdit}>Update</Button>
                <Button size="sm" onClick={() => { setForm({ action_type: 'Vendor Call', action_result: '', next_action: '', next_action_date: '' }); setDialog('update'); }}>
                  Record follow-up
                </Button>
              </div>
            )}
          </div>
        </div>
        {closed && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-border bg-muted p-2 text-xs text-foreground">
            <Lock className="h-3.5 w-3.5" />
            This operation is {String(data.status || 'closed').toLowerCase()}.
          </div>
        )}
      </div>

      <ProgressSteps
        title="Operation progress"
        steps={steps}
        onOpen={openStage}
      />

      <Tabs value={activeTab} onValueChange={setTab}>
        <div className="overflow-x-auto">
          <TabsList className="inline-flex h-auto w-max">
            {tabs.map((key) => <TabsTrigger key={key} value={key}>{TAB_LABELS[key] || key}</TabsTrigger>)}
          </TabsList>
        </div>
      </Tabs>

      {activeTab === 'overview' && (data.current_stage === 'Stock Check' || data.current_stage === 'PO Received') && (
        <OperationStockCheck operationId={data.id} closed={closed} onSaved={load} />
      )}

      {activeTab === 'overview' && (
        <div className="grid gap-4 lg:grid-cols-3">
          <SectionCard title="Project details" className="lg:col-span-2">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <ReadRow label="Customer">{data.customer_name}</ReadRow>
              <ReadRow label="Project">{data.project_name}</ReadRow>
              <ReadRow label="Type">{data.operation_type}</ReadRow>
              <ReadRow label="Enquiry">{data.enquiry_id && data.enquiry_id !== data.lead_id ? data.enquiry_id : null}</ReadRow>
              <ReadRow label="Quotation">{data.quotation_id}</ReadRow>
              <ReadRow label="Customer PO">{data.po_number}</ReadRow>
              <ReadRow label="PO value">{formatMoney(data.po_value)}</ReadRow>
              <ReadRow label="Start">{data.start_date}</ReadRow>
              <ReadRow label="Target">{data.target_date}</ReadRow>
              <ReadRow label="Payment">{data.payment_status}</ReadRow>
            </div>
          </SectionCard>
          <SectionCard title="What must happen next" description="Update the stage, blocker and next action from here.">
            <div className="space-y-3">
              <ReadRow label="Current stage">{data.current_stage}</ReadRow>
              <ReadRow label="Current blocker">
                {data.blocker_category ? `${data.blocker_category}${data.blocker_description ? ` — ${data.blocker_description}` : ''}` : 'None'}
              </ReadRow>
              <ReadRow label="Next action">{data.next_action}</ReadRow>
              <ReadRow label="Next action date">{data.next_action_date}</ReadRow>
              {!closed && <Button size="sm" variant="outline" onClick={openEdit}>Update next step</Button>}
            </div>
          </SectionCard>
          <SectionCard title="Cost and payment" className="lg:col-span-3">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
              {Object.entries(data.cost_summary || {}).map(([key, value]) => (
                <div key={key} className="rounded-lg border border-border bg-muted/40 p-3">
                  <div className="text-xs font-medium text-muted-foreground">{COST_LABELS[key] || key.replace(/_/g, ' ')}</div>
                  <div className="mt-1 text-sm font-semibold tabular-nums text-foreground">{formatMoney(value)}</div>
                </div>
              ))}
            </div>
          </SectionCard>
        </div>
      )}

      {activeTab === 'tasks' && (
        <SectionCard
          title="Tasks and responsibility"
          description="Work assigned on this operation."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ task_name: '', due_date: '', priority: 'Medium' }); setDialog('task'); }}>Add task</Button>}
        >
          <SimpleTable
            columns={['Task', 'Assigned', 'Start', 'Due', 'Status', 'State', 'Next action']}
            emptyText="No tasks yet"
            rows={(data.tasks || []).map((task) => ({
              _key: task.id,
              cells: [task.task_name, task.assigned_to_name || '—', task.start_date || '—', task.due_date || '—', task.status, task.auto_state, task.next_action || '—'],
            }))}
          />
        </SectionCard>
      )}

      {activeTab === 'procurement' && (
        <SectionCard
          title="Procurement"
          description="What still has to be bought, ordered and received."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ description: '', required_qty: 1, ordered_qty: 0, received_qty: 0, status: 'Required' }); setDialog('material'); }}>Add item</Button>}
        >
          <SimpleTable
            columns={['Item', 'Required', 'Vendor', 'Ordered', 'Received', 'Balance', 'Status']}
            emptyText="No procurement lines"
            rows={(data.materials || []).map((m) => ({
              _key: m.id,
              cells: [m.description, m.required_qty, m.vendor_name || '—', m.ordered_qty, m.received_qty, Math.max(0, Number(m.required_qty || 0) - Number(m.received_qty || 0)), m.status],
            }))}
          />
        </SectionCard>
      )}

      {activeTab === 'vendor' && (
        <SectionCard
          title="Vendors"
          description="Vendor commitments and follow-up dates."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ vendor_name: '', status: 'Pending' }); setDialog('vendor'); }}>Add vendor</Button>}
        >
          <SimpleTable
            columns={['Vendor', 'Contact', 'PO', 'Committed', 'Actual', 'Broken', 'Next follow-up']}
            emptyText="No vendors"
            rows={(data.vendors || []).map((v) => ({
              _key: v.id,
              cells: [v.vendor_name, v.contact_person || v.phone || '—', v.vendor_po || '—', v.confirmed_delivery || '—', v.actual_delivery || '—', v.broken_commitment ? 'Yes' : 'No', v.next_followup || '—'],
            }))}
          />
        </SectionCard>
      )}

      {activeTab === 'material' && (
        <div className="space-y-4">
        <OperationStockCheck operationId={data.id} closed={closed} onSaved={load} />
        <SectionCard
          title="Material control"
          description="Items held or expected for this job."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ description: '', required_qty: 1, status: 'Required' }); setDialog('material'); }}>Add material</Button>}
        >
          <SimpleTable
            columns={['Material', 'Spec', 'Qty', 'Received', 'Status', 'Expected']}
            emptyText="No materials"
            rows={(data.materials || []).map((m) => ({
              _key: m.id,
              cells: [m.description, m.specification || '—', m.required_qty, m.received_qty, m.status, m.expected_delivery || '—'],
            }))}
          />
        </SectionCard>
        </div>
      )}

      {activeTab === 'site' && (
        <SectionCard
          title="Site and service"
          description="Site visits recorded against this operation."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ planned_date: '', work_performed: '' }); setDialog('site'); }}>Add site visit</Button>}
        >
          <SimpleTable
            columns={['Date', 'Engineer', 'Problem', 'Work', 'Acceptance']}
            emptyText="No site visits"
            rows={(data.site_visits || []).map((v) => ({
              _key: v.id,
              cells: [v.actual_date || v.planned_date || '—', v.engineer_name || '—', v.problem_reported || '—', v.work_performed || v.report || '—', v.customer_acceptance || '—'],
            }))}
          />
        </SectionCard>
      )}

      {activeTab === 'dispatch' && (
        <SectionCard
          title="Dispatch and delivery"
          description="What has left, and when it is expected."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ status: 'Material Ready' }); setDialog('dispatch'); }}>Add dispatch</Button>}
        >
          <SimpleTable
            columns={['ID', 'Date', 'Material', 'Transporter', 'LR', 'Expected', 'Actual', 'Delay']}
            emptyText="No dispatches"
            rows={(data.dispatches || []).map((d) => ({
              _key: d.id,
              cells: [d.dispatch_code, d.dispatch_date || '—', d.material || '—', d.transporter || '—', d.lr_number || '—', d.expected_delivery || '—', d.actual_delivery || '—', d.delay_days || 0],
            }))}
          />
        </SectionCard>
      )}

      {activeTab === 'installation' && (
        <SectionCard
          title="Installation and commissioning"
          description="Installation, testing and handover."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ installation_status: 'Planned' }); setDialog('install'); }}>Add record</Button>}
        >
          <SimpleTable
            columns={['Engineer', 'Status', 'Planned', 'Actual', 'Testing', 'Handover']}
            emptyText="No installation records"
            rows={(data.installations || []).map((i) => ({
              _key: i.id,
              cells: [i.engineer_name || '—', i.installation_status, i.planned_date || '—', i.actual_date || '—', i.testing_result || '—', i.handover_date || '—'],
            }))}
          />
        </SectionCard>
      )}

      {activeTab === 'expenses' && (
        <SectionCard
          title="Expenses and cost"
          description="Site and project expenses booked to this operation."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ category: 'Site Expense', amount: '', purpose: '' }); setDialog('expense'); }}>Add expense</Button>}
        >
          <SimpleTable
            columns={['ID', 'Employee', 'Category', 'Amount', 'Purpose', 'Status']}
            emptyText="No expenses"
            rows={(data.expenses || []).map((e) => ({
              _key: e.id,
              cells: [e.expense_code, e.employee_name || '—', e.category, formatMoney(e.amount), e.purpose || '—', e.approval_status],
            }))}
          />
        </SectionCard>
      )}

      {activeTab === 'documents' && (
        <SectionCard
          title="Documents"
          description="Files kept with this operation, by folder."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ folder: '18 Other', file_name: '', file_url: '' }); setDialog('document'); }}>Add document</Button>}
        >
          <SimpleTable
            columns={['Folder', 'File', 'Version', 'By', 'Date']}
            emptyText="No documents"
            rows={(data.documents || []).map((d) => ({
              _key: d.id,
              cells: [d.folder, d.file_url ? <a className="text-primary underline" href={d.file_url} target="_blank" rel="noreferrer">{d.file_name}</a> : d.file_name, d.version, d.uploaded_by || '—', (d.created_at || '').slice(0, 10)],
            }))}
          />
        </SectionCard>
      )}

      {activeTab === 'invoice' && (
        <SectionCard
          title="Invoice and payment"
          description="Invoices raised and payments received."
          actions={!closed && (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" onClick={() => { setForm({ invoice_id: data.invoices?.[0]?.id || '', amount: '', received_date: today }); setDialog('payment'); }}>Record payment</Button>
              <Button size="sm" onClick={() => { setForm({ invoice_amount: '', due_date: '' }); setDialog('invoice'); }}>Create invoice</Button>
            </div>
          )}
        >
          <SimpleTable
            columns={['Invoice', 'Amount', 'Due', 'Status', 'Promised', 'Missed']}
            emptyText="No invoices"
            rows={(data.invoices || []).map((inv) => ({
              _key: inv.id,
              cells: [inv.invoice_no, formatMoney(inv.invoice_amount), inv.due_date || '—', inv.status, inv.promised_payment_date || '—', inv.commitment_missed ? 'Yes' : 'No'],
            }))}
          />
          <div className="mt-4">
            <h4 className="mb-2 text-sm font-semibold text-foreground">Payments</h4>
            <SimpleTable
              columns={['Amount', 'Date', 'Mode']}
              emptyText="No payments"
              rows={(data.payments || []).map((p) => ({
                _key: p.id,
                cells: [formatMoney(p.amount), p.received_date || '—', p.mode || '—'],
              }))}
            />
          </div>
        </SectionCard>
      )}

      {activeTab === 'followups' && (
        <SectionCard
          title="Follow-ups"
          description="Open follow-ups and the next action on each."
          actions={!closed && <Button size="sm" onClick={() => { setForm({ followup_type: 'Vendor', next_action: '', due_date: '' }); setDialog('followup'); }}>Add follow-up</Button>}
        >
          <SimpleTable
            columns={['Type', 'Responsible', 'Last action', 'Next action', 'Due', 'Status']}
            emptyText="No follow-ups"
            rows={(data.followups || []).map((f) => ({
              _key: f.id,
              cells: [f.followup_type, f.responsible_name || '—', f.last_action || '—', f.next_action || '—', f.due_date || '—', f.status],
            }))}
          />
        </SectionCard>
      )}

      {activeTab === 'timeline' && (
        <SectionCard title="Timeline" description="Updates recorded on this operation, newest first.">
          <div className="space-y-2">
            {(data.updates || []).map((u) => (
              <div key={u.id} className="rounded-lg border border-border px-3 py-2 text-sm">
                <div className="text-xs text-muted-foreground">{(u.created_at || '').replace('T', ' ').slice(0, 16)} · {u.employee_name}</div>
                <div className="font-medium text-foreground">{u.action_type}</div>
                <div className="text-muted-foreground">{u.action_result}</div>
                {u.next_action && <div className="text-xs text-primary">Next: {u.next_action} {u.next_action_date || ''}</div>}
              </div>
            ))}
            {(data.updates || []).length === 0 && <p className="py-8 text-center text-sm text-muted-foreground">No timeline events yet.</p>}
          </div>
        </SectionCard>
      )}

      {activeTab === 'closure' && (
        <SectionCard title="Closure" description="An operation cannot close just because material was delivered. Tick what is done, then close it.">
          <div className="grid gap-2 sm:grid-cols-2">
            {Object.entries(CLOSURE_LABELS).map(([key, label]) => {
              const checked = Boolean(data.closure_checklist?.[key]);
              return (
                <label key={key} className={cn('flex items-center gap-2 rounded-lg border px-3 py-2 text-sm', checked ? 'border-emerald-200 bg-emerald-50' : 'border-border')}>
                  <input
                    type="checkbox"
                    disabled={closed}
                    checked={checked}
                    onChange={(e) => setData((prev) => ({
                      ...prev,
                      closure_checklist: { ...prev.closure_checklist, [key]: e.target.checked },
                    }))}
                  />
                  {label}
                </label>
              );
            })}
          </div>
          {!closed && (
            <>
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                <Field label="Final status">
                  <SearchSelect className="h-10 w-full rounded-md border border-border px-2 text-sm" value={form.closure_status || 'Completed'} onChange={(e) => setF('closure_status', e.target.value)}>
                    {(meta.closure_statuses || ['Completed']).map((s) => <option key={s}>{s}</option>)}
                  </SearchSelect>
                </Field>
                <Field label="Warranty notes">{input('warranty_notes')}</Field>
              </div>
              <Button className="mt-4" disabled={saving} onClick={() => post('/close', {
                closure_status: form.closure_status || 'Completed',
                checklist: data.closure_checklist || {},
                warranty_notes: form.warranty_notes,
                amc_notes: form.amc_notes,
              }, 'Operation closed')}>Close operation</Button>
            </>
          )}
        </SectionCard>
      )}

      <Dialog open={Boolean(dialog)} onOpenChange={(open) => !open && setDialog(null)}>
        <DialogContent className="max-h-[85vh] max-w-lg overflow-y-auto">
          <DialogHeader><DialogTitle>{DIALOG_TITLES[dialog] || 'Update'}</DialogTitle></DialogHeader>
          <div className="space-y-3">
            {dialog === 'edit' && (
              <>
                <Field label="Current stage">
                  <SearchSelect className="h-10 w-full rounded-md border px-2 text-sm" value={form.current_stage || ''} onChange={(e) => setF('current_stage', e.target.value)}>
                    {(data.stages || []).map((s) => <option key={s}>{s}</option>)}
                  </SearchSelect>
                </Field>
                <Field label="Blocker">
                  <SearchSelect className="h-10 w-full rounded-md border px-2 text-sm" value={form.blocker_category || ''} onChange={(e) => setF('blocker_category', e.target.value)}>
                    <option value="">None</option>
                    {(meta.blocker_categories || []).map((s) => <option key={s}>{s}</option>)}
                  </SearchSelect>
                </Field>
                <Field label="Blocker description">{input('blocker_description')}</Field>
                <Field label="Next action">{input('next_action')}</Field>
                <Field label="Next action date">{input('next_action_date', 'date')}</Field>
                <Field label="Target date">{input('target_date', 'date')}</Field>
                <Button disabled={saving} onClick={() => put('', form, 'Operation updated')}>Save</Button>
              </>
            )}
            {dialog === 'task' && (
              <>
                <Field label="Task name">{input('task_name')}</Field>
                <Field label="Due date">{input('due_date', 'date')}</Field>
                <Field label="Assigned to">{input('assigned_to_name')}</Field>
                <Field label="Next action">{input('next_action')}</Field>
                <Button disabled={saving} onClick={() => post('/tasks', form, 'Task added')}>Save task</Button>
              </>
            )}
            {dialog === 'update' && (
              <>
                <Field label="Action type">
                  <SearchSelect className="h-10 w-full rounded-md border px-2 text-sm" value={form.action_type || ''} onChange={(e) => setF('action_type', e.target.value)}>
                    {(meta.action_types || []).map((s) => <option key={s}>{s}</option>)}
                  </SearchSelect>
                </Field>
                <Field label="What happened">{input('action_result')}</Field>
                <Field label="Next action">{input('next_action')}</Field>
                <Field label="Next action date">{input('next_action_date', 'date')}</Field>
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={Boolean(form.mark_task_complete)} onChange={(e) => setF('mark_task_complete', e.target.checked)} />
                  Mark the open task complete
                </label>
                {form.mark_task_complete && <Field label="Completion proof">{input('completion_proof')}</Field>}
                <Button disabled={saving} onClick={() => post('/updates', form, 'Update saved')}>Save update</Button>
              </>
            )}
            {dialog === 'vendor' && (
              <>
                <Field label="Vendor">{input('vendor_name')}</Field>
                <Field label="Contact">{input('contact_person')}</Field>
                <Field label="Phone">{input('phone')}</Field>
                <Field label="Vendor PO">{input('vendor_po')}</Field>
                <Field label="Confirmed delivery">{input('confirmed_delivery', 'date')}</Field>
                <Button disabled={saving} onClick={() => post('/vendors', form, 'Vendor added')}>Save</Button>
              </>
            )}
            {dialog === 'material' && (
              <>
                <Field label="Description">{input('description')}</Field>
                <Field label="Specification">{input('specification')}</Field>
                <Field label="Required qty">{input('required_qty', 'number')}</Field>
                <Field label="Vendor">{input('vendor_name')}</Field>
                <Field label="Status">
                  <SearchSelect className="h-10 w-full rounded-md border px-2 text-sm" value={form.status || 'Required'} onChange={(e) => setF('status', e.target.value)}>
                    {(meta.material_statuses || []).map((s) => <option key={s}>{s}</option>)}
                  </SearchSelect>
                </Field>
                <Button disabled={saving} onClick={() => post('/materials', { ...form, required_qty: Number(form.required_qty || 0), ordered_qty: Number(form.ordered_qty || 0), received_qty: Number(form.received_qty || 0) }, 'Material added')}>Save</Button>
              </>
            )}
            {dialog === 'dispatch' && (
              <>
                <Field label="Dispatch date">{input('dispatch_date', 'date')}</Field>
                <Field label="Material">{input('material')}</Field>
                <Field label="Transporter">{input('transporter')}</Field>
                <Field label="LR number">{input('lr_number')}</Field>
                <Field label="Expected delivery">{input('expected_delivery', 'date')}</Field>
                <Button disabled={saving} onClick={() => post('/dispatches', form, 'Dispatch added')}>Save</Button>
              </>
            )}
            {dialog === 'site' && (
              <>
                <Field label="Site address">{input('site_address')}</Field>
                <Field label="Engineer">{input('engineer_name')}</Field>
                <Field label="Planned date">{input('planned_date', 'date')}</Field>
                <Field label="Problem reported">{input('problem_reported')}</Field>
                <Field label="Work performed">{input('work_performed')}</Field>
                <Button disabled={saving} onClick={() => post('/site-visits', form, 'Site visit added')}>Save</Button>
              </>
            )}
            {dialog === 'install' && (
              <>
                <Field label="Engineer">{input('engineer_name')}</Field>
                <Field label="Status">{input('installation_status')}</Field>
                <Field label="Planned date">{input('planned_date', 'date')}</Field>
                <Field label="Equipment">{input('equipment')}</Field>
                <Button disabled={saving} onClick={() => post('/installations', form, 'Installation added')}>Save</Button>
              </>
            )}
            {dialog === 'expense' && (
              <>
                <Field label="Category">
                  <SearchSelect className="h-10 w-full rounded-md border px-2 text-sm" value={form.category || ''} onChange={(e) => setF('category', e.target.value)}>
                    {(meta.expense_categories || []).map((s) => <option key={s}>{s}</option>)}
                  </SearchSelect>
                </Field>
                <Field label="Amount">{input('amount', 'number')}</Field>
                <Field label="Purpose">{input('purpose')}</Field>
                <Button disabled={saving} onClick={() => post('/expenses', { ...form, amount: Number(form.amount || 0) }, 'Expense added')}>Save</Button>
              </>
            )}
            {dialog === 'invoice' && (
              <>
                <Field label="Invoice no">{input('invoice_no')}</Field>
                <Field label="Amount">{input('invoice_amount', 'number')}</Field>
                <Field label="Invoice date">{input('invoice_date', 'date')}</Field>
                <Field label="Due date">{input('due_date', 'date')}</Field>
                <Button disabled={saving} onClick={() => post('/invoices', { ...form, invoice_amount: Number(form.invoice_amount || 0) }, 'Invoice created')}>Save</Button>
              </>
            )}
            {dialog === 'payment' && (
              <>
                <Field label="Invoice">
                  <SearchSelect className="h-10 w-full rounded-md border px-2 text-sm" value={form.invoice_id || ''} onChange={(e) => setF('invoice_id', e.target.value)}>
                    {(data.invoices || []).map((inv) => <option key={inv.id} value={inv.id}>{inv.invoice_no}</option>)}
                  </SearchSelect>
                </Field>
                <Field label="Amount">{input('amount', 'number')}</Field>
                <Field label="Date">{input('received_date', 'date')}</Field>
                <Field label="Mode">{input('mode')}</Field>
                <Button disabled={saving} onClick={() => post('/payments', { ...form, amount: Number(form.amount || 0) }, 'Payment recorded')}>Save</Button>
              </>
            )}
            {dialog === 'followup' && (
              <>
                <Field label="Type">{input('followup_type')}</Field>
                <Field label="Next action">{input('next_action')}</Field>
                <Field label="Due date">{input('due_date', 'date')}</Field>
                <Button disabled={saving} onClick={() => post('/followups', form, 'Follow-up added')}>Save</Button>
              </>
            )}
            {dialog === 'document' && (
              <>
                <Field label="Folder">
                  <SearchSelect className="h-10 w-full rounded-md border px-2 text-sm" value={form.folder || ''} onChange={(e) => setF('folder', e.target.value)}>
                    {(meta.document_folders || []).map((s) => <option key={s}>{s}</option>)}
                  </SearchSelect>
                </Field>
                <Field label="File name">{input('file_name')}</Field>
                <Field label="File URL">{input('file_url')}</Field>
                <Button disabled={saving} onClick={() => post('/documents', form, 'Document added')}>Save</Button>
              </>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default OperationWorkspace;
