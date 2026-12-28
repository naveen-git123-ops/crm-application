import { SearchSelect } from '@/components/ui/search-select';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import axios from 'axios';
import { toast } from 'sonner';
import {
  AlertCircle, AlertTriangle, CheckCircle2, Clock, CreditCard, FileSearch, Loader2, PauseCircle,
  PlayCircle, Plus, Search, Truck, Users, X,
} from 'lucide-react';
import { Card } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useAuth } from '@/contexts/AuthContext';
import { useRegisterPageHeader } from '@/contexts/PageHeaderContext';
import { API_ENDPOINT } from '@/lib/apiConfig';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { INPUT_CLASS } from '@/lib/serviceUtils';
import { PriorityBadge } from '@/components/service/ServiceFields';
import {
  HEALTH_STYLES, formatMoney, isDueToday, isPaymentPending, stageProgress, todayIso,
} from '@/lib/operationUtils';
import { cn } from '@/lib/utils';

const API = API_ENDPOINT;

const KPI_CARDS = [
  { key: 'active', label: 'Active', tone: 'slate', icon: PlayCircle },
  { key: 'due_today', label: 'Due today', tone: 'amber', icon: Clock },
  { key: 'overdue', label: 'Overdue', tone: 'rose', icon: AlertCircle },
  { key: 'at_risk', label: 'At risk', tone: 'amber', icon: AlertTriangle },
  { key: 'customer_hold', label: 'Customer hold', tone: 'purple', icon: Users },
  { key: 'vendor_hold', label: 'Vendor hold', tone: 'indigo', icon: Truck },
  { key: 'payment_pending', label: 'Payment pending', tone: 'blue', icon: CreditCard },
  { key: 'completed', label: 'Completed', tone: 'emerald', icon: CheckCircle2 },
];

const TONE_ICON = {
  slate: 'bg-slate-100 text-slate-700',
  amber: 'bg-amber-100 text-amber-700',
  rose: 'bg-rose-100 text-rose-700',
  purple: 'bg-purple-100 text-purple-700',
  indigo: 'bg-indigo-100 text-indigo-700',
  blue: 'bg-blue-100 text-blue-700',
  emerald: 'bg-emerald-100 text-emerald-700',
};

const LIST_TABS = [
  { key: 'control', label: 'All operations' },
  { key: 'my', label: 'My work' },
  { key: 'historical', label: 'Completed' },
];

function HealthBadge({ health }) {
  const style = HEALTH_STYLES[health] || HEALTH_STYLES.green;
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-semibold whitespace-nowrap', style.badge)}>
      <span className={cn('h-1.5 w-1.5 rounded-full', style.dot)} />
      {style.label}
    </span>
  );
}

