import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import axios from 'axios';
import { toast } from 'sonner';
import { CalendarDays, CheckCircle2, Clock3, Loader2, MapPin, PlayCircle, Search } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import FilePreviewSimple from '@/components/FilePreviewSimple';
import { useAuth } from '@/contexts/AuthContext';
import { useRegisterPageHeader } from '@/contexts/PageHeaderContext';
import { API_ENDPOINT } from '@/lib/apiConfig';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { userHasPermission } from '@/lib/permissions';
import { cn } from '@/lib/utils';

const API = API_ENDPOINT;
const authHeaders = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('token')}` } });

const STATUS_LABEL = {
  scheduled: 'Scheduled',
  in_progress: 'In progress',
  done: 'Done',
  cancelled: 'Cancelled',
};

const STATUS_TONE = {
  scheduled: 'bg-sky-50 text-sky-800 border-sky-200',
  in_progress: 'bg-amber-50 text-amber-800 border-amber-200',
  done: 'bg-emerald-50 text-emerald-800 border-emerald-200',
  cancelled: 'bg-slate-100 text-slate-600 border-slate-200',
};

const CARDS = [
  { key: '', stat: 'total', label: 'All visits', icon: MapPin },
  { key: 'today', stat: 'today', label: 'Today', icon: CalendarDays },
  { key: 'scheduled', stat: 'scheduled', label: 'Scheduled', icon: Clock3 },
  { key: 'in_progress', stat: 'in_progress', label: 'In progress', icon: PlayCircle },
  { key: 'done', stat: 'done', label: 'Done', icon: CheckCircle2 },
];

function statusLabel(status) {
  return STATUS_LABEL[status] || status || '—';
}

function sourceLabel(sourceType) {
  return sourceType === 'service' ? 'Service' : 'Lead';
}

function placeLine(visit) {
  return [visit.site_address, visit.city, visit.state, visit.pincode].filter(Boolean).join(', ') || '—';
}

function localToday() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
}

function photoUrl(photo) {
  if (!photo) return '';
  if (typeof photo === 'string') return photo.trim();
  return String(photo.file_url || photo.url || '').trim();
}

function photoName(photo, index) {
  if (photo && typeof photo === 'object') {
    return String(photo.file_name || photo.name || '').trim() || `Photo ${index + 1}`;
  }
  return `Photo ${index + 1}`;
}

export function SiteVisits() {
  const { user } = useAuth();
  const [stats, setStats] = useState({});
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [status, setStatus] = useState('');
  const [sourceType, setSourceType] = useState('');
  const [todayOnly, setTodayOnly] = useState(false);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState({
    status: 'scheduled',
    findings: '',
    remarks: '',
    actual_date: '',
    check_in: '',
    check_out: '',
  });

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 250);
    return () => clearTimeout(timer);
  }, [search]);

  const today = useMemo(() => localToday(), []);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const params = {
        q: debouncedSearch || undefined,
        status: status || undefined,
        source_type: sourceType || undefined,
        date_from: todayOnly ? today : undefined,
        date_to: todayOnly ? today : undefined,
        page: 1,
        page_size: 200,
      };
      const [listRes, statsRes] = await Promise.all([
        axios.get(`${API}/site-visits`, { ...authHeaders(), params }),
        axios.get(`${API}/site-visits/stats`, authHeaders()),
      ]);
      const rows = Array.isArray(listRes.data?.items) ? listRes.data.items : [];
      setItems(rows);
      setTotal(Number(listRes.data?.total) || rows.length);
      setStats(statsRes.data || {});
      setSelectedId((current) => {
        if (current && rows.some((row) => row.id === current)) return current;
        return rows[0]?.id || null;
      });
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Could not load site visits'));
      setItems([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [debouncedSearch, status, sourceType, todayOnly, today]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return undefined;
    }
    let active = true;
    (async () => {
      try {
        const { data } = await axios.get(`${API}/site-visits/${selectedId}`, authHeaders());
        if (!active) return;
        setDetail(data);
        setForm({
          status: data.status === 'cancelled' ? 'cancelled' : (data.status || 'scheduled'),
          findings: data.findings || '',
          remarks: data.remarks || '',
          actual_date: data.actual_date || '',
          check_in: data.check_in || '',
          check_out: data.check_out || '',
        });
      } catch (err) {
        if (active) toast.error(getApiErrorMessage(err, 'Could not load site visit details'));
      }
    })();
    return () => {
      active = false;
    };
  }, [selectedId]);

  useRegisterPageHeader({
    subtitle: `${total} site visit${total === 1 ? '' : 's'} from lead and service assignments`,
    enabled: true,
  });

  const saveVisit = async () => {
    if (!detail || detail.status === 'cancelled') return;
    setSaving(true);
    try {
      const { data } = await axios.put(`${API}/site-visits/${detail.id}`, form, authHeaders());
      setDetail(data);
      toast.success('Site visit saved');
      await load();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Could not save the site visit'));
    } finally {
      setSaving(false);
    }
  };

  const sourceHref = detail?.source_type === 'service'
    ? (userHasPermission(user, 'service-maintenance') ? `/service-maintenance/${detail.source_id}` : '')
    : (userHasPermission(user, 'leads') ? `/viewlead/${detail?.source_id}` : '');

  const pickCard = (key) => {
    if (key === 'today') {
      setTodayOnly(true);
      setStatus('');
      return;
    }
    setTodayOnly(false);
    setStatus(key);
  };

  return (
    <div className="space-y-4 pb-8" data-testid="site-visits-page">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
        {CARDS.map((card) => {
          const active = card.key === 'today' ? todayOnly : (!todayOnly && status === card.key);
          const Icon = card.icon;
          return (
            <button
              key={card.label}
              type="button"
              onClick={() => pickCard(card.key)}
              className={cn(
                'flex flex-col items-center gap-2 rounded-xl border bg-card px-3 py-4 text-center shadow-sm',
                active ? 'border-primary ring-2 ring-primary/20' : 'border-border',
              )}
            >
              <Icon className="h-4 w-4 text-primary" />
              <span className="text-xs font-medium text-muted-foreground">{card.label}</span>
              <span className="text-2xl font-bold tabular-nums text-foreground">{stats[card.stat] ?? 0}</span>
            </button>
          );
        })}
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(320px,0.85fr)]">
        <Card className="space-y-3 p-4">
          <div className="flex flex-col gap-2 sm:flex-row">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                aria-label="Search site visits"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search customer, visit code, technician, address"
                className="h-10 pl-9"
              />
            </div>
            <select
              aria-label="Source"
              value={sourceType}
              onChange={(e) => setSourceType(e.target.value)}
              className="h-10 rounded-md border border-input bg-card px-2 text-sm"
            >
              <option value="">All sources</option>
              <option value="lead">Lead</option>
              <option value="service">Service</option>
            </select>
            <select
              aria-label="Status"
              value={todayOnly ? '' : status}
              onChange={(e) => {
                setTodayOnly(false);
                setStatus(e.target.value);
              }}
              className="h-10 rounded-md border border-input bg-card px-2 text-sm"
            >
              <option value="">All statuses</option>
              <option value="scheduled">Scheduled</option>
              <option value="in_progress">In progress</option>
              <option value="done">Done</option>
              <option value="cancelled">Cancelled</option>
            </select>
          </div>

          <div className="overflow-auto rounded-xl border border-border">
            {loading ? (
              <div className="flex items-center justify-center gap-2 py-16 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" />
                Loading site visits…
              </div>
            ) : items.length === 0 ? (
              <div className="px-4 py-16 text-center text-sm text-muted-foreground">
                No site visits are assigned yet. A visit appears here after a technician is assigned on a lead or a service request.
              </div>
            ) : (
              <table className="w-full text-sm">
                <thead className="bg-muted/60 text-left text-xs uppercase tracking-wide text-muted-foreground">
                  <tr>
                    <th className="px-3 py-2 font-semibold">Visit</th>
                    <th className="px-3 py-2 font-semibold">Customer</th>
                    <th className="px-3 py-2 font-semibold">Date</th>
                    <th className="px-3 py-2 font-semibold">Technician</th>
                    <th className="px-3 py-2 font-semibold">Source</th>
                    <th className="px-3 py-2 font-semibold">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((row) => (
                    <tr
                      key={row.id}
                      className={cn('cursor-pointer border-t border-border', selectedId === row.id ? 'bg-indigo-50' : 'hover:bg-muted/50')}
                      onClick={() => setSelectedId(row.id)}
                    >
                      <td className="px-3 py-2 font-mono text-xs font-semibold text-indigo-800">{row.visit_code}</td>
                      <td className="px-3 py-2">
                        <p className="font-medium text-foreground">{row.customer_name || '—'}</p>
                        <p className="text-xs text-muted-foreground">{row.contact_name || row.phone || ''}</p>
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">{row.visit_date || '—'}{row.visit_time ? ` · ${row.visit_time}` : ''}</td>
                      <td className="px-3 py-2">{row.technician_name || row.technician_employee_id || '—'}</td>
                      <td className="px-3 py-2">{sourceLabel(row.source_type)} · {row.source_ref || '—'}</td>
                      <td className="px-3 py-2">
                        <span className={cn('inline-flex rounded-full border px-2 py-0.5 text-xs font-medium', STATUS_TONE[row.status] || STATUS_TONE.scheduled)}>
                          {statusLabel(row.status)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          {total > items.length ? (
            <p className="text-xs text-muted-foreground">Showing {items.length} of {total} visits. Narrow the search to see the rest.</p>
          ) : null}
        </Card>

        <Card className="space-y-4 p-4">
          {!detail ? (
            <p className="py-16 text-center text-sm text-muted-foreground">Select a site visit to see the details.</p>
          ) : (
            <>
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="font-mono text-xs font-semibold text-indigo-800">{detail.visit_code}</p>
                  <h2 className="text-lg font-semibold text-foreground">{detail.customer_name || 'Site visit'}</h2>
                  <p className="text-sm text-muted-foreground">{sourceLabel(detail.source_type)} · {detail.source_ref || '—'}</p>
                </div>
                <span className={cn('inline-flex rounded-full border px-2 py-0.5 text-xs font-medium', STATUS_TONE[detail.status] || STATUS_TONE.scheduled)}>
                  {statusLabel(detail.status)}
                </span>
              </div>

              <dl className="grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">
                <div>
                  <dt className="text-xs font-semibold uppercase text-muted-foreground">Contact</dt>
                  <dd>{detail.contact_name || '—'}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold uppercase text-muted-foreground">Phone</dt>
                  <dd>{detail.phone || '—'}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold uppercase text-muted-foreground">Email</dt>
                  <dd>{detail.email || '—'}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold uppercase text-muted-foreground">Assigned by</dt>
                  <dd>{detail.assigned_by_name || '—'}</dd>
                </div>
                <div className="sm:col-span-2">
                  <dt className="text-xs font-semibold uppercase text-muted-foreground">Site</dt>
                  <dd>{placeLine(detail)}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold uppercase text-muted-foreground">Visit date</dt>
                  <dd>{detail.visit_date || '—'}{detail.visit_time ? ` · ${detail.visit_time}` : ''}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold uppercase text-muted-foreground">Assigned to</dt>
                  <dd>{detail.technician_name || detail.technician_employee_id || '—'}{detail.assignee_role === 'engineer' ? ' · Engineer' : ''}</dd>
                </div>
                <div className="sm:col-span-2">
                  <dt className="text-xs font-semibold uppercase text-muted-foreground">Purpose</dt>
                  <dd className="whitespace-pre-wrap">{detail.purpose || '—'}</dd>
                </div>
                {detail.product_name ? (
                  <div className="sm:col-span-2">
                    <dt className="text-xs font-semibold uppercase text-muted-foreground">Product</dt>
                    <dd>{detail.product_name}</dd>
                  </div>
                ) : null}
              </dl>

              {Array.isArray(detail.photos) && detail.photos.some(photoUrl) ? (
                <div className="space-y-2">
                  <p className="text-xs font-semibold uppercase text-muted-foreground">Photos</p>
                  <div className="grid gap-3">
                    {detail.photos.map((photo, index) => {
                      const url = photoUrl(photo);
                      if (!url) return null;
                      return <FilePreviewSimple key={`${url}-${index}`} fileUrl={url} fileName={photoName(photo, index)} />;
                    })}
                  </div>
                </div>
              ) : null}

              {sourceHref ? (
                <Link to={sourceHref} className="text-sm font-medium text-indigo-700 hover:underline">
                  Open the {detail.source_type === 'service' ? 'service request' : 'lead'}
                </Link>
              ) : null}

              <div className="space-y-3 border-t border-border pt-3">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1">
                    <Label htmlFor="site-visit-status">Status</Label>
                    <select
                      id="site-visit-status"
                      value={form.status}
                      disabled={detail.status === 'cancelled' || saving}
                      onChange={(e) => setForm({ ...form, status: e.target.value })}
                      className="h-9 w-full rounded-md border border-input bg-card px-2 text-sm"
                    >
                      <option value="scheduled">Scheduled</option>
                      <option value="in_progress">In progress</option>
                      <option value="done">Done</option>
                      {detail.status === 'cancelled' ? <option value="cancelled">Cancelled</option> : null}
                    </select>
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="site-visit-actual">Actual date</Label>
                    <Input id="site-visit-actual" type="date" value={form.actual_date} disabled={detail.status === 'cancelled' || saving} onChange={(e) => setForm({ ...form, actual_date: e.target.value })} />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="site-visit-in">Check in</Label>
                    <Input id="site-visit-in" type="time" value={form.check_in} disabled={detail.status === 'cancelled' || saving} onChange={(e) => setForm({ ...form, check_in: e.target.value })} />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="site-visit-out">Check out</Label>
                    <Input id="site-visit-out" type="time" value={form.check_out} disabled={detail.status === 'cancelled' || saving} onChange={(e) => setForm({ ...form, check_out: e.target.value })} />
                  </div>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="site-visit-findings">Findings</Label>
                  <textarea
                    id="site-visit-findings"
                    rows={4}
                    value={form.findings}
                    disabled={detail.status === 'cancelled' || saving}
                    onChange={(e) => setForm({ ...form, findings: e.target.value })}
                    className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="site-visit-remarks">Remarks</Label>
                  <textarea
                    id="site-visit-remarks"
                    rows={2}
                    value={form.remarks}
                    disabled={detail.status === 'cancelled' || saving}
                    onChange={(e) => setForm({ ...form, remarks: e.target.value })}
                    className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                  />
                </div>
                <Button type="button" disabled={detail.status === 'cancelled' || saving} onClick={saveVisit}>
                  {saving ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : null}
                  Save visit
                </Button>
              </div>
            </>
          )}
        </Card>
      </div>
    </div>
  );
}

export default SiteVisits;
