import { SearchSelect } from '@/components/ui/search-select';
import React, { useState, useEffect } from 'react';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { Card } from '@/components/ui/card';
import { useAuth } from '@/contexts/AuthContext';
import { toast } from 'sonner';
import { LogOut, FileText, Calendar } from 'lucide-react';
import { todayISTDateString } from '@/utils/date';

import { API_ENDPOINT, BACKEND_BASE_URL } from '@/lib/apiConfig';

const BACKEND_URL = BACKEND_BASE_URL;
const API = API_ENDPOINT;

export const Workspace = () => {
  const { user } = useAuth();
  const [logs, setLogs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [summary, setSummary] = useState('');
  const [selectedMonth, setSelectedMonth] = useState(() => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  });
  const [employees, setEmployees] = useState([]);
  const [filterEmployeeId, setFilterEmployeeId] = useState('');

  const canViewAll = ['Admin', 'HR', 'Manager'].includes(user?.role);

  useEffect(() => {
    fetchLogs();
    if (canViewAll) fetchEmployees();
  }, [selectedMonth, filterEmployeeId]);

  const fetchEmployees = async () => {
    try {
      const res = await axios.get(`${API}/employees`, {
        headers: { Authorization: `Bearer ${localStorage.getItem('token')}` }
      });
      setEmployees(res.data);
    } catch {
      // ignore
    }
  };

  const fetchLogs = async () => {
    try {
      const params = new URLSearchParams({ month: selectedMonth });
      if (canViewAll && filterEmployeeId) params.append('employee_id', filterEmployeeId);
      const response = await axios.get(`${API}/daily-work-logs?${params}`, {
        headers: { Authorization: `Bearer ${localStorage.getItem('token')}` }
      });
      setLogs(response.data);
    } catch (error) {
      toast.error('Failed to load work logs');
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!summary.trim()) {
      toast.error('Please enter your day summary');
      return;
    }
    const today = todayISTDateString();
    setSubmitting(true);
    try {
      await axios.post(
        `${API}/daily-work-logs`,
        {
          employee_id: user.employee_id,
          employee_name: user.name,
          log_date: today,
          summary: summary.trim()
        },
        { headers: { Authorization: `Bearer ${localStorage.getItem('token')}` } }
      );
      toast.success('Daily work log submitted successfully');
      setSummary('');
      fetchLogs();
    } catch (error) {
      toast.error(error.response?.data?.detail || 'Failed to submit work log');
    } finally {
      setSubmitting(false);
    }
  };

  const today = todayISTDateString();

  if (loading && logs.length === 0) {
    return (
      <div className="flex items-center justify-center h-64">
        <div role="status" aria-label="Loading" className="h-8 w-8 animate-spin rounded-full border-2 border-muted border-t-primary" />
      </div>
    );
  }

  return (
    <div className="space-y-6" data-testid="workspace-page">
      <div>
        <h1 className="text-[1.35rem] sm:text-2xl font-semibold tracking-tight text-foreground">Workspace</h1>
        <p className="text-muted-foreground text-sm mt-1">Log your day&apos;s work before you log off</p>
      </div>

      {/* Submit today's work log - only for users with employee_id */}
      {user?.employee_id && (
        <Card className="p-5 sm:p-6">
          <h2 className="text-sm font-semibold tracking-tight text-foreground mb-4 flex items-center gap-2">
            <LogOut className="h-5 w-5 text-amber-600" />
            End of Day Summary
          </h2>
          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="summary" className="text-sm font-semibold text-foreground">
                What did you work on today? (Brief summary)
              </Label>
              <textarea
                id="summary"
                value={summary}
                onChange={(e) => setSummary(e.target.value)}
                placeholder="e.g. Completed API for reports, fixed login bug, attended standup..."
                rows={4}
                className="w-full rounded-lg border border-input px-4 py-3 text-sm focus:border-primary/60 focus:outline-none focus:ring-2 focus:ring-ring/30 resize-none"
              />
            </div>
            <div className="flex items-center gap-3">
              <Button
                type="submit"
                disabled={submitting}
              >
                {submitting ? 'Submitting...' : 'Submit Work Log'}
              </Button>
              <span className="text-xs text-muted-foreground">Date: {today}</span>
            </div>
          </form>
        </Card>
      )}

      {/* Past logs */}
      <Card className="p-5 sm:p-6">
        <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4 mb-4">
          <h2 className="text-sm font-semibold tracking-tight text-foreground flex items-center gap-2">
            <FileText className="h-5 w-5" />
            Work Log History
          </h2>
          <div className="flex gap-2 items-center">
            <input
              type="month"
              value={selectedMonth}
              onChange={(e) => setSelectedMonth(e.target.value)}
              className="rounded-lg border border-input px-3 py-2 text-sm"
            />
            {canViewAll && (
              <SearchSelect
                value={filterEmployeeId}
                onChange={(e) => setFilterEmployeeId(e.target.value)}
                className="rounded-lg border border-input px-3 py-2 text-sm min-w-[160px]"
              >
                <option value="">All employees</option>
                {employees.map((emp) => (
                  <option key={emp.employee_id} value={emp.employee_id}>
                    {emp.name} ({emp.employee_id})
                  </option>
                ))}
              </SearchSelect>
            )}
          </div>
        </div>

        <div className="space-y-4">
          {logs.map((log) => (
            <div
              key={log.id}
              className="border border-border rounded-lg p-4 bg-muted/50 hover:bg-muted"
            >
              <div className="flex items-center justify-between gap-2 mb-2">
                <span className="font-medium text-foreground">{log.employee_name}</span>
                <span className="text-sm text-muted-foreground flex items-center gap-1">
                  <Calendar className="h-4 w-4" />
                  {log.log_date}
                </span>
              </div>
              <p className="text-sm text-foreground whitespace-pre-wrap">{log.summary}</p>
            </div>
          ))}
        </div>

        {logs.length === 0 && (
          <div className="py-12 text-center text-muted-foreground">
            <FileText className="h-12 w-12 mx-auto mb-2 opacity-20" />
            <p>No work logs for this period</p>
          </div>
        )}
      </Card>
    </div>
  );
};
