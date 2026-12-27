import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { AlertCircle, ArrowLeft, Lock } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useRegisterPageHeader } from '@/contexts/PageHeaderContext';
import { DETAIL_TABS, serviceApi, workflowsForServiceTypes } from '@/lib/serviceUtils';
import { repairProductPath, supplyFromDoc } from '@/components/service/RepairSupply';
import { ProgressSteps, repairProgress, serviceSteps, tabForStep, usesRepairTrack } from '@/components/service/RepairFlow';
import { CreateServiceRequest } from '@/components/service/CreateServiceRequest';
import { PriorityBadge, StatusBadge, useReasonPrompt } from '@/components/service/ServiceFields';
import {
  CustomerTab, FilesTab, HistoryTab, InspectionTab, OverviewTab, VisitsTab, WorkLogTab, errorText,
} from '@/components/service/ServiceTabs';
import { VendorTab } from '@/components/service/VendorTab';
import { ReportTab } from '@/components/service/ReportTab';
import { ProjectExpenses } from '@/components/ProjectExpenses';

const TAB_COMPONENTS = {
  overview: OverviewTab,
  customer: CustomerTab,
  inspection: InspectionTab,
  worklog: WorkLogTab,
  visits: VisitsTab,
  files: FilesTab,
  vendor: VendorTab,
  report: ReportTab,
  history: HistoryTab,
};

function initials(name) {
  const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  return parts.slice(0, 2).map((part) => part[0].toUpperCase()).join('');
}

function repairSteps(service, data) {
  const progress = repairProgress(service, supplyFromDoc(data), data?.pipeline);
  return progress.stages.map((stage) => ({ id: stage.id, label: stage.label, done: progress.done[stage.id] }));
}