function StagePill({ operation }) {
  const progress = stageProgress(operation);
  if (!progress) return <span className="text-muted-foreground">{operation.current_stage || '—'}</span>;
  const percent = Math.round((progress.done / progress.steps) * 100);
  return (
    <div className="min-w-[9rem]">
      <div className="flex items-center gap-1.5 text-xs">
        <span className="rounded-md bg-primary/10 px-1.5 py-0.5 font-semibold text-primary">
          {progress.step}/{progress.steps}
        </span>
        <span className="truncate font-medium text-foreground">{progress.stage}</span>
      </div>
      <div className="mt-1 h-1 overflow-hidden rounded-full bg-muted">
        <div className="h-full rounded-full bg-primary" style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}

export function Operations() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const authHeader = useCallback(
    () => ({ Authorization: `Bearer ${localStorage.getItem('token')}` }),
    [],
  );

  const [tab, setTab] = useState('control');
  const [stats, setStats] = useState({});
  const [attention, setAttention] = useState([]);
  const [rows, setRows] = useState([]);
  const [myWork, setMyWork] = useState({ counts: {}, overdue: [], due_today: [], upcoming: [], completed: [] });
  const [meta, setMeta] = useState({ operation_types: [] });
  const [employees, setEmployees] = useState([]);
  const [wonLeads, setWonLeads] = useState([]);
  const [startingLeadId, setStartingLeadId] = useState('');
  const [customers, setCustomers] = useState([]);
  const [createMode, setCreateMode] = useState('scratch');
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [view, setView] = useState('active');
  const [health, setHealth] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [responsible, setResponsible] = useState('');
  const [card, setCard] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const blankForm = {
    lead_id: '',
    customer_id: '',
    customer_name: '',
    project_name: '',
    po_number: '',
    po_value: '',
    estimated_cost: '',
    operation_type: 'Stock & Sell',
    start_date: '',
    target_date: '',
    enquiry_id: '',
    quotation_id: '',
    responsible_employee_id: '',
    priority: 'Medium',
  };
  const [form, setForm] = useState(blankForm);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({ view });
      if (search) params.set('q', search);
      if (health) params.set('health', health);
      if (typeFilter) params.set('operation_type', typeFilter);
      if (responsible) params.set('responsible', responsible);
      const [statsRes, attRes, listRes, workRes, metaRes, wonRes, empRes, custRes] = await Promise.all([
        axios.get(`${API}/operations/stats`, { headers: authHeader() }),
        axios.get(`${API}/operations/attention`, { headers: authHeader() }),
        axios.get(`${API}/operations?${params.toString()}`, { headers: authHeader() }),
        axios.get(`${API}/operations/my-work`, { headers: authHeader() }),
        axios.get(`${API}/operations/meta`, { headers: authHeader() }),
        axios.get(`${API}/operations/won-leads`, { headers: authHeader() }).catch(() => ({ data: [] })),
        axios.get(`${API}/employees`, { headers: authHeader() }).catch(() => ({ data: [] })),
        axios.get(`${API}/customers?entity_type=0`, { headers: authHeader() }).catch(() => ({ data: [] })),
      ]);
      setStats(statsRes.data || {});
      setAttention(attRes.data || []);
      setRows(listRes.data || []);
      setMyWork(workRes.data || { counts: {}, overdue: [], due_today: [], upcoming: [], completed: [] });
      setMeta(metaRes.data || { operation_types: [] });
      setWonLeads(wonRes.data || []);
      setEmployees(empRes.data || []);
      setCustomers(custRes.data || []);
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Failed to load operations'));
    } finally {
      setLoading(false);
    }
  }, [authHeader, health, responsible, search, typeFilter, view]);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    const timer = setTimeout(() => setSearch(query.trim()), 300);
    return () => clearTimeout(timer);
  }, [query]);

  useRegisterPageHeader({
    subtitle: wonLeads.length
      ? `${wonLeads.length} won lead${wonLeads.length === 1 ? '' : 's'} waiting to start`
      : 'Active jobs, existing clients, and work started from won leads',
    actions: (
      <Button size="sm" onClick={() => { setCreateMode('scratch'); setForm(blankForm); setCreateOpen(true); }}>
        <Plus className="h-4 w-4 mr-1" />
        New operation
      </Button>
    ),
    enabled: true,
  });

  const clearCard = () => {
    setCard('');
    setView(tab === 'historical' ? 'historical' : 'active');
    setHealth('');
  };

  const applyKpi = (item) => {
    if (card === item.key) {
      clearCard();
      return;
    }
    setTab(item.key === 'completed' || item.key === 'payment_pending' ? 'historical' : 'control');
    setCard(item.key);
    setHealth('');
    if (item.key === 'completed') setView('completed');
    else if (item.key === 'payment_pending') setView('all');
    else setView('active');
    if (item.key === 'overdue') setHealth('red');
    if (item.key === 'at_risk') setHealth('yellow');
  };

  const startFromLead = async (leadId) => {
    if (!leadId || startingLeadId) return;
    setStartingLeadId(leadId);
    try {
      const { data } = await axios.post(`${API}/operations/from-lead/${leadId}`, {}, { headers: authHeader() });
      toast.success(`${data.operation_code} started`);
      navigate(`/operations/${data.id}`);
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Could not start the operation'));
    } finally {
      setStartingLeadId('');
    }
  };

  const submitCreate = async () => {
    const fromLead = createMode === 'lead' && form.lead_id;
    if (!fromLead && !form.customer_name.trim()) {
      toast.error('Enter or select a customer to create the operation');
      return;
    }
    setCreating(true);
    try {
      const payload = fromLead
        ? {
            lead_id: form.lead_id,
            po_number: form.po_number || undefined,
            po_value: form.po_value ? Number(form.po_value) : undefined,
            estimated_cost: form.estimated_cost ? Number(form.estimated_cost) : undefined,
            operation_type: form.operation_type,
            target_date: form.target_date || undefined,
            start_date: form.start_date || undefined,
            responsible_employee_id: form.responsible_employee_id || user?.employee_id,
            responsible_name: employees.find((e) => e.employee_id === form.responsible_employee_id)?.name || user?.name,
            priority: form.priority,
          }
        : {
            customer_id: form.customer_id || undefined,
            customer_name: form.customer_name.trim(),
            project_name: form.project_name || undefined,
            po_number: form.po_number || undefined,
            po_value: form.po_value ? Number(form.po_value) : undefined,
            estimated_cost: form.estimated_cost ? Number(form.estimated_cost) : undefined,
            operation_type: form.operation_type,
            start_date: form.start_date || undefined,
            target_date: form.target_date || undefined,
            enquiry_id: form.enquiry_id || undefined,
            quotation_id: form.quotation_id || undefined,
            responsible_employee_id: form.responsible_employee_id || user?.employee_id,
            responsible_name: employees.find((e) => e.employee_id === form.responsible_employee_id)?.name || user?.name,
            priority: form.priority,
          };
      const { data } = await axios.post(`${API}/operations`, payload, { headers: authHeader() });
      toast.success(`${data.operation_code} created`);
      setCreateOpen(false);
      setForm(blankForm);
      navigate(`/operations/${data.id}`);
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Could not create operation'));
    } finally {
      setCreating(false);
    }
  };

  const today = todayIso();
  const tableRows = useMemo(() => {
    if (card === 'due_today') return rows.filter((row) => isDueToday(row, today));
    if (card === 'customer_hold') return rows.filter((row) => String(row.blocker_category || '').startsWith('Customer'));
    if (card === 'vendor_hold') return rows.filter((row) => String(row.blocker_category || '').startsWith('Vendor'));
    if (card === 'payment_pending') return rows.filter(isPaymentPending);
    if (card === 'active') return rows.filter((row) => (row.status || 'Active') === 'Active');
    return rows;
  }, [card, rows, today]);

  const filtersActive = Boolean(query || typeFilter || health || responsible || card || (view !== 'active' && tab === 'control'));

  const clearFilters = () => {
    setQuery('');
    setSearch('');
    setTypeFilter('');
    setResponsible('');
    clearCard();
  };

  const openRow = (id) => navigate(`/operations/${id}`);

  return (
    <div className="space-y-4 pb-8" data-testid="operations-page">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-8">
        {KPI_CARDS.map((item) => {
          const active = card === item.key;
          const Icon = item.icon;
          const alert = (item.key === 'overdue' || item.key === 'due_today') && (stats[item.key] || 0) > 0;
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => applyKpi(item)}
              className={cn(
                'flex flex-col items-center gap-2 rounded-xl border bg-card px-3 py-4 text-center shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md',
                active ? 'border-primary ring-2 ring-primary/20' : 'border-border',
                alert && !active && 'border-rose-200',
              )}
            >
              <span className={cn('flex h-9 w-9 items-center justify-center rounded-lg', TONE_ICON[item.tone])}>
                <Icon className="h-[18px] w-[18px]" />
              </span>
              <span className="text-xs font-medium leading-tight text-muted-foreground">{item.label}</span>
              <span className={cn('text-2xl font-bold tabular-nums', alert ? 'text-rose-600' : 'text-foreground')}>
                {stats[item.key] ?? 0}
              </span>
            </button>
          );
        })}
      </div>

      <Tabs
        value={tab}
        onValueChange={(next) => {
          setTab(next);
          setCard('');
          setHealth('');
          if (next === 'historical') setView('historical');
          if (next === 'control') setView('active');
        }}
      >
        <TabsList>
          {LIST_TABS.map((item) => <TabsTrigger key={item.key} value={item.key}>{item.label}</TabsTrigger>)}
        </TabsList>
      </Tabs>

      {tab !== 'my' && wonLeads.length > 0 && (
        <Card className="space-y-3 p-4" data-testid="won-leads-queue">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-foreground">Won leads waiting to start</h3>
              <p className="text-xs text-muted-foreground">A lead appears here after the Won screen is saved. Start the operation to begin the work.</p>
            </div>
            <span className="rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-800">{wonLeads.length}</span>
          </div>
          <div className="overflow-x-auto rounded-lg border border-border">
            <table className="min-w-full text-sm">
              <thead className="bg-muted/60">
                <tr className="text-left text-xs font-semibold text-muted-foreground">
                  <th className="px-3 py-2.5">Customer</th>
                  <th className="px-3 py-2.5">Requirement</th>
                  <th className="px-3 py-2.5">PO</th>
                  <th className="px-3 py-2.5">Value</th>
                  <th className="px-3 py-2.5">Salesperson</th>
                  <th className="px-3 py-2.5">Type</th>
                  <th className="px-3 py-2.5">Action</th>
                </tr>
              </thead>
              <tbody>
                {wonLeads.map((lead) => (
                  <tr key={lead.id} className="border-t border-border">
                    <td className="px-3 py-3">
                      <div className="font-medium text-foreground">{lead.company || lead.contact_name || 'Won lead'}</div>
                      <div className="text-xs text-muted-foreground">{lead.contact_name || lead.phone || ''}</div>
                    </td>
                    <td className="max-w-[16rem] truncate px-3 py-3">{lead.brief_of_enquiry || lead.sub_category || lead.category || '—'}</td>
                    <td className="px-3 py-3">{lead.po_number || '—'}</td>
                    <td className="whitespace-nowrap px-3 py-3">{formatMoney(lead.value)}</td>
                    <td className="px-3 py-3">{lead.assigned_to_name || '—'}</td>
                    <td className="px-3 py-3">{lead.suggested_type || '—'}</td>
                    <td className="px-3 py-3">
                      <Button size="sm" disabled={Boolean(startingLeadId)} onClick={() => startFromLead(lead.id)}>
                        {startingLeadId === lead.id ? 'Starting…' : 'Start operation'}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {tab === 'my' ? (
        <div className="grid gap-3 lg:grid-cols-2">
          {[
            { key: 'overdue', title: 'Overdue', icon: AlertTriangle, tone: 'bg-rose-100 text-rose-700' },
            { key: 'due_today', title: 'Due today', icon: Clock, tone: 'bg-amber-100 text-amber-800' },
            { key: 'upcoming', title: 'Upcoming', icon: Users, tone: 'bg-indigo-100 text-indigo-700' },
            { key: 'completed', title: 'Completed', icon: CheckCircle2, tone: 'bg-emerald-100 text-emerald-700' },
          ].map((bucket) => {
            const Icon = bucket.icon;
            const items = myWork[bucket.key] || [];
            return (
              <Card key={bucket.key} className="space-y-3 p-4">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className={cn('flex h-8 w-8 items-center justify-center rounded-lg', bucket.tone)}>
                      <Icon className="h-4 w-4" />
                    </span>
                    <h3 className="font-semibold text-foreground">{bucket.title}</h3>
                  </div>
                  <span className="text-sm tabular-nums text-muted-foreground">{myWork.counts?.[bucket.key] || items.length}</span>
                </div>
                <div className="space-y-2">
                  {items.slice(0, 8).map((task) => (
                    <button
                      key={task.id}
                      type="button"
                      onClick={() => openRow(task.operation_id)}
                      className="w-full rounded-lg border border-border px-3 py-2 text-left text-sm hover:bg-muted/60"
                    >
                      <div className="font-medium text-foreground">{task.customer_name || task.operation_code}</div>
                      <div className="text-xs text-muted-foreground">
                        {task.operation_code ? `${task.operation_code} · ` : ''}{task.task_name} · due {task.due_date || '—'}
                      </div>
                    </button>
                  ))}
                  {items.length === 0 && <p className="text-sm text-muted-foreground">Nothing here.</p>}
                </div>
              </Card>
            );
          })}
        </div>
      ) : (
        <>
          {tab === 'control' && attention.length > 0 && (
            <Card className="space-y-2 p-4">
              <div className="flex items-center gap-2">
                <PauseCircle className="h-4 w-4 text-amber-700" />
                <h3 className="text-sm font-semibold text-foreground">Attention required</h3>
              </div>
              {attention.map((item) => (
                <button
                  key={item.operation_id}
                  type="button"
                  onClick={() => openRow(item.operation_id)}
                  className="flex w-full items-center gap-3 rounded-lg border border-border px-3 py-2 text-left hover:bg-muted/60"
                >
                  <span className={cn('h-2.5 w-2.5 shrink-0 rounded-full', HEALTH_STYLES[item.health]?.dot || 'bg-slate-400')} />
                  <span className="font-mono text-xs font-semibold text-primary">{item.operation_code}</span>
                  <span className="font-medium text-foreground">{item.customer_name}</span>
                  <span className="truncate text-sm text-muted-foreground">{item.reason}</span>
                  <span className="ml-auto hidden shrink-0 text-xs text-muted-foreground sm:inline">{item.detail}</span>
                </button>
              ))}
            </Card>
          )}

          <Card className="space-y-3 p-4">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[14rem] flex-1">
                <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input aria-label="Search ID, customer, PO, enquiry" className="pl-8" placeholder="Search ID, customer, PO, project" value={query} onChange={(e) => setQuery(e.target.value)} />
              </div>
              <SearchSelect className={cn(INPUT_CLASS, 'w-auto')} value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)} aria-label="Operation type">
                <option value="">All types</option>
                {(meta.operation_types || []).map((type) => <option key={type} value={type}>{type}</option>)}
              </SearchSelect>
              <SearchSelect className={cn(INPUT_CLASS, 'w-auto')} value={health} onChange={(e) => { setHealth(e.target.value); setCard(''); }} aria-label="Health">
                <option value="">All health</option>
                <option value="green">On track</option>
                <option value="yellow">At risk</option>
                <option value="red">Overdue</option>
              </SearchSelect>
              <SearchSelect className={cn(INPUT_CLASS, 'w-auto')} value={responsible} onChange={(e) => setResponsible(e.target.value)} aria-label="Responsible">
                <option value="">Everyone</option>
                {employees.map((emp) => (
                  <option key={emp.employee_id || emp.id} value={emp.employee_id || emp.id}>{emp.name}</option>
                ))}
              </SearchSelect>
              {tab === 'control' && (
                <SearchSelect className={cn(INPUT_CLASS, 'w-auto')} value={view} onChange={(e) => { setView(e.target.value); setCard(''); }} aria-label="View">
                  <option value="active">Active</option>
                  <option value="completed">Completed</option>
                  <option value="all">All</option>
                </SearchSelect>
              )}
              {filtersActive && (
                <Button variant="ghost" size="sm" onClick={clearFilters}><X className="mr-1 h-4 w-4" />Clear</Button>
              )}
            </div>

            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="min-w-full text-sm">
                <thead className="bg-muted/60">
                  <tr className="text-left text-xs font-semibold text-muted-foreground">
                    <th className="whitespace-nowrap px-3 py-2.5">Operation</th>
                    <th className="px-3 py-2.5">Customer</th>
                    <th className="px-3 py-2.5">Type</th>
                    <th className="px-3 py-2.5">Current stage</th>
                    <th className="px-3 py-2.5">Priority</th>
                    <th className="px-3 py-2.5">Responsible</th>
                    <th className="px-3 py-2.5">Next action</th>
                    <th className="px-3 py-2.5">Target</th>
                    <th className="px-3 py-2.5">PO value</th>
                    <th className="px-3 py-2.5">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {loading && tableRows.length === 0 && (
                    <tr>
                      <td colSpan={10} className="py-14 text-center text-muted-foreground">
                        <Loader2 className="mx-auto mb-2 h-6 w-6 animate-spin text-primary" />
                        Loading operations…
                      </td>
                    </tr>
                  )}
                  {tableRows.map((row) => (
                    <tr
                      key={row.id}
                      className={cn(
                        'cursor-pointer border-t border-border transition-colors hover:bg-muted/60',
                        row.health_status === 'red' && (row.status || 'Active') === 'Active' && 'bg-rose-50/60 hover:bg-rose-50',
                      )}
                      onClick={() => openRow(row.id)}
                    >
                      <td className="whitespace-nowrap px-3 py-3 font-mono text-xs font-semibold text-primary">{row.operation_code}</td>
                      <td className="px-3 py-3">
                        <div className="font-medium text-foreground">{row.customer_name}</div>
                        <div className="max-w-[12rem] truncate text-xs text-muted-foreground">{row.project_name || row.po_number || '—'}</div>
                      </td>
                      <td className="px-3 py-3">{row.operation_type || '—'}</td>
                      <td className="px-3 py-3"><StagePill operation={row} /></td>
                      <td className="px-3 py-3"><PriorityBadge priority={row.priority} /></td>
                      <td className="whitespace-nowrap px-3 py-3">{row.responsible_name || <span className="text-muted-foreground">Unassigned</span>}</td>
                      <td className="px-3 py-3">
                        <div className="max-w-[14rem] truncate">{row.next_action || '—'}</div>
                        <div className={cn('text-xs', row.next_action_date && row.next_action_date < today ? 'font-semibold text-rose-700' : 'text-muted-foreground')}>
                          {row.next_action_date || ''}
                        </div>
                      </td>
                      <td className={cn('whitespace-nowrap px-3 py-3', row.target_date && row.target_date < today && (row.status || 'Active') === 'Active' && 'font-semibold text-rose-700')}>
                        {row.target_date || '—'}
                      </td>
                      <td className="whitespace-nowrap px-3 py-3">{formatMoney(row.po_value)}</td>
                      <td className="px-3 py-3">
                        {(row.status || 'Active') === 'Active' ? <HealthBadge health={row.health_status} /> : (
                          <span className="inline-flex rounded-full border border-border bg-muted px-2 py-0.5 text-xs font-semibold">{row.status}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                  {!loading && tableRows.length === 0 && (
                    <tr>
                      <td colSpan={10} className="py-14 text-center">
                        <FileSearch className="mx-auto mb-2 h-10 w-10 text-muted-foreground/60" />
                        <p className="font-semibold text-foreground">No operations found</p>
                        <p className="mt-1 text-sm text-muted-foreground">
                          {filtersActive ? 'Try changing your filters.' : 'Start one from a won lead, or create an operation.'}
                        </p>
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <p className="text-sm text-muted-foreground">
              {tableRows.length} operation{tableRows.length === 1 ? '' : 's'}
              {card ? ` · ${KPI_CARDS.find((item) => item.key === card)?.label}` : ''}
            </p>
          </Card>
        </>
      )}

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
          <DialogHeader>
            <DialogTitle>New operation</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-2">
              {[
                { key: 'scratch', label: 'Existing client / from scratch', hint: 'A client already in the ledger, or a new name.' },
                { key: 'lead', label: 'From won lead', hint: 'Start from a lead whose Won screen is saved.' },
              ].map((mode) => (
                <button
                  key={mode.key}
                  type="button"
                  onClick={() => {
                    setCreateMode(mode.key);
                    setForm(blankForm);
                  }}
                  className={cn(
                    'rounded-xl border-2 p-3 text-left',
                    createMode === mode.key ? 'border-primary bg-primary/5' : 'border-border hover:border-primary/40',
                  )}
                >
                  <div className="text-sm font-semibold text-foreground">{mode.label}</div>
                  <p className="mt-1 text-xs text-muted-foreground">{mode.hint}</p>
                </button>
              ))}
            </div>

            {createMode === 'lead' ? (
              <div>
                <Label htmlFor="operations-field-1">Won lead</Label>
                <SearchSelect id="operations-field-1"
                  className="mt-1 h-10 w-full rounded-md border border-border px-2 text-sm"
                  value={form.lead_id}
                  onChange={(e) => {
                    const lead = wonLeads.find((item) => item.id === e.target.value);
                    setForm((prev) => ({
                      ...prev,
                      lead_id: e.target.value,
                      customer_name: lead?.company || prev.customer_name,
                      operation_type: lead?.suggested_type || prev.operation_type,
                      po_value: lead?.value || prev.po_value,
                      responsible_employee_id: lead?.assigned_to_employee_id || prev.responsible_employee_id,
                    }));
                  }}
                >
                  <option value="">Select a won enquiry</option>
                  {wonLeads.map((lead) => (
                    <option key={lead.id} value={lead.id}>{lead.company} · {lead.suggested_type}</option>
                  ))}
                </SearchSelect>
              </div>
            ) : (
              <>
                <div>
                  <Label htmlFor="operations-field-2">Existing customer</Label>
                  <SearchSelect id="operations-field-2"
                    className="mt-1 h-10 w-full rounded-md border border-border px-2 text-sm"
                    value={form.customer_id}
                    onChange={(e) => {
                      const customer = customers.find((item) => item.id === e.target.value);
                      setForm((prev) => ({
                        ...prev,
                        customer_id: e.target.value,
                        customer_name: customer?.company_name || customer?.name || prev.customer_name,
                      }));
                    }}
                  >
                    <option value="">Type a name below, or pick from the ledger</option>
                    {customers.map((customer) => (
                      <option key={customer.id} value={customer.id}>
                        {customer.company_name || customer.name}
                      </option>
                    ))}
                  </SearchSelect>
                </div>
                <div>
                  <Label htmlFor="operations-field-3">Customer name</Label>
                  <Input id="operations-field-3"
                    placeholder="Required"
                    value={form.customer_name}
                    onChange={(e) => setForm((p) => ({ ...p, customer_name: e.target.value }))}
                  />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <Label htmlFor="operations-field-4">Old enquiry / ref</Label>
                    <Input id="operations-field-4" value={form.enquiry_id} onChange={(e) => setForm((p) => ({ ...p, enquiry_id: e.target.value }))} />
                  </div>
                  <div>
                    <Label htmlFor="operations-field-5">Quotation</Label>
                    <Input id="operations-field-5" value={form.quotation_id} onChange={(e) => setForm((p) => ({ ...p, quotation_id: e.target.value }))} />
                  </div>
                </div>
              </>
            )}

            <div>
              <Label htmlFor="operations-field-6">Project / requirement</Label>
              <Input id="operations-field-6" value={form.project_name} onChange={(e) => setForm((p) => ({ ...p, project_name: e.target.value }))} />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <Label htmlFor="operations-field-7">PO number</Label>
                <Input id="operations-field-7" value={form.po_number} onChange={(e) => setForm((p) => ({ ...p, po_number: e.target.value }))} />
              </div>
              <div>
                <Label htmlFor="operations-field-8">PO value</Label>
                <Input id="operations-field-8" type="number" value={form.po_value} onChange={(e) => setForm((p) => ({ ...p, po_value: e.target.value }))} />
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <Label htmlFor="operations-field-9">Type</Label>
                <SearchSelect id="operations-field-9" className="mt-1 h-10 w-full rounded-md border border-border px-2 text-sm" value={form.operation_type} onChange={(e) => setForm((p) => ({ ...p, operation_type: e.target.value }))}>
                  {(meta.operation_types || ['Stock & Sell']).map((type) => <option key={type}>{type}</option>)}
                </SearchSelect>
              </div>
              <div>
                <Label htmlFor="operations-field-10">Responsible</Label>
                <SearchSelect id="operations-field-10" className="mt-1 h-10 w-full rounded-md border border-border px-2 text-sm" value={form.responsible_employee_id} onChange={(e) => setForm((p) => ({ ...p, responsible_employee_id: e.target.value }))}>
                  <option value="">Me</option>
                  {employees.map((emp) => (
                    <option key={emp.employee_id || emp.id} value={emp.employee_id || emp.id}>{emp.name}</option>
                  ))}
                </SearchSelect>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <Label htmlFor="operations-field-11">Start date</Label>
                <Input id="operations-field-11" type="date" value={form.start_date} onChange={(e) => setForm((p) => ({ ...p, start_date: e.target.value }))} />
              </div>
              <div>
                <Label htmlFor="operations-field-12">Target completion</Label>
                <Input id="operations-field-12" type="date" value={form.target_date} onChange={(e) => setForm((p) => ({ ...p, target_date: e.target.value }))} />
              </div>
            </div>
            <Button className="w-full" disabled={creating} onClick={submitCreate}>
              {creating ? 'Creating…' : 'Create operation'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default Operations;
