import React, { useEffect, useState } from 'react';
import axios from 'axios';
import { API_ENDPOINT } from '@/lib/apiConfig';

const API = API_ENDPOINT;

function money(value) {
  return `₹${Number(value || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function ProjectExpenses({ projectType, projectId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!projectType || !projectId) return undefined;
    let active = true;
    axios
      .get(`${API}/expenses/by-project`, {
        params: { project_type: projectType, project_id: projectId },
        headers: { Authorization: `Bearer ${localStorage.getItem('token')}` },
      })
      .then((res) => {
        if (active) {
          setData(res.data || { items: [], total: 0, approved: 0 });
          setError('');
        }
      })
      .catch(() => {
        if (active) {
          setData({ items: [], total: 0, approved: 0 });
          setError('Could not load expenses for this job.');
        }
      });
    return () => {
      active = false;
    };
  }, [projectType, projectId]);

  const items = Array.isArray(data?.items) ? data.items : [];

  return (
    <section className="rounded-xl border border-border bg-white p-4 shadow-sm" data-testid="project-expenses">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-foreground">Expenses on this job</h3>
          <p className="text-xs text-muted-foreground">Travel and site expenses tagged to this {projectType === 'service' ? 'service request' : 'lead'}.</p>
        </div>
        <div className="text-right">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Spent</p>
          <p className="text-lg font-bold tabular-nums text-foreground">{money(data?.total)}</p>
          <p className="text-xs text-muted-foreground">Approved {money(data?.approved)}</p>
        </div>
      </div>
      {error ? <p className="mt-3 text-sm text-rose-700">{error}</p> : null}
      {!error && data && items.length === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">No expenses have been tagged to this job yet.</p>
      ) : null}
      {items.length > 0 ? (
        <div className="mt-3 overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead>
              <tr className="border-b text-left text-xs uppercase tracking-wide text-muted-foreground">
                <th className="py-2 pr-3">Employee</th>
                <th className="py-2 pr-3">Category</th>
                <th className="py-2 pr-3">Date</th>
                <th className="py-2 pr-3 text-right">Amount</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id} className="border-b border-border">
                  <td className="py-2 pr-3">{item.employee_name || '—'}</td>
                  <td className="py-2 pr-3">{item.category || '—'}</td>
                  <td className="py-2 pr-3">{item.created_at ? new Date(item.created_at).toLocaleDateString('en-IN') : '—'}</td>
                  <td className="py-2 pr-3 text-right tabular-nums">{money(item.amount)}</td>
                  <td className="py-2">{item.status || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}

export default ProjectExpenses;