export function ServiceRequestDetail() {
  const { serviceId } = useParams();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [detail, setDetail] = useState(null);
  const [meta, setMeta] = useState(null);
  const [lookups, setLookups] = useState(null);
  const [error, setError] = useState('');
  const { ask, dialog } = useReasonPrompt();

  const load = useCallback(async () => {
    try {
      setDetail(await serviceApi.get(`/service-requests/${serviceId}`));
      setError('');
    } catch (err) {
      setError(errorText(err, 'Could not load this service request'));
    }
  }, [serviceId]);

  useEffect(() => {
    setDetail(null);
    load();
  }, [load]);

  useEffect(() => {
    let cancelled = false;
    Promise.all([serviceApi.get('/service/meta'), serviceApi.get('/service/lookups')])
      .then(([m, l]) => { if (!cancelled) { setMeta(m); setLookups(l); } })
      .catch((err) => { if (!cancelled) setError(errorText(err, 'Could not load service settings')); });
    return () => { cancelled = true; };
  }, []);

  /** Runs a mutation that returns the refreshed detail. Failures are shown and re-thrown so forms keep their input. */
  const run = useCallback(async (call, success) => {
    try {
      const result = await call();
      if (result && result.service) setDetail(result);
      if (success) toast.success(success);
      return result;
    } catch (err) {
      toast.error(errorText(err, 'The change could not be saved'));
      throw err;
    }
  }, []);

  /** Locked requests need a reason for every change. Resolves true when saved, false if the user cancelled. */
  const withLock = useCallback((title, fn) => {
    if (!detail?.locked) return fn('').then(() => true);
    return new Promise((resolve) => {
      ask({
        title,
        description: 'This request is completed or closed. The change and your reason are recorded in the history.',
        confirmLabel: 'Save change',
        // If fn throws, the dialog stays open (the caller already showed the error) so the reason is not lost.
        run: async (reason) => {
          await fn(reason);
          resolve(true);
        },
        onCancel: () => resolve(false),
      });
    });
  }, [detail?.locked, ask]);

  const tab = useMemo(() => {
    const wanted = searchParams.get('tab');
    return detail && detail.tabs.includes(wanted) ? wanted : 'overview';
  }, [searchParams, detail]);

  const setTab = (value) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', value);
    setSearchParams(next, { replace: true });
  };

  useRegisterPageHeader({
    subtitle: detail ? `${detail.service.service_code} · ${detail.service.customer_name || ''}` : 'Service request',
    enabled: true,
  });

  if (error && !detail) {
    return (
      <div className="p-6">
        <p className="rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800" role="alert">{error}</p>
        <Button variant="outline" className="mt-3" onClick={() => navigate('/service-maintenance')}>Back to the list</Button>
      </div>
    );
  }
  if (!detail || !meta || !lookups) return <div className="p-6 text-sm text-muted-foreground">Loading service request…</div>;

  if (detail.service.status === 'Draft') {
    return (
      <div className="p-4 md:p-6">
        <CreateServiceRequest
          open
          draftId={detail.service.id}
          meta={meta}
          onClose={() => navigate('/service-maintenance')}
          onCreated={(id, result) => {
            if (result?.draft) {
              load();
              return;
            }
            if (id && id !== detail.service.id) {
              navigate(`/service-maintenance/${id}`, { replace: true });
              return;
            }
            load();
          }}
        />
      </div>
    );
  }

  const s = detail.service;
  const caps = detail.caps;
  const canWork = Boolean(detail.can_edit) && (!detail.locked || caps.manage);

  const saveSection = async (section, value) => {
    const done = await withLock('Reason for editing a locked request', (reason) => run(
      () => serviceApi.put(`/service-requests/${s.id}/sections/${section}`, { value, reason }),
      'Saved',
    ));
    if (!done) throw new Error('cancelled');
  };

  const ctx = {
    id: s.id, detail, meta, lookups, run, reload: load, withLock, ask, canWork, caps,
    locked: detail.locked, saveSection, openTab: setTab,
  };
  const repairPath = repairProductPath(workflowsForServiceTypes(s.service_types, meta), s.service_types);
  // Until the service is chosen there is no inspection or work to show, only the steps on the Overview.
  const intakePhase = !s.service_type;
  // The warranty / warehouse track is tracked on the Overview, so the on-site inspection and work tabs are not needed.
  const onTrack = !intakePhase && !repairPath && usesRepairTrack(s, detail.data);
  let visibleTabs = detail.tabs;
  if (repairPath || intakePhase) visibleTabs = detail.tabs.filter((key) => ['overview', 'customer', 'files', 'history'].includes(key));
  else if (onTrack) visibleTabs = detail.tabs.filter((key) => !['inspection', 'worklog', 'vendor'].includes(key));
  const activeTab = visibleTabs.includes(tab) ? tab : 'overview';
  const Panel = TAB_COMPONENTS[activeTab];

  return (
    <div className="space-y-4 p-4 md:p-6" data-testid="service-detail">
      <div className="rounded-xl border border-border bg-card p-4 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-wrap items-center gap-3">
            <Button variant="outline" size="sm" onClick={() => navigate('/service-maintenance')}>
              <ArrowLeft className="mr-1 h-4 w-4" />Back to all requests
            </Button>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-xl font-bold text-foreground">{s.service_code}</h2>
                <StatusBadge status={s.status} />
                <PriorityBadge priority={s.priority} />
                {detail.overdue && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 text-xs font-semibold text-rose-700">
                    <AlertCircle className="h-3 w-3" />Overdue
                  </span>
                )}
              </div>
              <p className="mt-0.5 truncate text-sm text-muted-foreground">
                {[s.customer_name, s.product_name, (s.service_types || []).join(', ') || s.service_type || 'Service type pending'].filter(Boolean).join(' · ')}
                {s.lead_id && (
                  <>
                    {' · '}
                    <Link className="text-primary hover:underline" to={`/viewlead/${s.lead_id}`}>{s.lead_label || 'Open lead'}</Link>
                  </>
                )}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-full bg-primary/10 text-sm font-semibold text-primary">
              {initials(s.assigned_name)}
            </span>
            <div className="text-sm leading-tight">
              <div className="font-semibold text-foreground">{s.assigned_name || 'Unassigned'}</div>
              <div className="text-xs text-muted-foreground">Technician</div>
            </div>
          </div>
        </div>
        {detail.locked && !repairPath && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-border bg-muted p-2 text-xs text-foreground">
            <Lock className="h-3.5 w-3.5" />
            This request is {s.status.toLowerCase()}.
            {caps.manage ? ' You can change it as a service manager; each change needs a reason.' : ' Only a service manager can change it.'}
          </div>
        )}
      </div>

      {!repairPath && (
        <ProgressSteps
          steps={serviceSteps(s, { ...(detail.data || {}), report: { status: detail.report_status } })}
          onOpen={(step) => {
            const target = tabForStep(s.workflow, step.id);
            setTab(visibleTabs.includes(target) ? target : 'overview');
          }}
        />
      )}
      {repairPath && activeTab !== 'overview' && (
        <ProgressSteps title="Repair progress" steps={repairSteps(s, detail.data)} onOpen={() => setTab('overview')} />
      )}

        <Tabs value={activeTab} onValueChange={setTab}>
        <div className="overflow-x-auto">
          <TabsList className="inline-flex w-max">
            {visibleTabs.map((key) => <TabsTrigger key={key} value={key}>{DETAIL_TABS[key] || key}</TabsTrigger>)}
          </TabsList>
        </div>
      </Tabs>

      <div>{Panel ? <Panel ctx={ctx} /> : null}</div>
      <ProjectExpenses projectType="service" projectId={s.id} />
      {dialog}
    </div>
  );
}

export default ServiceRequestDetail;
