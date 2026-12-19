import { SearchSelect } from '@/components/ui/search-select';
import React, { useState, useEffect, useMemo } from 'react';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { ResponsiveTable } from '@/components/ui/responsive-table';
import { useAuth } from '@/contexts/AuthContext';
import { toast } from 'sonner';
import {
  Clock,
  Calendar,
  LogIn,
  LogOut,
  AlertCircle,
  User,
  TrendingDown,
  MapPin,
  Briefcase,
  Check,
  X,
  ChevronLeft,
  ChevronRight,
  LayoutGrid,
  UserCheck,
  Search,
  Filter,
  Download
} from 'lucide-react';
import { format, startOfMonth, endOfMonth, subMonths, addMonths, eachDayOfInterval, getDate, isToday as isTodayDate, isWeekend, subDays } from 'date-fns';
import { formatISTDate, formatISTDateTime, todayISTDateString } from '@/utils/date';
import { presentDayCredit, formatDayCount } from '@/utils/attendanceGridMetrics';
import {
  LATE_THRESHOLD_MINUTES,
  classifyPunchInNow,
  isEarlyPunchOutNow,
  isLatePunchOutNow,
  punchReasonDialogTitle,
  punchReasonDialogDescription,
} from '@/utils/attendanceRules';

import { API_ENDPOINT, BACKEND_BASE_URL } from '@/lib/apiConfig';

const BACKEND_URL = BACKEND_BASE_URL;
const API = API_ENDPOINT;

// Helper function to format punch times in IST (HH:MM:SS format)
const formatPunchTime = (punchTimeStr) => {
  if (!punchTimeStr) return '–';
  
  // If it's a full ISO timestamp, parse it and convert to IST
  if (punchTimeStr.includes('T')) {
    try {
      const date = new Date(punchTimeStr);
      // Format using Intl with IST timezone
      const istTime = new Intl.DateTimeFormat('en-IN', {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
        timeZone: 'Asia/Kolkata'
      }).format(date);
      return istTime + ' IST';
    } catch {
      return punchTimeStr;
    }
  }
  
  // If it's just HH:MM:SS format, display as is (assuming already in IST)
  if (punchTimeStr.match(/^\d{2}:\d{2}:\d{2}$/)) {
    return punchTimeStr + ' IST';
  }
  
  // If it's HH:MM format, add seconds
  if (punchTimeStr.match(/^\d{2}:\d{2}$/)) {
    return punchTimeStr + ':00 IST';
  }
  
  return punchTimeStr;
};

const csvCell = (value) => {
  const text = value == null ? '' : String(value);
  if (/[",\n\r]/.test(text)) return `"${text.replace(/"/g, '""')}"`;
  return text;
};

// Helper function to format current time in IST (HH:MM:SS format)
const formatCurrentTimeIST = (date) => {
  if (!date) return '';
  const istTime = new Intl.DateTimeFormat('en-IN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
    timeZone: 'Asia/Kolkata',
  }).format(date);
  return istTime;
};

// Helper function to format current date in IST
const formatCurrentDateIST = (date) => {
  if (!date) return '';
  return new Intl.DateTimeFormat('en-IN', {
    weekday: 'long',
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    timeZone: 'Asia/Kolkata',
  }).format(date);
};

const GRID_PAGE_SIZE = 15;

const nameInitials = (name) => {
  if (!name || typeof name !== 'string') return '?';
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
  return name.trim().slice(0, 2).toUpperCase();
};

/** Visual cell for month grid: letter + colors (tooltips / logic unchanged from prior statuses). */
const deriveDayCellModel = (record, isFutureDate, isSunday, isHoliday) => {
  let statusText = '';
  let letter = '–';
  let circleClass = 'bg-muted text-muted-foreground';

  if (isSunday || isHoliday) {
    statusText = isSunday ? 'Sunday' : 'Holiday';
    letter = '–';
    circleClass = 'bg-sky-100 text-sky-600 ring-1 ring-sky-200/80';
    return { letter, circleClass, statusText };
  }
  if (isFutureDate) {
    statusText = 'No Data';
    letter = '–';
    circleClass = 'bg-muted text-slate-300';
    return { letter, circleClass, statusText };
  }
  if (!record) {
    statusText = 'Absent';
    letter = 'X';
    circleClass = 'bg-rose-500 text-white shadow-sm';
    return { letter, circleClass, statusText };
  }
  if (record.is_tour === 1) {
    if (record.tour_approval_status === 'approved') {
      statusText = 'Tour (Approved)';
      letter = 'T';
      circleClass = 'bg-fuchsia-400 text-white shadow-sm';
    } else {
      statusText = 'Tour (Pending)';
      letter = 'T';
      circleClass = 'bg-rose-500 text-white shadow-sm';
    }
    return { letter, circleClass, statusText };
  }
  if (record.status === 'Leave') {
    statusText = 'Leave';
    letter = 'L';
    circleClass = 'bg-sky-500 text-white shadow-sm';
    return { letter, circleClass, statusText };
  }
  if (record.status === 'Half Day') {
    statusText = 'Half day';
    letter = 'H';
    circleClass = 'bg-teal-500 text-white shadow-sm';
    return { letter, circleClass, statusText };
  }
  if (record.status === 'Present') {
    statusText = 'Present';
    letter = 'P';
    circleClass = 'bg-emerald-500 text-white shadow-sm';
    return { letter, circleClass, statusText };
  }
  if (record.status === 'Late') {
    statusText = 'Late (approval pending)';
    letter = 'O';
    circleClass = 'bg-amber-500 text-white shadow-sm';
    return { letter, circleClass, statusText };
  }
  if (record.status === 'Incomplete') {
    statusText = 'Checked in (no punch-out yet)';
    letter = 'O';
    circleClass = 'bg-orange-400 text-white shadow-sm';
    return { letter, circleClass, statusText };
  }
  if (record.status === 'Pending Approval') {
    statusText = 'Pending approval';
    letter = '!';
    circleClass = 'bg-violet-500 text-white shadow-sm';
    return { letter, circleClass, statusText };
  }
  statusText = record.status || 'Absent';
  letter = 'X';
  circleClass = 'bg-rose-500 text-white shadow-sm';
  return { letter, circleClass, statusText };
};

/** Phone version of one employee's month grid row: stats + a 7-column calendar. */
function AttendanceMobileGridCard({ empData, gridMonth, holidays, lateCount, dept }) {
  const [year, month] = gridMonth.split('-').map(Number);
  const monthStart = new Date(year, month - 1, 1);
  const days = eachDayOfInterval({ start: monthStart, end: endOfMonth(monthStart) });
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  let totalWorkingDays = 0;
  let presentDays = 0;
  let halfDayCount = 0;
  let tourCount = 0;

  const cells = days.map((day) => {
    const dateStr = format(day, 'yyyy-MM-dd');
    const dayDate = new Date(day);
    dayDate.setHours(0, 0, 0, 0);
    const isFutureDate = dayDate > today;
    const isSunday = day.getDay() === 0;
    const isHoliday = holidays.includes(dateStr);
    const record = empData.records[dateStr];
    const model = deriveDayCellModel(record, isFutureDate, isSunday, isHoliday);
    if (!isFutureDate && !isSunday && !isHoliday) {
      totalWorkingDays += 1;
      const credit = presentDayCredit(record);
      if (credit > 0) presentDays += credit;
      if (record?.status === 'Half Day') halfDayCount += 1;
      if (record?.is_tour === 1 && record?.tour_approval_status === 'approved') tourCount += 1;
    }
    return { day, dateStr, model, isToday: dayDate.getTime() === today.getTime() };
  });

  const stats = [
    { label: 'Present', value: `${formatDayCount(presentDays)}/${totalWorkingDays}`, tone: 'text-foreground' },
    { label: 'Half day', value: halfDayCount, tone: 'text-teal-600' },
    { label: 'Tours', value: tourCount, tone: 'text-fuchsia-600' },
    { label: 'Late', value: lateCount, tone: 'text-amber-600' },
  ];

  return (
    <article
      aria-label={`Attendance for ${empData.employee_name}`}
      className="overflow-hidden rounded-2xl border border-border bg-card shadow-soft"
    >
      <div className="flex items-center gap-3 p-4 pb-3">
        <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-primary/10 text-sm font-bold text-primary">
          {nameInitials(empData.employee_name)}
        </div>
        <div className="min-w-0">
          <p className="truncate font-semibold text-foreground">{empData.employee_name}</p>
          <p className="truncate text-xs text-muted-foreground">
            {empData.employee_id}
            {dept && dept !== '—' ? ` · ${dept}` : ''}
          </p>
        </div>
      </div>
      <dl className="grid grid-cols-4 divide-x divide-border border-y border-border bg-muted/40">
        {stats.map((s) => (
          <div key={s.label} className="px-1 py-2.5 text-center">
            <dd className={`text-base font-bold tabular-nums ${s.tone}`}>{s.value}</dd>
            <dt className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">{s.label}</dt>
          </div>
        ))}
      </dl>
      <div className="p-3">
        <div className="mb-1 grid grid-cols-7 text-center text-[10px] font-bold uppercase text-muted-foreground" aria-hidden="true">
          {['S', 'M', 'T', 'W', 'T', 'F', 'S'].map((d, i) => (
            <span key={i}>{d}</span>
          ))}
        </div>
        <div className="grid grid-cols-7 gap-y-1.5">
          {Array.from({ length: monthStart.getDay() }).map((_, i) => (
            <span key={`pad-${i}`} />
          ))}
          {cells.map(({ day, dateStr, model, isToday }) => (
            <div
              key={dateStr}
              role="img"
              aria-label={`${format(day, 'EEEE d MMMM')}: ${model.statusText}`}
              className="flex flex-col items-center gap-0.5"
            >
              <span className={`text-[10px] tabular-nums ${isToday ? 'font-bold text-primary' : 'text-muted-foreground'}`}>{getDate(day)}</span>
              <span
                className={`flex h-7 w-7 items-center justify-center rounded-full text-[11px] font-bold leading-none ${model.circleClass} ${isToday ? 'ring-2 ring-primary ring-offset-1' : ''}`}
              >
                {model.letter}
              </span>
            </div>
          ))}
        </div>
      </div>
    </article>
  );
}

export const Attendance = () => {
  const { user, checkTodayWorkLog } = useAuth();
  const [attendance, setAttendance] = useState([]);
  const [todayAttendance, setTodayAttendance] = useState(null);
  const [todaySessions, setTodaySessions] = useState([]);
  const [totalWorkHours, setTotalWorkHours] = useState(0);
  const [isPunchedIn, setIsPunchedIn] = useState(false);
  const [employees, setEmployees] = useState([]);
  const [selectedEmployee, setSelectedEmployee] = useState('');
  const [summaryMonth, setSummaryMonth] = useState(format(new Date(), 'yyyy-MM'));
  const [attendanceSummary, setAttendanceSummary] = useState([]);
  const [report, setReport] = useState([]);
  const [lateDetails, setLateDetails] = useState([]);
  const [latePunchInRequests, setLatePunchInRequests] = useState([]);
  const [loading, setLoading] = useState(true);
  const [currentTime, setCurrentTime] = useState(new Date());
  const [startDate, setStartDate] = useState(format(new Date(), 'yyyy-MM-dd'));
  const [endDate, setEndDate] = useState(format(new Date(), 'yyyy-MM-dd'));
  const [activeTab, setActiveTab] = useState('punch'); // punch | report | late | summary | tour | grid | latepunchin
  const [reportLoading, setReportLoading] = useState(false);
  const [lateLoading, setLateLoading] = useState(false);
  const [punchLoading, setPunchLoading] = useState(false);
  const [tourPending, setTourPending] = useState([]);
  const [tourLoading, setTourLoading] = useState(false);
  const [tourStatusFilter, setTourStatusFilter] = useState('Pending');
  const [tourEmployeeFilter, setTourEmployeeFilter] = useState('');
  const [latePunchInLoading, setLatePunchInLoading] = useState(false);
  const [latePunchOutRequests, setLatePunchOutRequests] = useState([]);
  const [latePunchOutLoading, setLatePunchOutLoading] = useState(false);
  const [halfDayPunchInRequests, setHalfDayPunchInRequests] = useState([]);
  const [halfDayPunchInLoading, setHalfDayPunchInLoading] = useState(false);
  const [earlyPunchOutRequests, setEarlyPunchOutRequests] = useState([]);
  const [earlyPunchOutLoading, setEarlyPunchOutLoading] = useState(false);
  const [latePunchInStatusFilter, setLatePunchInStatusFilter] = useState('Pending');
  const [latePunchOutStatusFilter, setLatePunchOutStatusFilter] = useState('Pending');
  const [halfDayPunchInStatusFilter, setHalfDayPunchInStatusFilter] = useState('Pending');
  const [earlyPunchOutStatusFilter, setEarlyPunchOutStatusFilter] = useState('Pending');
  const [latePunchInEmployeeFilter, setLatePunchInEmployeeFilter] = useState('');
  const [latePunchOutEmployeeFilter, setLatePunchOutEmployeeFilter] = useState('');
  const [showPunchOutWorkLogDialog, setShowPunchOutWorkLogDialog] = useState(false);
  const [workLogSummary, setWorkLogSummary] = useState('');
  const [isSubmittingWorkLog, setIsSubmittingWorkLog] = useState(false);
  const [pendingPunchAction, setPendingPunchAction] = useState(null);
  const [showLateReasonDialog, setShowLateReasonDialog] = useState(false);
  const [lateReasonText, setLateReasonText] = useState('');
  const [pendingLatePunch, setPendingLatePunch] = useState(null); // { action, employeeId, punchType }
  const [showTourReasonDialog, setShowTourReasonDialog] = useState(false);
  const [tourPlaceText, setTourPlaceText] = useState('');
  const [tourReasonText, setTourReasonText] = useState('');
  const [pendingTourPunch, setPendingTourPunch] = useState(null); // { action, employeeId, lateReason }

  // Grid view states
  const [gridMonth, setGridMonth] = useState(format(new Date(), 'yyyy-MM'));
  const [gridData, setGridData] = useState({});
  const [lateLogins, setLateLogins] = useState({});  // {empId: {count: X}}
  const [gridLoading, setGridLoading] = useState(false);
  const [gridViewMode, setGridViewMode] = useState('month'); // 'today' or 'month'
  const [gridSearch, setGridSearch] = useState('');
  const [gridDepartmentFilter, setGridDepartmentFilter] = useState('');
  const [gridPage, setGridPage] = useState(1);

  // Regularize states
  const [regularizeEmployee, setRegularizeEmployee] = useState('');
  const [regularizeDate, setRegularizeDate] = useState(format(new Date(), 'yyyy-MM-dd'));
  const [regularizeAction, setRegularizeAction] = useState('present');
  const [regularizeLoading, setRegularizeLoading] = useState(false);
  
  // Holidays
  const [holidays, setHolidays] = useState([]);

  // Attendance permissions:
  // - Admin/HR: full attendance management (grid, regularize, report, late)
  // - Accountant: limited (grid + self punch in/out only, no employee selector)
  const canManageAttendance = ['Admin', 'HR', 'Accountant'].includes(user?.role); // legacy flag used in non-punch sections
  const canSelectPunchEmployee = ['Admin', 'HR'].includes(user?.role);
  const canManageAttendanceFull = ['Admin', 'HR'].includes(user?.role);
  const canManageAttendanceGrid = ['Admin', 'HR', 'Accountant'].includes(user?.role);
  /** Employees (and others not on the admin grid) can open a personal month grid with only their rows */
  const canViewOwnAttendanceGrid = !canManageAttendanceGrid && !!user?.employee_id;
  const canApproveTour = ['Admin', 'Manager'].includes(user?.role);
  const showAttendanceTabs = canManageAttendance || canApproveTour || canViewOwnAttendanceGrid;

  const authHeader = () => ({ Authorization: `Bearer ${localStorage.getItem('token')}` });

  useEffect(() => {
    fetchEmployees();
    fetchAttendance();
    if (!canSelectPunchEmployee) {
      fetchTodayAttendanceWithSessions();
    }
    const timer = setInterval(() => setCurrentTime(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    if (user?.employee_id && !canSelectPunchEmployee) {
      setSelectedEmployee(user.employee_id);
    }
  }, [user]);

  useEffect(() => {
    fetchAttendance();
  }, [selectedEmployee, user?.employee_id]);

  useEffect(() => {
    if (user) fetchAttendanceSummary(summaryMonth);
  }, [summaryMonth, user]);

  // Set grid view as default for admin users
  useEffect(() => {
    if (canManageAttendanceGrid) {
      setActiveTab('grid');
    }
  }, [canManageAttendanceGrid]);

  const fetchEmployees = async () => {
    try {
      const res = await axios.get(`${API}/employees`, { headers: authHeader() });
      setEmployees(res.data);
    } catch {
      toast.error('Failed to load employees');
    }
  };

  const fetchAttendance = async () => {
    try {
      const month = format(new Date(), 'yyyy-MM');
      const res = await axios.get(`${API}/attendance`, { params: { month }, headers: authHeader() });
      setAttendance(res.data);
      const employeeId = canSelectPunchEmployee ? selectedEmployee : user?.employee_id;
      if (employeeId) {
        const todayStr = format(new Date(), 'yyyy-MM-dd');
        const todayRecord = res.data.find(
          (r) => r.employee_id === employeeId && r.date === todayStr
        );
        setTodayAttendance(todayRecord || null);
      } else {
        setTodayAttendance(null);
      }
    } catch {
      toast.error('Failed to load attendance');
    } finally {
      setLoading(false);
    }
  };

  const fetchAttendanceSummary = async (month) => {
    try {
      const year = parseInt((month || '').split('-')[0], 10);
      const [attRes, holidayRes] = await Promise.all([
        axios.get(`${API}/attendance`, { params: { month }, headers: authHeader() }),
        axios.get(`${API}/government-holidays`, { params: { year }, headers: authHeader() })
      ]);

      const records = Array.isArray(attRes.data) ? attRes.data : [];
      const holidaySet = new Set((holidayRes.data || []).map((h) => h.date));
      const today = new Date();
      today.setHours(0, 0, 0, 0);

      const allDays = eachDayOfInterval({
        start: new Date(`${month}-01`),
        end: endOfMonth(new Date(`${month}-01`))
      });

      const byEmployee = {};
      records.forEach((r) => {
        if (!byEmployee[r.employee_id]) {
          byEmployee[r.employee_id] = {
            employee_id: r.employee_id,
            employee_name:
              r.employee_name ||
              employees.find((e) => e.employee_id === r.employee_id)?.name ||
              r.employee_id,
            records: {}
          };
        }
        byEmployee[r.employee_id].records[r.date] = r;
      });

      const lateThresholdMinutes = LATE_THRESHOLD_MINUTES;
      const rows = Object.values(byEmployee).map((emp) => {
        let totalDays = 0;
        let presentDays = 0;
        let lateDays = 0;

        allDays.forEach((day) => {
          const dateStr = format(day, 'yyyy-MM-dd');
          const isSunday = day.getDay() === 0;
          const isHoliday = holidaySet.has(dateStr);
          const dayDate = new Date(day);
          dayDate.setHours(0, 0, 0, 0);
          const isFutureDate = dayDate > today;

          if (!isFutureDate && !isSunday && !isHoliday) {
            totalDays += 1;
            const rec = emp.records[dateStr];
            const credit = presentDayCredit(rec);
            if (credit > 0) presentDays += credit;
          }
        });

        let halfDayDays = 0;
        Object.values(emp.records).forEach((rec) => {
          if (rec?.status === 'Half Day') halfDayDays += 1;
        });

        Object.values(emp.records).forEach((rec) => {
          if (rec?.is_tour === 1) return;
          const punchIn = rec?.punch_in;
          if (!punchIn || typeof punchIn !== 'string') return;
          const parts = punchIn.split(':');
          const h = parseInt(parts[0], 10);
          const m = parseInt(parts[1], 10) || 0;
          if (Number.isNaN(h)) return;
          if (h * 60 + m > lateThresholdMinutes) lateDays += 1;
        });

        return {
          employee_id: emp.employee_id,
          employee_name: emp.employee_name,
          present_days: presentDays,
          late_days: lateDays,
          half_day_days: halfDayDays,
          absent_days: Math.max(totalDays - presentDays, 0),
          total_days: totalDays
        };
      });

      const visibleRows = canManageAttendance
        ? rows
        : rows.filter((r) => r.employee_id === user?.employee_id);
      setAttendanceSummary(visibleRows);
    } catch {
      toast.error('Failed to load summary');
    }
  };

  const downloadMonthlyOverview = () => {
    if (!attendanceSummary.length) {
      toast.error('No summary to download for this month');
      return;
    }
    const header = canManageAttendance
      ? ['Employee', 'Employee ID', 'Present', 'Late', 'Half Day', 'Absent', 'Total Days']
      : ['Summary', 'Present', 'Late', 'Half Day', 'Absent', 'Total Days'];
    const lines = [
      header.map(csvCell).join(','),
      ...attendanceSummary.map((row) => {
        const present = formatDayCount(row.present_days);
        const absent = formatDayCount(row.absent_days);
        if (canManageAttendance) {
          return [
            csvCell(row.employee_name),
            csvCell(row.employee_id),
            csvCell(present),
            csvCell(row.late_days),
            csvCell(row.half_day_days),
            csvCell(absent),
            csvCell(row.total_days)
          ].join(',');
        }
        return [
          csvCell('My Attendance'),
          csvCell(present),
          csvCell(row.late_days),
          csvCell(row.half_day_days),
          csvCell(absent),
          csvCell(row.total_days)
        ].join(',');
      })
    ];
    const blob = new Blob([`\uFEFF${lines.join('\n')}`], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `Attendance_Monthly_Overview_${summaryMonth}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    toast.success('Monthly overview downloaded');
  };

  const fetchTodayAttendanceWithSessions = async () => {
    try {
      const res = await axios.get(`${API}/attendance/today`, { headers: authHeader() });
      const data = res.data;
      setTodayAttendance(data.attendance);
      setTodaySessions(data.sessions || []);
      setTotalWorkHours(data.total_work_hours || 0);
      setIsPunchedIn(data.is_punched_in || false);
    } catch (err) {
      console.error('Failed to fetch today attendance:', err);
    }
  };

  const fetchReport = async () => {
    setReportLoading(true);
    try {
      const params = { start_date: startDate, end_date: endDate };
      if (canManageAttendance && selectedEmployee) params.employee_id = selectedEmployee;
      const res = await axios.get(`${API}/attendance/report`, { params, headers: authHeader() });
      setReport(res.data);
    } catch {
      toast.error('Failed to load report');
    } finally {
      setReportLoading(false);
    }
  };

  const fetchLateDetails = async () => {
    setLateLoading(true);
    try {
      const params = { start_date: startDate, end_date: endDate };
      if (canManageAttendance && selectedEmployee) params.employee_id = selectedEmployee;
      const res = await axios.get(`${API}/attendance/late-details`, { params, headers: authHeader() });
      setLateDetails(res.data);
    } catch {
      toast.error('Failed to load late details');
    } finally {
      setLateLoading(false);
    }
  };

  const fetchTourPending = async (status = tourStatusFilter) => {
    if (!canApproveTour) return;
    setTourLoading(true);
    try {
      const res = await axios.get(`${API}/attendance/tour-pending`, {
        params: { status: (status || 'Pending').toLowerCase() },
        headers: authHeader()
      });
      setTourPending(res.data);
    } catch {
      toast.error('Failed to load tour requests');
    } finally {
      setTourLoading(false);
    }
  };

  const fetchLatePunchInRequests = async (status = latePunchInStatusFilter) => {
    if (!canManageAttendanceFull) return;
    setLatePunchInLoading(true);
    try {
      const res = await axios.get(`${API}/attendance/late-punch-in-requests?status=${encodeURIComponent(status)}`, { headers: authHeader() });
      setLatePunchInRequests(res.data || []);
    } catch (err) {
      console.error('Failed to load late punch-in requests:', err);
      toast.error('Failed to load late punch-in requests');
    } finally {
      setLatePunchInLoading(false);
    }
  };

  const handleApproveLatePunchIn = async (requestId, status, reason = '') => {
    try {
      const res = await axios.post(
        `${API}/attendance/late-punch-in-approve`,
        { request_id: requestId, status, reason },
        { headers: authHeader() }
      );
      toast.success(res.data.message);
      fetchLatePunchInRequests(latePunchInStatusFilter);
      fetchAttendance();
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to process request');
    }
  };

  const fetchLatePunchOutRequests = async (status = latePunchOutStatusFilter) => {
    if (!canManageAttendanceFull) return;
    setLatePunchOutLoading(true);
    try {
      const res = await axios.get(`${API}/attendance/late-punch-out-requests?status=${encodeURIComponent(status)}`, { headers: authHeader() });
      setLatePunchOutRequests(res.data || []);
    } catch (err) {
      console.error('Failed to load late punch-out requests:', err);
      toast.error('Failed to load late punch-out requests');
    } finally {
      setLatePunchOutLoading(false);
    }
  };

  const handleApproveLatePunchOut = async (requestId, status, reason = '') => {
    try {
      const res = await axios.post(
        `${API}/attendance/late-punch-out-approve`,
        { request_id: requestId, status, reason },
        { headers: authHeader() }
      );
      toast.success(res.data.message);
      fetchLatePunchOutRequests(latePunchOutStatusFilter);
      fetchAttendance();
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to process request');
    }
  };

  const fetchHalfDayPunchInRequests = async (status = halfDayPunchInStatusFilter) => {
    if (!canManageAttendanceFull) return;
    setHalfDayPunchInLoading(true);
    try {
      const res = await axios.get(`${API}/attendance/half-day-punch-in-requests?status=${encodeURIComponent(status)}`, { headers: authHeader() });
      setHalfDayPunchInRequests(res.data || []);
    } catch (err) {
      console.error('Failed to load half-day punch-in requests:', err);
      toast.error('Failed to load half-day punch-in requests');
    } finally {
      setHalfDayPunchInLoading(false);
    }
  };

  const handleApproveHalfDayPunchIn = async (requestId, status, reason = '') => {
    try {
      const res = await axios.post(
        `${API}/attendance/half-day-punch-in-approve`,
        { request_id: requestId, status, reason },
        { headers: authHeader() }
      );
      toast.success(res.data.message);
      fetchHalfDayPunchInRequests(halfDayPunchInStatusFilter);
      fetchAttendance();
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to process request');
    }
  };

  const fetchEarlyPunchOutRequests = async (status = earlyPunchOutStatusFilter) => {
    if (!canManageAttendanceFull) return;
    setEarlyPunchOutLoading(true);
    try {
      const res = await axios.get(`${API}/attendance/early-punch-out-requests?status=${encodeURIComponent(status)}`, { headers: authHeader() });
      setEarlyPunchOutRequests(res.data || []);
    } catch (err) {
      console.error('Failed to load early punch-out requests:', err);
      toast.error('Failed to load early punch-out requests');
    } finally {
      setEarlyPunchOutLoading(false);
    }
  };

  const handleApproveEarlyPunchOut = async (requestId, status, reason = '') => {
    try {
      const res = await axios.post(
        `${API}/attendance/early-punch-out-approve`,
        { request_id: requestId, status, reason },
        { headers: authHeader() }
      );
      toast.success(res.data.message);
      fetchEarlyPunchOutRequests(earlyPunchOutStatusFilter);
      fetchAttendance();
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to process request');
    }
  };

  const handleApproveAllLatePunchIn = async () => {
    const pendingRows = (latePunchInRequests || []).filter(
      (req) =>
        (req.status || req.request_status || latePunchInStatusFilter) === 'Pending' &&
        (!latePunchInEmployeeFilter || req.employee_name === latePunchInEmployeeFilter)
    );
    if (!pendingRows.length) {
      toast.error('No pending late punch-in requests to approve');
      return;
    }
    if (!window.confirm(`Approve all ${pendingRows.length} pending late punch-in request(s)?`)) return;
    setLatePunchInLoading(true);
    try {
      await Promise.all(
        pendingRows.map((req) =>
          axios.post(
            `${API}/attendance/late-punch-in-approve`,
            { request_id: req.id, status: 'Approved', reason: '' },
            { headers: authHeader() }
          )
        )
      );
      toast.success(`Approved ${pendingRows.length} late punch-in request(s)`);
      fetchLatePunchInRequests(latePunchInStatusFilter);
      fetchAttendance();
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to approve all late punch-in requests');
    } finally {
      setLatePunchInLoading(false);
    }
  };

  const handleApproveAllLatePunchOut = async () => {
    const pendingRows = (latePunchOutRequests || []).filter(
      (req) =>
        (req.status || req.request_status || latePunchOutStatusFilter) === 'Pending' &&
        (!latePunchOutEmployeeFilter || req.employee_name === latePunchOutEmployeeFilter)
    );
    if (!pendingRows.length) {
      toast.error('No pending late punch-out requests to approve');
      return;
    }
    if (!window.confirm(`Approve all ${pendingRows.length} pending late punch-out request(s)?`)) return;
    setLatePunchOutLoading(true);
    try {
      await Promise.all(
        pendingRows.map((req) =>
          axios.post(
            `${API}/attendance/late-punch-out-approve`,
            { request_id: req.id, status: 'Approved', reason: '' },
            { headers: authHeader() }
          )
        )
      );
      toast.success(`Approved ${pendingRows.length} late punch-out request(s)`);
      fetchLatePunchOutRequests(latePunchOutStatusFilter);
      fetchAttendance();
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to approve all late punch-out requests');
    } finally {
      setLatePunchOutLoading(false);
    }
  };

  const fetchMonthlyAttendanceGrid = async (monthStr) => {
    if (!canManageAttendanceGrid && !canViewOwnAttendanceGrid) return;
    setGridLoading(true);
    try {
      const month = monthStr || gridMonth;
      const year = parseInt(month.split('-')[0]);
      
      // Fetch attendance records
      const res = await axios.get(`${API}/attendance`, { params: { month }, headers: authHeader() });
      const gridRecords = canViewOwnAttendanceGrid && user?.employee_id
        ? res.data.filter((r) => r.employee_id === user.employee_id)
        : res.data;

      // Count late logins per employee for this month (punched in after 9:15 AM)
      const lateThresholdMinutes = LATE_THRESHOLD_MINUTES;
      const lateLoginMap = {};
      gridRecords.forEach((record) => {
        // Tour punches are handled separately on the grid (do not count as "late logins")
        if (record.is_tour === 1) return;

        const punchIn = record.punch_in;
        if (!punchIn || typeof punchIn !== 'string') return;

        const parts = punchIn.split(':');
        const h = parseInt(parts[0], 10);
        const m = parseInt(parts[1], 10) || 0;
        if (Number.isNaN(h)) return;

        const punchMinutes = h * 60 + m;
        if (punchMinutes > lateThresholdMinutes) {
          if (!lateLoginMap[record.employee_id]) {
            lateLoginMap[record.employee_id] = { count: 0 };
          }
          lateLoginMap[record.employee_id].count += 1;
        }
      });

      // Organize attendance records by employee_id and date
      const gridMap = {};
      gridRecords.forEach((record) => {
        if (!gridMap[record.employee_id]) {
          gridMap[record.employee_id] = {
            employee_id: record.employee_id,
            employee_name: record.employee_name || employees.find(e => e.employee_id === record.employee_id)?.name || record.employee_id,
            records: {}
          };
        }
        gridMap[record.employee_id].records[record.date] = record;
      });

      setLateLogins(lateLoginMap);
      
      setGridData(gridMap);
      fetchHolidays(year);
    } catch (err) {
      console.error('Failed to load monthly attendance grid:', err);
      toast.error('Failed to load attendance grid');
    } finally {
      setGridLoading(false);
    }
  };

  const fetchHolidays = async (year) => {
    try {
      const res = await axios.get(`${API}/government-holidays`, { params: { year }, headers: authHeader() });
      setHolidays(res.data.map(h => h.date));
    } catch (err) {
      console.error('Failed to load holidays:', err);
    }
  };

  const handleRegularizeAttendance = async () => {
    if (!regularizeEmployee || !regularizeDate) {
      toast.error('Please select both employee and date');
      return;
    }

    setRegularizeLoading(true);
    try {
      const payload = {
        employee_id: regularizeEmployee,
        date: regularizeDate,
        action: regularizeAction
      };
      const res = await axios.post(`${API}/attendance/regularize`, payload, { headers: authHeader() });
      toast.success(res.data?.message || 'Attendance regularized successfully');
      fetchMonthlyAttendanceGrid(gridMonth);
      setRegularizeEmployee('');
      setRegularizeDate(format(new Date(), 'yyyy-MM-dd'));
      setRegularizeAction('present');
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to regularize attendance');
    } finally {
      setRegularizeLoading(false);
    }
  };

  useEffect(() => {
    if (canApproveTour && activeTab === 'tour') fetchTourPending(tourStatusFilter);
    if (canManageAttendanceFull && activeTab === 'latepunchin') fetchLatePunchInRequests(latePunchInStatusFilter);
    if (canManageAttendanceFull && activeTab === 'latepunchout') fetchLatePunchOutRequests(latePunchOutStatusFilter);
    if (canManageAttendanceFull && activeTab === 'halfdaypunchin') fetchHalfDayPunchInRequests(halfDayPunchInStatusFilter);
    if (canManageAttendanceFull && activeTab === 'earlypunchout') fetchEarlyPunchOutRequests(earlyPunchOutStatusFilter);
  }, [canApproveTour, canManageAttendanceFull, activeTab, user?.role, latePunchInStatusFilter, latePunchOutStatusFilter, tourStatusFilter]);

  // Auto-load report on tab open and whenever report filters change.
  useEffect(() => {
    if (canManageAttendanceFull && activeTab === 'report') {
      fetchReport();
    }
  }, [canManageAttendanceFull, activeTab, startDate, endDate, selectedEmployee]);

  useEffect(() => {
    if ((canManageAttendanceGrid || canViewOwnAttendanceGrid) && activeTab === 'grid') {
      fetchMonthlyAttendanceGrid(gridMonth);
    }
  }, [gridMonth, activeTab, canManageAttendanceGrid, canViewOwnAttendanceGrid]);

  const getLocation = (options = { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 }) =>
    new Promise((resolve, reject) => {
      if (!navigator.geolocation) {
        reject(new Error('Location is not supported by your browser'));
        return;
      }
      navigator.geolocation.getCurrentPosition(
        (pos) => resolve({ lat: pos.coords.latitude, lng: pos.coords.longitude }),
        (err) => {
          const code = err?.code;
          let message = err?.message || 'Unable to get your location';
          if (code === 1) message = 'Location permission denied. Allow location access and try again.';
          else if (code === 2) message = 'Location unavailable. Check GPS/network and try again.';
          else if (code === 3) message = 'Location request timed out. Try again.';
          reject(new Error(message));
        },
        options
      );
    });

  /** Prefer precise GPS; fall back to coarser/cached position so punch is not blocked on desktop. */
  const getLocationWithFallback = async () => {
    try {
      return await getLocation({ enableHighAccuracy: true, timeout: 12000, maximumAge: 0 });
    } catch (firstErr) {
      try {
        return await getLocation({ enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 });
      } catch {
        throw firstErr;
      }
    }
  };

  const handlePunch = async (action) => {
    const employeeId = canSelectPunchEmployee ? selectedEmployee : user?.employee_id;
    if (!employeeId) {
      toast.error('Employee information not available');
      return;
    }

    // For punch_out by employees (non-admins), require work log first
    if (action === 'punch_out' && !canSelectPunchEmployee) {
      try {
        const workLogStatus = await checkTodayWorkLog();
        if (!workLogStatus?.has_logged_today) {
          // Work log not submitted, show dialog to force submission
          setWorkLogSummary('');
          setPendingPunchAction(action); // Store that we need to punch out after work log
          setShowPunchOutWorkLogDialog(true);
          return; // Stop here, don't punch out yet
        }
      } catch (err) {
        console.error('Failed to check work log:', err);
        toast.error('Unable to verify work log status');
        return;
      }
    }

    const now = new Date();
    if (action === 'punch_in') {
      const punchInKind = classifyPunchInNow(now);
      if (punchInKind === 'late') {
        setPendingLatePunch({ action, employeeId, punchType: 'late_in' });
        setLateReasonText('');
        setShowLateReasonDialog(true);
        return;
      }
      if (punchInKind === 'half_day') {
        setPendingLatePunch({ action, employeeId, punchType: 'half_day_in' });
        setLateReasonText('');
        setShowLateReasonDialog(true);
        return;
      }
    }
    if (action === 'punch_out') {
      if (isEarlyPunchOutNow(now)) {
        setPendingLatePunch({ action, employeeId, punchType: 'early_out' });
        setLateReasonText('');
        setShowLateReasonDialog(true);
        return;
      }
      if (isLatePunchOutNow(now)) {
        setPendingLatePunch({ action, employeeId, punchType: 'late_out' });
        setLateReasonText('');
        setShowLateReasonDialog(true);
        return;
      }
    }

    await executePunch(action, employeeId, '');
  };

  const handleSubmitLateReasonAndPunch = async () => {
    const reason = lateReasonText.trim();
    if (!reason) {
      toast.error('Please enter a reason before submitting for admin approval');
      return;
    }
    if (!pendingLatePunch?.action || !pendingLatePunch?.employeeId) {
      setShowLateReasonDialog(false);
      return;
    }
    setShowLateReasonDialog(false);
    const { action, employeeId } = pendingLatePunch;
    setPendingLatePunch(null);
    setLateReasonText('');
    await executePunch(action, employeeId, reason);
  };

  const handleCancelLateReasonDialog = () => {
    setShowLateReasonDialog(false);
    setPendingLatePunch(null);
    setLateReasonText('');
  };

  const executePunch = async (action, employeeId, lateReason = '', tourPlace = '', tourReason = '') => {
    let latitude = null;
    let longitude = null;
    setPunchLoading(true);
    if (!canSelectPunchEmployee) {
      try {
        const loc = await getLocationWithFallback();
        latitude = loc.lat;
        longitude = loc.lng;
      } catch (err) {
        // Office geofence is optional in this deployment. If GPS fails, still try punch;
        // backend will reject only when office location is configured and required.
        console.warn('Punch without browser location:', err?.message || err);
      }
    }
    try {
      const payload = { employee_id: employeeId, action };
      if (latitude != null) payload.latitude = latitude;
      if (longitude != null) payload.longitude = longitude;
      if (lateReason) payload.late_reason = lateReason;
      if (tourPlace) payload.tour_place = tourPlace;
      if (tourReason) payload.tour_reason = tourReason;
      const res = await axios.post(`${API}/attendance/punch`, payload, { headers: authHeader() });
      const msg = res.data?.message || (action === 'punch_in' ? 'Punch In recorded' : 'Punch Out recorded');
      if (res.data?.is_tour) {
        toast.info(msg);
      } else {
        toast.success(msg);
      }
      fetchAttendance();
      if (!canSelectPunchEmployee) {
        fetchTodayAttendanceWithSessions();
        window.dispatchEvent(
          new CustomEvent('crm-attendance-changed', {
            detail: { isPunchedIn: action === 'punch_in' },
          }),
        );
      }
    } catch (err) {
      const detail = err.response?.data?.detail || 'Punch failed';
      if (typeof detail === 'string' && detail.toLowerCase().includes('location is required')) {
        toast.error(detail);
      } else if (typeof detail === 'string' && detail.toLowerCase().includes('tour place and reason are required')) {
        setPendingTourPunch({ action, employeeId, lateReason });
        setTourPlaceText('');
        setTourReasonText('');
        setShowTourReasonDialog(true);
      } else if (
        action === 'punch_out' &&
        typeof detail === 'string' &&
        (detail.toLowerCase().includes('work summary') || detail.toLowerCase().includes('work log'))
      ) {
        setPendingPunchAction('punch_out');
        setWorkLogSummary('');
        setShowPunchOutWorkLogDialog(true);
        toast.error(detail);
      } else {
        toast.error(detail);
      }
    } finally {
      setPunchLoading(false);
    }
  };

  const handleSubmitTourReasonAndPunch = async () => {
    const place = tourPlaceText.trim();
    const reason = tourReasonText.trim();
    if (!place || !reason) {
      toast.error('Tour place and reason are required');
      return;
    }
    if (!pendingTourPunch?.action || !pendingTourPunch?.employeeId) {
      setShowTourReasonDialog(false);
      return;
    }
    setShowTourReasonDialog(false);
    const { action, employeeId, lateReason } = pendingTourPunch;
    setPendingTourPunch(null);
    setTourPlaceText('');
    setTourReasonText('');
    await executePunch(action, employeeId, lateReason || '', place, reason);
  };

  const handleCancelTourReasonDialog = () => {
    setShowTourReasonDialog(false);
    setPendingTourPunch(null);
    setTourPlaceText('');
    setTourReasonText('');
  };

  const continuePunchAfterWorkLog = async () => {
    if (!pendingPunchAction) return;
    const employeeId = user?.employee_id;
    const action = pendingPunchAction;
    setPendingPunchAction(null);
    const now = new Date();
    if (action === 'punch_out' && isEarlyPunchOutNow(now)) {
      setPendingLatePunch({ action: 'punch_out', employeeId, punchType: 'early_out' });
      setLateReasonText('');
      setShowLateReasonDialog(true);
    } else if (action === 'punch_out' && isLatePunchOutNow(now)) {
      setPendingLatePunch({ action: 'punch_out', employeeId, punchType: 'late_out' });
      setLateReasonText('');
      setShowLateReasonDialog(true);
    } else {
      await executePunch(action, employeeId, '');
    }
  };

  const handleSubmitPunchOutWorkLog = async () => {
    if (!workLogSummary.trim()) {
      toast.error('Please enter your work summary');
      return;
    }

    setIsSubmittingWorkLog(true);
    try {
      // Must match backend attendance calendar day (IST), not UTC from toISOString()
      let today = todayISTDateString();
      try {
        const status = await checkTodayWorkLog();
        if (status?.today) today = status.today;
      } catch (_) {
        /* use IST fallback */
      }
      await axios.post(
        `${API}/daily-work-logs`,
        {
          employee_id: user.employee_id,
          employee_name: user.name,
          log_date: today,
          summary: workLogSummary.trim()
        },
        { headers: authHeader() }
      );
      toast.success('Work log submitted successfully');
      setWorkLogSummary('');
      setShowPunchOutWorkLogDialog(false);
      await continuePunchAfterWorkLog();
    } catch (error) {
      const detail = error.response?.data?.detail || 'Failed to submit work log';
      // Already logged for today — proceed with punch out
      if (typeof detail === 'string' && detail.toLowerCase().includes('already submitted')) {
        setWorkLogSummary('');
        setShowPunchOutWorkLogDialog(false);
        await continuePunchAfterWorkLog();
      } else {
        toast.error(detail);
      }
    } finally {
      setIsSubmittingWorkLog(false);
    }
  };

  const handleTourApprove = async (attendanceId, status) => {
    try {
      await axios.post(
        `${API}/attendance/tour-approve`,
        { attendance_id: attendanceId, status },
        { headers: authHeader() }
      );
      toast.success(status === 'approved' ? 'Tour approved' : 'Tour rejected');
      fetchTourPending(tourStatusFilter);
      fetchAttendance();
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Action failed');
    }
  };

  const handleApproveAllTours = async () => {
    const pendingRows = (tourPending || []).filter(
      (row) =>
        (row.tour_approval_status || 'pending') === 'pending' &&
        (!tourEmployeeFilter || row.employee_name === tourEmployeeFilter)
    );
    if (!pendingRows.length) {
      toast.error('No pending tour requests to approve');
      return;
    }
    if (!window.confirm(`Approve all ${pendingRows.length} pending tour request(s)?`)) return;
    setTourLoading(true);
    try {
      await Promise.all(
        pendingRows.map((row) =>
          axios.post(
            `${API}/attendance/tour-approve`,
            { attendance_id: row.id, status: 'approved' },
            { headers: authHeader() }
          )
        )
      );
      toast.success(`Approved ${pendingRows.length} tour request(s)`);
      fetchTourPending(tourStatusFilter);
      fetchAttendance();
    } catch (err) {
      toast.error(err.response?.data?.detail || 'Failed to approve all tour requests');
    } finally {
      setTourLoading(false);
    }
  };

  const gridRowsSorted = useMemo(() => {
    const rows = Object.values(gridData);
    return rows.sort((a, b) => (a.employee_name || '').localeCompare(b.employee_name || ''));
  }, [gridData]);

  const departmentOptions = useMemo(() => {
    const set = new Set();
    (employees || []).forEach((e) => {
      const d = (e.department || '').trim();
      if (d) set.add(d);
    });
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [employees]);

  const getDeptForGridRow = (empId) =>
    (employees || []).find((e) => e.employee_id === empId)?.department?.trim() || '—';

  const filteredGridRowsForTable = useMemo(() => {
    let rows = gridRowsSorted;
    const q = gridSearch.trim().toLowerCase();
    if (q) {
      rows = rows.filter(
        (r) =>
          (r.employee_name || '').toLowerCase().includes(q) ||
          String(r.employee_id || '')
            .toLowerCase()
            .includes(q)
      );
    }
    if (gridDepartmentFilter) {
      rows = rows.filter((r) => getDeptForGridRow(r.employee_id) === gridDepartmentFilter);
    }
    return rows;
  }, [gridRowsSorted, gridSearch, gridDepartmentFilter, employees]);

  const gridPageCount = Math.max(1, Math.ceil(filteredGridRowsForTable.length / GRID_PAGE_SIZE));

  const daysInGridMonth = useMemo(() => {
    const parts = String(gridMonth || '').split('-');
    const y = parseInt(parts[0], 10);
    const m = parseInt(parts[1], 10);
    if (!y || !m) return 31;
    return eachDayOfInterval({
      start: new Date(y, m - 1, 1),
      end: endOfMonth(new Date(y, m - 1, 1))
    }).length;
  }, [gridMonth]);

  const pagedGridRows = useMemo(() => {
    const start = (gridPage - 1) * GRID_PAGE_SIZE;
    return filteredGridRowsForTable.slice(start, start + GRID_PAGE_SIZE);
  }, [filteredGridRowsForTable, gridPage]);

  useEffect(() => {
    setGridPage(1);
  }, [gridSearch, gridDepartmentFilter, gridMonth, gridViewMode, activeTab]);

  useEffect(() => {
    if (gridPage > gridPageCount) setGridPage(gridPageCount);
  }, [gridPage, gridPageCount]);

  // keep the active tab visible in the horizontally scrolling tab strip (phones)
  useEffect(() => {
    document
      .querySelector('[data-tab-active="true"]')
      ?.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'smooth' });
  }, [activeTab]);

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div role="status" aria-label="Loading" className="h-8 w-8 animate-spin rounded-full border-2 border-muted border-t-primary" />
      </div>
    );
  }

  return (
    <div
      className="space-y-5 sm:space-y-6"
      data-testid="attendance-page"
    >
      {/* Location notice for employees */}
      {!canSelectPunchEmployee && (
        <Card className="p-4 sm:p-5 rounded-2xl border border-amber-200/80 bg-gradient-to-br from-amber-50 to-white shadow-[0_2px_12px_rgba(0,0,0,0.04)] flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-100 text-amber-700">
            <MapPin className="h-5 w-5" />
          </div>
          <div>
            <p className="font-semibold text-amber-950">Location required</p>
            <p className="text-sm text-amber-900/90 mt-1 leading-relaxed">
              Punch in/out uses your device location. Within <strong>50 m of office</strong> = regular attendance. Outside = recorded as <strong>Tour</strong> (official travel) and requires approval from Admin/Manager.
            </p>
          </div>
        </Card>
      )}

      {/* Tabs: admin/HR/accountant full set; employees get punch + personal grid + summary */}
      {showAttendanceTabs && (
        <Card className="sticky top-0 z-20 p-1.5 shadow-soft md:static sm:p-2">
          <div
            role="tablist"
            aria-label="Attendance sections"
            className="flex snap-x items-center gap-1 overflow-x-auto md:flex-wrap [scrollbar-width:none] [&::-webkit-scrollbar]:hidden [&_button]:min-h-[44px] [&_button]:shrink-0 [&_button]:snap-start [&_button]:whitespace-nowrap"
          >
            {[
              { id: 'punch', label: 'Mark Attendance', icon: Clock, show: true },
              {
                id: 'grid',
                label: canViewOwnAttendanceGrid ? 'My grid' : 'Grid view',
                icon: LayoutGrid,
                show: canManageAttendanceGrid || canViewOwnAttendanceGrid
              },
              { id: 'regularize', label: 'Regularize', icon: UserCheck, show: canManageAttendanceFull },
              { id: 'tour', label: 'Tour requests', icon: Briefcase, show: canApproveTour },
              { id: 'latepunchin', label: 'Late punch-in', icon: LogIn, show: canManageAttendanceFull },
              { id: 'halfdaypunchin', label: 'Half day in', icon: Clock, show: canManageAttendanceFull },
              { id: 'earlypunchout', label: 'Early punch-out', icon: LogOut, show: canManageAttendanceFull },
              { id: 'latepunchout', label: 'Late punch-out', icon: LogOut, show: canManageAttendanceFull },
              { id: 'report', label: 'Reports', icon: Calendar, show: canManageAttendanceFull },
              { id: 'summary', label: 'Monthly summary', icon: TrendingDown, show: true }
            ]
              .filter((t) => t.show)
              .map((tab) => {
                const Icon = tab.icon;
                const on = activeTab === tab.id;
                return (
                  <Button
                    key={tab.id}
                    role="tab"
                    aria-selected={on}
                    data-tab-active={on ? 'true' : undefined}
                    variant="ghost"
                    size="sm"
                    className={`rounded-xl gap-2 px-3.5 sm:px-4 transition-colors ${
                      on
                        ? 'bg-primary/10 text-primary shadow-sm'
                        : 'text-muted-foreground hover:bg-muted hover:text-foreground'
                    }`}
                    onClick={() => setActiveTab(tab.id)}
                  >
                    <Icon className={`h-4 w-4 shrink-0 ${on ? 'text-primary' : 'text-muted-foreground'}`} />
                    <span className="font-medium">{tab.label}</span>
                  </Button>
                );
              })}
          </div>
        </Card>
      )}

      {/* Attendance Grid: all staff (admin) or personal rows only (employee) */}
      {(canManageAttendanceGrid || canViewOwnAttendanceGrid) && activeTab === 'grid' && (
        <Card className="overflow-hidden p-5 sm:p-6">
          {/* <div className="mb-4">
            <h3 className="text-xl sm:text-2xl font-bold tracking-tight text-foreground">
              {canViewOwnAttendanceGrid ? 'My attendance grid' : 'Attendance grid dashboard'}
            </h3>
          </div> */}

          <div className="mb-5 flex flex-wrap items-center justify-between gap-x-3 gap-y-2 rounded-xl border border-border bg-muted/50 px-3 py-2.5 text-xs text-muted-foreground sm:gap-2 sm:px-3 sm:py-2 sm:text-sm">
            <div className="flex min-w-0 items-center gap-2 overflow-x-auto pb-1 md:flex-wrap md:overflow-visible [scrollbar-width:none] [&::-webkit-scrollbar]:hidden [&>span]:shrink-0 [&>span]:whitespace-nowrap">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200/80">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-500 text-[11px] font-bold text-white">
                P
              </span>
              Present
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200/80">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-rose-500 text-[11px] font-bold text-white">
                X
              </span>
              Absent
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200/80">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-sky-500 text-[11px] font-bold text-white">
                L
              </span>
              Leave
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200/80">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-teal-500 text-[11px] font-bold text-white">
                H
              </span>
              Half day
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200/80">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-amber-500 text-[11px] font-bold text-white">
                O
              </span>
              Late / incomplete
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200/80">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-fuchsia-400 text-[11px] font-bold text-white">
                T
              </span>
              Tour
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200/80">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-violet-500 text-[11px] font-bold text-white">
                !
              </span>
              Pending
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200/80">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-sky-100 text-[11px] font-bold text-sky-700 ring-1 ring-sky-200">
                –
              </span>
              Sun / holiday
            </span>
            </div>

            <div className="flex w-full flex-col gap-2 sm:ml-auto sm:w-auto sm:shrink-0 sm:flex-row sm:flex-wrap sm:items-center sm:justify-end">
              <div className="grid grid-cols-2 rounded-lg bg-muted p-1 sm:inline-flex">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => setGridViewMode('today')}
                  className={`h-10 rounded-md px-3 text-sm font-semibold sm:h-9 sm:px-4 ${
                    gridViewMode === 'today'
                      ? 'bg-card text-foreground shadow-sm'
                      : 'text-muted-foreground hover:text-foreground'
                  }`}
                >
                  Today
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => setGridViewMode('month')}
                  className={`h-10 rounded-md px-3 text-sm font-semibold sm:h-9 sm:px-4 ${
                    gridViewMode === 'month'
                      ? 'bg-card text-foreground shadow-sm'
                      : 'text-muted-foreground hover:text-foreground'
                  }`}
                >
                  Month
                </Button>
              </div>
              {gridViewMode === 'month' && (
                <div className="flex items-center gap-1.5">
                  <Calendar className="hidden h-4 w-4 shrink-0 text-primary sm:block" aria-hidden />
                  <div className="flex w-full items-center gap-0.5 rounded-lg border border-border bg-card p-0.5 sm:w-auto">
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      className="h-10 w-10 shrink-0 sm:h-8 sm:w-8"
                      onClick={() => setGridMonth(format(subMonths(new Date(`${gridMonth}-01`), 1), 'yyyy-MM'))}
                      aria-label="Previous month"
                    >
                      <ChevronLeft className="h-4 w-4" />
                    </Button>
                    <input
                      type="month"
                      value={gridMonth}
                      onChange={(e) => setGridMonth(e.target.value)}
                      className="h-10 min-w-0 flex-1 cursor-pointer border-0 bg-transparent px-1 text-center text-sm font-semibold text-foreground outline-none sm:h-8 sm:min-w-[11rem] sm:flex-none"
                    />
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      className="h-10 w-10 shrink-0 sm:h-8 sm:w-8"
                      onClick={() => setGridMonth(format(addMonths(new Date(`${gridMonth}-01`), 1), 'yyyy-MM'))}
                      aria-label="Next month"
                    >
                      <ChevronRight className="h-4 w-4" />
                    </Button>
                  </div>
                </div>
              )}
              {gridViewMode === 'today' && (
                <div className="rounded-xl bg-white px-3 py-1.5 text-center text-xs font-semibold text-foreground ring-1 ring-slate-200 sm:text-sm">
                  {format(new Date(), 'MMM d, yyyy')}
                </div>
              )}
            </div>
          </div>

          {gridViewMode === 'month' && (
            <div className="mb-5 flex flex-col gap-3 sm:flex-row sm:items-center">
              <div className="relative min-w-0 flex-1">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                <input aria-label="Search by name or employee ID…"
                  type="search"
                  value={gridSearch}
                  onChange={(e) => setGridSearch(e.target.value)}
                  placeholder="Search by name or employee ID…"
                  className="h-11 w-full rounded-lg border border-input bg-card pl-10 pr-3 text-sm text-foreground shadow-sm outline-none placeholder:text-muted-foreground focus:border-primary/50 focus:ring-2 focus:ring-ring/20"
                />
              </div>
              {canManageAttendanceGrid && departmentOptions.length > 0 && (
                <div className="relative sm:w-56">
                  <Filter className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                  <SearchSelect
                    value={gridDepartmentFilter}
                    onChange={(e) => setGridDepartmentFilter(e.target.value)}
                    className="h-11 w-full appearance-none rounded-lg border border-input bg-card pl-10 pr-8 text-sm font-medium text-foreground shadow-sm outline-none focus:border-primary/50 focus:ring-2 focus:ring-ring/20"
                  >
                    <option value="">All departments</option>
                    {departmentOptions.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </SearchSelect>
                </div>
              )}
            </div>
          )}

          {gridLoading ? (
            <div className="flex justify-center py-12">
              <div role="status" aria-label="Loading" className="h-8 w-8 animate-spin rounded-full border-2 border-muted border-t-primary" />
            </div>
          ) : gridViewMode === 'today' ? (
            <div className="grid gap-4 sm:grid-cols-1 lg:grid-cols-2">
              {(canManageAttendanceGrid ? employees : user?.employee_id ? [{ employee_id: user.employee_id, name: user.name }] : []).length === 0 ? (
                <p className="col-span-full py-12 text-center text-sm text-muted-foreground">No employee data available.</p>
              ) : (
                (canManageAttendanceGrid ? employees : [{ employee_id: user.employee_id, name: user.name }]).map((emp) => {
                  const todayStr = format(new Date(), 'yyyy-MM-dd');
                  const todayRecord = gridData[emp.employee_id]?.records[todayStr];
                  const dayDate = new Date(todayStr);
                  const isSunday = dayDate.getDay() === 0;
                  const isHoliday = holidays.includes(todayStr);
                  const isFutureDate = false;
                  const record = todayRecord;
                  const { letter, circleClass, statusText } = deriveDayCellModel(
                    record,
                    isFutureDate,
                    isSunday,
                    isHoliday
                  );
                  const displayStatus =
                    todayRecord?.is_tour === 1
                      ? todayRecord?.tour_approval_status === 'approved'
                        ? 'Tour (approved)'
                        : 'Tour (pending)'
                      : todayRecord?.status || 'Absent';
                  let stripClass = 'from-rose-500 to-red-600';
                  if (letter === 'P') stripClass = 'from-emerald-500 to-teal-600';
                  else if (letter === 'L') stripClass = 'from-sky-500 to-blue-600';
                  else if (letter === 'H') stripClass = 'from-teal-500 to-cyan-600';
                  else if (letter === '–') stripClass = 'from-slate-400 to-slate-500';
                  else if (letter === 'O' || letter === '!') stripClass = 'from-amber-500 to-orange-600';
                  else if (letter === 'T')
                    stripClass =
                      todayRecord?.tour_approval_status === 'approved'
                        ? 'from-fuchsia-500 to-pink-600'
                        : 'from-rose-500 to-red-600';
                  const dept =
                    (employees || []).find((e) => e.employee_id === emp.employee_id)?.department?.trim() ||
                    emp.department ||
                    '—';
                  const last7 = eachDayOfInterval({ start: subDays(new Date(), 6), end: new Date() });
                  const todayCutoff = new Date();
                  todayCutoff.setHours(0, 0, 0, 0);
                  return (
                    <div
                      key={emp.employee_id}
                      className="overflow-hidden rounded-2xl border border-border bg-white shadow-[0_2px_12px_rgba(15,23,42,0.06)]"
                    >
                      <div
                        className={`bg-gradient-to-r px-4 py-2.5 text-xs font-bold uppercase tracking-wide text-white ${stripClass}`}
                      >
                        Today: {displayStatus}
                      </div>
                      <div className="space-y-4 p-4 sm:p-5">
                        <div className="flex items-center gap-3">
                          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-muted text-sm font-bold text-muted-foreground ring-2 ring-white shadow-sm">
                            {nameInitials(emp.name)}
                          </div>
                          <div className="min-w-0 flex-1">
                            <p className="truncate font-semibold text-foreground">{emp.name}</p>
                            <p className="text-xs text-muted-foreground">
                              {emp.employee_id}
                              <span className="text-slate-300"> · </span>
                              {dept}
                            </p>
                          </div>
                          <div
                            className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-sm font-bold ${circleClass}`}
                            title={statusText}
                          >
                            {letter}
                          </div>
                        </div>
                        <div>
                          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                            Last 7 days
                          </p>
                          <div className="flex flex-wrap gap-1.5">
                            {last7.map((d) => {
                              const ds = format(d, 'yyyy-MM-dd');
                              const d0 = new Date(d);
                              d0.setHours(0, 0, 0, 0);
                              const isFut = d0 > todayCutoff;
                              const sun = d.getDay() === 0;
                              const hol = holidays.includes(ds);
                              const rec = gridData[emp.employee_id]?.records[ds];
                              const m = deriveDayCellModel(rec, isFut, sun, hol);
                              return (
                                <div
                                  key={ds}
                                  title={`${format(d, 'EEE d MMM')}: ${m.statusText}`}
                                  className={`flex h-8 w-8 items-center justify-center rounded-full text-[11px] font-bold ${m.circleClass}`}
                                >
                                  {m.letter}
                                </div>
                              );
                            })}
                          </div>
                        </div>
                        {showAttendanceTabs && (
                          <Button
                            type="button"
                            variant="outline"
                            className="h-11 w-full rounded-xl border-border font-semibold text-foreground hover:bg-muted"
                            onClick={() => setActiveTab('punch')}
                          >
                            Mark today&apos;s status
                          </Button>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          ) : (
            <>
            <div className="space-y-3 md:hidden">
              {gridRowsSorted.length === 0 ? (
                <p className="rounded-2xl border border-border bg-muted/40 p-8 text-center text-sm text-muted-foreground">No attendance data yet for this month.</p>
              ) : filteredGridRowsForTable.length === 0 ? (
                <p className="rounded-2xl border border-border bg-muted/40 p-8 text-center text-sm text-muted-foreground">No employees match your search or department filter.</p>
              ) : (
                pagedGridRows.map((empData) => (
                  <AttendanceMobileGridCard
                    key={empData.employee_id}
                    empData={empData}
                    gridMonth={gridMonth}
                    holidays={holidays}
                    lateCount={lateLogins[empData.employee_id]?.count || 0}
                    dept={getDeptForGridRow(empData.employee_id)}
                  />
                ))
              )}
            </div>
            <div className="hidden overflow-x-auto rounded-2xl border border-border bg-muted/40 shadow-inner md:block">
              <table className="w-full border-collapse text-xs sm:text-sm">
                <thead>
                  <tr className="border-b border-border/80">
                    <th className="sticky left-0 z-20 min-w-[200px] border-b border-r border-border bg-muted/95 p-3 text-left text-xs font-bold uppercase tracking-wide text-muted-foreground backdrop-blur-sm sm:min-w-[220px]">
                      Employee
                    </th>
                    {(() => {
                      const year = parseInt(gridMonth.split('-')[0]);
                      const month = parseInt(gridMonth.split('-')[1]);
                      const monthStart = new Date(year, month - 1, 1);
                      const monthEnd = endOfMonth(monthStart);
                      const days = eachDayOfInterval({ start: monthStart, end: monthEnd });
                      return days.map((day) => {
                        const dateStr = format(day, 'yyyy-MM-dd');
                        const isSunday = day.getDay() === 0;
                        const isHoliday = holidays.includes(dateStr);
                        return (
                          <th
                            key={dateStr}
                            className={`min-w-[42px] border-b border-l border-border p-1.5 text-center font-semibold sm:min-w-[48px] sm:p-2 ${
                              isSunday || isHoliday
                                ? 'bg-sky-100 text-sky-800'
                                : isWeekend(day)
                                  ? 'bg-muted text-muted-foreground'
                                  : 'bg-white text-foreground'
                            }`}
                            title={format(day, 'EEEE, MMM dd')}
                          >
                            <div className="text-[11px] font-bold leading-none opacity-80">{format(day, 'EEE')}</div>
                            <div className="mt-1 text-xs tabular-nums">{getDate(day)}</div>
                          </th>
                        );
                      });
                    })()}
                    <th className="min-w-[100px] border-b border-l border-border bg-muted p-2 text-center text-xs font-bold uppercase tracking-wide text-muted-foreground">
                      Present / days
                    </th>
                    <th className="min-w-[72px] border-b border-l border-border bg-muted p-2 text-center text-xs font-bold uppercase tracking-wide text-muted-foreground">
                      Half day
                    </th>
                    <th className="min-w-[72px] border-b border-l border-border bg-muted p-2 text-center text-xs font-bold uppercase tracking-wide text-muted-foreground">
                      Tours
                    </th>
                    <th className="min-w-[88px] border-b border-l border-border bg-muted p-2 text-center text-xs font-bold uppercase tracking-wide text-muted-foreground">
                      Late logins
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {gridRowsSorted.length === 0 ? (
                    <tr>
                      <td colSpan={daysInGridMonth + 5} className="p-10 text-center text-sm text-muted-foreground">
                        No attendance data yet for this month.
                      </td>
                    </tr>
                  ) : filteredGridRowsForTable.length === 0 ? (
                    <tr>
                      <td colSpan={daysInGridMonth + 5} className="p-10 text-center text-sm text-muted-foreground">
                        No employees match your search or department filter.
                      </td>
                    </tr>
                  ) : (
                    pagedGridRows.map((empData, rowIdx) => (
                      <tr
                        key={empData.employee_id}
                        className={rowIdx % 2 === 0 ? 'bg-white' : 'bg-muted/80'}
                      >
                        <td className="sticky left-0 z-10 min-w-[200px] border-b border-r border-border bg-inherit p-3 text-left sm:min-w-[220px]">
                          <div className="flex items-center gap-3">
                            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-slate-200/90 text-xs font-bold text-foreground ring-2 ring-white shadow-sm">
                              {nameInitials(empData.employee_name)}
                            </div>
                            <div className="min-w-0">
                              <div className="truncate font-semibold text-foreground">{empData.employee_name}</div>
                              <div className="text-xs font-medium text-muted-foreground">{empData.employee_id}</div>
                              <div className="truncate text-xs text-muted-foreground">
                                {getDeptForGridRow(empData.employee_id)}
                              </div>
                            </div>
                          </div>
                        </td>
                        {(() => {
                          const year = parseInt(gridMonth.split('-')[0]);
                          const month = parseInt(gridMonth.split('-')[1]);
                          const monthStart = new Date(year, month - 1, 1);
                          const monthEnd = endOfMonth(monthStart);
                          const days = eachDayOfInterval({ start: monthStart, end: monthEnd });
                          let totalWorkingDays = 0;
                          let presentDays = 0;
                          let halfDayCount = 0;
                          let tourCount = 0;
                          const lateLoginCount = lateLogins[empData.employee_id]?.count || 0;

                          const cells = days.map((day) => {
                            const dateStr = format(day, 'yyyy-MM-dd');
                            const today = new Date();
                            today.setHours(0, 0, 0, 0);
                            const dayDate = new Date(day);
                            dayDate.setHours(0, 0, 0, 0);
                            const isFutureDate = dayDate > today;
                            const isSunday = day.getDay() === 0;
                            const isHoliday = holidays.includes(dateStr);
                            const record = empData.records[dateStr];
                            const { letter, circleClass, statusText } = deriveDayCellModel(
                              record,
                              isFutureDate,
                              isSunday,
                              isHoliday
                            );
                            const punchHint =
                              record?.punch_in && typeof record.punch_in === 'string'
                                ? ` · Check-in: ${record.punch_in.slice(0, 5)}`
                                : '';

                            // Summary calculation:
                            // Count working days as non-future, non-sunday, non-holiday days.
                            if (!isFutureDate && !isSunday && !isHoliday) {
                              totalWorkingDays += 1;
                              const credit = presentDayCredit(record);
                              if (credit > 0) presentDays += credit;
                              if (record?.status === 'Half Day') halfDayCount += 1;

                              // Count tours
                              if (record?.is_tour === 1 && record?.tour_approval_status === 'approved') {
                                tourCount += 1;
                              }
                            }

                            return (
                              <td
                                key={dateStr}
                                className={`cursor-default border-b border-l border-border p-1.5 text-center transition-colors hover:bg-muted/80 sm:p-2 ${
                                  isWeekend(day) ? 'bg-muted/50' : 'bg-white/80'
                                }`}
                                title={`${empData.employee_name} — ${format(day, 'EEEE, MMM dd')}: ${statusText}${punchHint}`}
                              >
                                <div
                                  className={`mx-auto flex h-8 w-8 items-center justify-center rounded-full text-xs font-bold leading-none ${circleClass}`}
                                >
                                  {letter}
                                </div>
                              </td>
                            );
                          });

                          return (
                            <>
                              {cells}
                              <td className="border-b border-l border-border bg-muted/90 p-2 text-center text-sm font-bold tabular-nums text-foreground whitespace-nowrap">
                                {formatDayCount(presentDays)} / {totalWorkingDays}
                              </td>
                              <td className="border-b border-l border-border bg-muted/90 p-2 text-center text-sm font-bold tabular-nums text-teal-600 whitespace-nowrap">
                                {halfDayCount}
                              </td>
                              <td className="border-b border-l border-border bg-muted/90 p-2 text-center text-sm font-bold tabular-nums text-fuchsia-600 whitespace-nowrap">
                                {tourCount}
                              </td>
                              <td className="border-b border-l border-border bg-muted/90 p-2 text-center text-sm font-bold tabular-nums text-emerald-600 whitespace-nowrap">
                                {lateLoginCount}
                              </td>
                            </>
                          );
                        })()}
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            {filteredGridRowsForTable.length > GRID_PAGE_SIZE && (
              <div className="mt-5 flex flex-col items-stretch justify-between gap-3 rounded-2xl border border-border bg-muted/80 px-4 py-3 sm:flex-row sm:items-center">
                <p className="text-center text-xs text-muted-foreground sm:text-left">
                  Page <span className="font-bold text-foreground">{gridPage}</span> of{' '}
                  <span className="font-bold text-foreground">{gridPageCount}</span>
                  <span className="text-muted-foreground"> · </span>
                  {filteredGridRowsForTable.length} employees
                </p>
                <div className="flex justify-center gap-2 sm:justify-end">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-11 w-11 rounded-xl border-border sm:h-9 sm:w-auto"
                    onClick={() => setGridPage((p) => Math.max(1, p - 1))}
                    disabled={gridPage <= 1}
                    aria-label="Previous page"
                  >
                    <ChevronLeft className="h-4 w-4" />
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-11 w-11 rounded-xl border-border sm:h-9 sm:w-auto"
                    onClick={() => setGridPage((p) => Math.min(gridPageCount, p + 1))}
                    disabled={gridPage >= gridPageCount}
                    aria-label="Next page"
                  >
                    <ChevronRight className="h-4 w-4" />
                  </Button>
                </div>
              </div>
            )}
            </>
          )}
        </Card>
      )}

      {/* Regularize Attendance - Admin only */}
      {canManageAttendanceFull && activeTab === 'regularize' && (
        <Card className="p-4 sm:p-6">
          <div className="mb-6">
            <h3 className="text-lg font-semibold text-foreground">Regularize Attendance</h3>
            <p className="text-sm text-muted-foreground mt-1">Mark an employee as present for a specific date with standard office hours (9:15 AM - 7:00 PM)</p>
          </div>

          <div className="space-y-4 max-w-md">
            <div>
              <label htmlFor="attendance-field-1" className="block text-sm font-medium text-foreground mb-2">Select Employee*</label>
              <SearchSelect id="attendance-field-1"
                value={regularizeEmployee}
                onChange={(e) => setRegularizeEmployee(e.target.value)}
                className="flex h-10 w-full rounded-lg border border-input bg-white px-3 py-2 text-sm text-foreground"
              >
                <option value="">Choose an employee</option>
                {employees.map((emp) => (
                  <option key={emp.employee_id} value={emp.employee_id}>
                    {emp.name} ({emp.employee_id})
                  </option>
                ))}
              </SearchSelect>
            </div>

            <div>
              <label htmlFor="attendance-field-2" className="block text-sm font-medium text-foreground mb-2">Select Date*</label>
              <input id="attendance-field-2"
                type="date"
                value={regularizeDate}
                onChange={(e) => setRegularizeDate(e.target.value)}
                className="flex h-10 w-full rounded-lg border border-input bg-white px-3 py-2 text-sm text-foreground"
              />
            </div>

            <div>
              <label htmlFor="attendance-field-3" className="block text-sm font-medium text-foreground mb-2">Action*</label>
              <SearchSelect id="attendance-field-3"
                value={regularizeAction}
                onChange={(e) => setRegularizeAction(e.target.value)}
                className="flex h-10 w-full rounded-lg border border-input bg-white px-3 py-2 text-sm text-foreground"
              >
                <option value="present">Mark Present</option>
                <option value="absent">Mark Absent</option>
              </SearchSelect>
            </div>

            <div className="bg-indigo-50 border border-indigo-100 rounded-xl p-4 text-sm">
              <p className="text-indigo-950">
                <strong>Note:</strong>{' '}
                {regularizeAction === 'present'
                  ? 'Mark Present sets standard office timings:'
                  : 'Mark Absent clears punch-in/out and sets work hours to 0.'}
              </p>
              {regularizeAction === 'present' && (
                <ul className="text-indigo-800 mt-2 list-disc list-inside space-y-1">
                  <li>Punch In: 9:15 AM</li>
                  <li>Punch Out: 7:00 PM</li>
                </ul>
              )}
            </div>

            <Button
              size="lg"
              className={`w-full h-12 text-white font-semibold min-h-[48px] ${
                regularizeAction === 'present'
                  ? ''
                  : 'bg-destructive text-destructive-foreground hover:bg-destructive/90'
              }`}
              onClick={handleRegularizeAttendance}
              disabled={!regularizeEmployee || !regularizeDate || regularizeLoading}
            >
              {regularizeLoading ? (
                <span className="flex items-center gap-2 justify-center">
                  <span className="animate-spin rounded-full h-5 w-5 border-2 border-white border-t-transparent" />
                  Regularizing...
                </span>
              ) : (
                regularizeAction === 'present' ? 'Mark Present' : 'Mark Absent'
              )}
            </Button>
          </div>
        </Card>
      )}

      {/* Punch In/Out - punch tab when tabs shown; always when no tab bar */}
      {(activeTab === 'punch' || !showAttendanceTabs) && (
        <Card className="p-4 sm:p-6">
          <h3 className="text-base sm:text-lg font-semibold text-foreground mb-4">Mark Attendance</h3>

          {!canSelectPunchEmployee && user && (
            <div className="mb-6 p-4 bg-muted/50 rounded-xl border border-border">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-indigo-50">
                  <User className="h-5 w-5 text-indigo-600" />
                </div>
                <div>
                  <p className="font-medium text-foreground">{user.name}</p>
                  <p className="text-sm text-muted-foreground">{user.employee_id} · {user.department || 'N/A'}</p>
                </div>
              </div>
            </div>
          )}

          {canSelectPunchEmployee && (
            <div className="mb-6">
              <label htmlFor="attendance-field-4" className="block text-sm font-medium text-foreground mb-2">Select Employee</label>
              <SearchSelect id="attendance-field-4"
                data-testid="employee-select"
                value={selectedEmployee}
                onChange={(e) => setSelectedEmployee(e.target.value)}
                className="flex h-10 w-full rounded-lg border border-input bg-white px-3 py-2 text-sm text-foreground"
              >
                <option value="">Select an employee</option>
                {employees.map((emp) => (
                  <option key={emp.employee_id} value={emp.employee_id}>
                    {emp.name} ({emp.employee_id})
                  </option>
                ))}
              </SearchSelect>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 sm:gap-4">
            <Button
              size="lg"
              className="h-14 sm:h-20 text-base sm:text-lg font-semibold min-h-[48px]"
              onClick={() => handlePunch('punch_in')}
              disabled={canSelectPunchEmployee ? (todayAttendance?.is_active_session === 1 || punchLoading) : (isPunchedIn || punchLoading)}
              data-testid="punch-in-button"
            >
              {punchLoading ? (
                <span className="flex items-center gap-2"><span className="animate-spin rounded-full h-5 w-5 border-2 border-white border-t-transparent" /> Getting location...</span>
              ) : (
                <>
                  <LogIn className="h-6 w-6 mr-2" />
                  Punch In
                </>
              )}
            </Button>
            <Button
              size="lg"
              variant="outline"
              className="h-14 sm:h-20 text-base sm:text-lg font-semibold min-h-[48px]"
              onClick={() => handlePunch('punch_out')}
              disabled={canSelectPunchEmployee ? (!todayAttendance || todayAttendance.is_active_session !== 1 || punchLoading) : (!isPunchedIn || punchLoading)}
              data-testid="punch-out-button"
            >
              {punchLoading ? (
                <span className="flex items-center gap-2"><span className="animate-spin rounded-full h-5 w-5 border-2 border-gray-600 border-t-transparent" /> Getting location...</span>
              ) : (
                <>
                  <LogOut className="h-6 w-6 mr-2" />
                  Punch Out
                </>
              )}
            </Button>
          </div>

          {todayAttendance && (
            <div className="mt-6 space-y-4">
              {/* Summary Cards */}
              <div className="p-4 bg-muted/50 rounded-xl border border-border grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
                <div>
                  <p className="text-muted-foreground text-xs uppercase font-semibold tracking-[0.06em]">First Punch In</p>
                  <p className="font-mono font-semibold text-foreground text-lg">{formatPunchTime(todayAttendance.punch_in)}</p>
                </div>
                <div>
                  <p className="text-muted-foreground text-xs uppercase font-semibold tracking-[0.06em]">Last Punch Out</p>
                  <p className="font-mono font-semibold text-foreground text-lg">{formatPunchTime(todayAttendance.punch_out)}</p>
                </div>
                <div>
                  <p className="text-muted-foreground text-xs uppercase font-semibold tracking-[0.06em]">Total Work Hours</p>
                  <p className="font-mono font-semibold text-foreground text-lg">{totalWorkHours?.toFixed(2) ?? 0} hrs</p>
                </div>
                <div>
                  <p className="text-muted-foreground text-xs uppercase font-semibold tracking-[0.06em]">Status</p>
                  <div className="flex items-center gap-2 flex-wrap">
                    <span
                      className={`inline-block px-2 py-1 rounded text-xs font-medium ${
                        todayAttendance.status === 'Present' ? 'bg-green-100 text-green-700' :
                        todayAttendance.status === 'Late' ? 'bg-amber-100 text-amber-700' :
                        'bg-gray-200 text-foreground'
                      }`}
                    >
                      {todayAttendance.status}
                    </span>
                    {isPunchedIn && <span className="inline-flex items-center gap-1 px-2 py-1 rounded text-xs font-medium bg-green-100 text-green-700"><span className="h-2 w-2 bg-green-600 rounded-full animate-pulse"></span>Active</span>}
                  </div>
                </div>
              </div>
              {isPunchedIn && !canSelectPunchEmployee && (
                <p className="mt-3 text-xs text-accent-foreground bg-accent border border-primary/20 rounded-lg px-3 py-2">
                  GPS tracking is on while you are punched in. Keep this browser tab open (or install the app on your
                  phone) so your route appears on the admin Location Tracker map.
                </p>
              )}

              {/* Sessions History */}
              {todaySessions.length > 0 && (
                <div className="p-4 bg-white rounded-lg border border-border">
                  <h4 className="text-sm font-semibold text-foreground mb-3">Work Sessions ({todaySessions.length})</h4>
                  <div className="space-y-2">
                    {todaySessions.map((session, idx) => (
                      <div key={session.id} className="flex items-start justify-between p-3 bg-muted rounded border border-border text-sm">
                        <div className="flex-1">
                          <p className="font-medium text-foreground">Session {session.session_number}</p>
                          <p className="text-muted-foreground text-xs">
                            <span className="font-mono">{formatPunchTime(session.punch_in)}</span>
                            {session.punch_out && <> → <span className="font-mono">{formatPunchTime(session.punch_out)}</span></>}
                          </p>
                        </div>
                        <div className="text-right">
                          <p className="font-medium text-foreground">{session.work_hours.toFixed(2)} hrs</p>
                          {session.is_tour === 1 && <p className="text-xs text-amber-600">Tour</p>}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {todayAttendance.is_tour === 1 && (
                <div className="p-3 bg-amber-50 border border-amber-200 rounded-lg flex items-start gap-2">
                  <AlertCircle className="h-5 w-5 text-amber-600 flex-shrink-0 mt-0.5" />
                  <div>
                    <p className="text-sm font-medium text-amber-900">Tour (Official Travel)</p>
                    <p className="text-xs text-amber-700">Status: <span className="font-semibold capitalize">{todayAttendance.tour_approval_status || 'Pending'}</span></p>
                  </div>
                </div>
              )}
            </div>
          )}
        </Card>
      )}

      {/* Tour Requests - Admin/Manager */}
      {canApproveTour && activeTab === 'tour' && (
        <Card className="p-4 sm:p-6 overflow-hidden">
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between [&>button]:h-10 [&>button]:self-start sm:[&>button]:h-9 sm:[&>button]:self-auto">
            <div>
              <h3 className="text-lg font-semibold text-foreground flex items-center gap-2">
                <Briefcase className="h-5 w-5 text-amber-600" />
                Tour Requests (Punch outside office)
              </h3>
              <p className="text-sm text-muted-foreground mt-1">
                Employees who punched in/out outside 50 m of office. View pending/approved/rejected history.
              </p>
            </div>
            <Button
              size="sm"
              className="bg-primary text-primary-foreground hover:bg-primary/90"
              onClick={() => fetchTourPending(tourStatusFilter)}
              disabled={tourLoading}
            >
              {tourLoading ? 'Refreshing...' : 'Refresh'}
            </Button>
          </div>

          <div className="mb-4 flex flex-col sm:flex-row sm:items-center gap-3">
            <div className="grid grid-cols-3 gap-2 sm:flex [&_button]:h-11 sm:[&_button]:h-9">
              {['Pending', 'Approved', 'Rejected'].map((status) => (
                <Button
                  key={status}
                  size="sm"
                  variant={tourStatusFilter === status ? 'default' : 'outline'}
                  className={tourStatusFilter === status ? '' : 'border-border'}
                  onClick={() => setTourStatusFilter(status)}
                >
                  {status}
                </Button>
              ))}
            </div>
            <div className="flex flex-col gap-2 sm:ml-auto sm:flex-row sm:items-center">
              <SearchSelect
                value={tourEmployeeFilter}
                onChange={(e) => setTourEmployeeFilter(e.target.value)}
                className="h-11 w-full rounded-lg border border-input bg-white px-3 text-sm text-foreground sm:h-9 sm:w-auto sm:min-w-[220px]"
              >
                <option value="">All employees</option>
                {Array.from(new Set((tourPending || []).map((r) => r.employee_name).filter(Boolean))).sort().map((name) => (
                  <option key={name} value={name}>{name}</option>
                ))}
              </SearchSelect>
              {tourStatusFilter === 'Pending' && (
                <Button
                  size="sm"
                  className="h-11 w-full bg-green-600 text-white hover:bg-green-700 sm:h-9 sm:w-auto"
                  onClick={handleApproveAllTours}
                  disabled={tourLoading}
                >
                  Approve All Pending
                </Button>
              )}
            </div>
          </div>

          {tourLoading ? (
            <div className="flex justify-center py-8">
              <div role="status" aria-label="Loading" className="h-8 w-8 animate-spin rounded-full border-2 border-muted border-t-primary" />
            </div>
          ) : tourPending.filter((row) => !tourEmployeeFilter || row.employee_name === tourEmployeeFilter).length === 0 ? (
            <p className="text-center py-8 text-muted-foreground">No {tourStatusFilter.toLowerCase()} tour requests.</p>
          ) : (
            <ResponsiveTable>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border bg-muted">
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Date</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Employee</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Punch In (IST)</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Punch Out (IST)</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Hours</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Tour Place</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Tour Reason</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Approval Status</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {tourPending
                    .filter((row) => !tourEmployeeFilter || row.employee_name === tourEmployeeFilter)
                    .map((row) => (
                    (() => {
                      const effectiveTourStatus = (row.tour_approval_status || tourStatusFilter || 'Pending').toLowerCase();
                      return (
                    <tr key={row.id} className="border-b border-border hover:bg-muted/50">
                      <td className="py-3 px-4 font-medium text-foreground">{row.date}</td>
                      <td className="py-3 px-4">
                        <span className="font-medium text-foreground">{row.employee_name}</span>
                        <span className="text-xs text-muted-foreground block">{row.employee_id}</span>
                      </td>
                      <td className="py-3 px-4 font-mono text-foreground">{formatPunchTime(row.punch_in)}</td>
                      <td className="py-3 px-4 font-mono text-foreground">{formatPunchTime(row.punch_out)}</td>
                      <td className="py-3 px-4 font-mono text-foreground">{row.work_hours?.toFixed(2) ?? '–'} hrs</td>
                      <td className="py-3 px-4 text-foreground">{row.tour_place || '—'}</td>
                      <td className="py-3 px-4 text-foreground max-w-[320px]">{row.tour_reason || '—'}</td>
                      <td className="py-3 px-4">
                        <span
                          className={`inline-block px-2 py-1 rounded text-xs font-medium ${
                            effectiveTourStatus === 'approved'
                              ? 'bg-green-100 text-green-700'
                              : effectiveTourStatus === 'rejected'
                                ? 'bg-red-100 text-red-700'
                                : 'bg-yellow-100 text-yellow-700'
                          }`}
                        >
                          {effectiveTourStatus.charAt(0).toUpperCase() + effectiveTourStatus.slice(1)}
                        </span>
                      </td>
                      <td className="py-3 px-4">
                        {effectiveTourStatus === 'pending' ? (
                          <div className="flex gap-2">
                            <Button
                              size="sm"
                              className="bg-green-600 hover:bg-green-700 text-white h-8"
                              onClick={() => handleTourApprove(row.id, 'approved')}
                            >
                              <Check className="h-4 w-4 mr-1" />
                              Approve
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              className="border-red-300 text-red-700 hover:bg-red-50 h-8"
                              onClick={() => handleTourApprove(row.id, 'rejected')}
                            >
                              <X className="h-4 w-4 mr-1" />
                              Reject
                            </Button>
                          </div>
                        ) : (
                          <span className="text-xs text-muted-foreground">Already processed</span>
                        )}
                      </td>
                    </tr>
                      );
                    })()
                  ))}
                </tbody>
              </table>
            </ResponsiveTable>
          )}
        </Card>
      )}

      {/* Late Punch-In Requests - Admin / HR */}
      {canManageAttendanceFull && activeTab === 'latepunchin' && (
        <Card className="p-4 sm:p-6 overflow-hidden">
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between [&>button]:h-10 [&>button]:self-start sm:[&>button]:h-9 sm:[&>button]:self-auto">
            <div>
              <h3 className="text-lg font-semibold text-foreground">Late Punch-In Approval Requests</h3>
              <p className="text-sm text-muted-foreground">
                Employees who punched in after 9:15 AM (before 10:00 AM). Each request includes the <strong>reason</strong> they entered before punching.
              </p>
            </div>
            <Button 
              size="sm" 
              className="bg-primary text-primary-foreground hover:bg-primary/90"
              onClick={() => fetchLatePunchInRequests(latePunchInStatusFilter)}
              disabled={latePunchInLoading}
            >
              {latePunchInLoading ? 'Refreshing...' : 'Refresh'}
            </Button>
          </div>

          <div className="mb-4 flex flex-col sm:flex-row sm:items-center gap-3">
            <div className="grid grid-cols-3 gap-2 sm:flex [&_button]:h-11 sm:[&_button]:h-9">
              {['Pending', 'Approved', 'Rejected'].map((status) => (
                <Button
                  key={status}
                  size="sm"
                  variant={latePunchInStatusFilter === status ? 'default' : 'outline'}
                  className={latePunchInStatusFilter === status ? '' : 'border-border'}
                  onClick={() => setLatePunchInStatusFilter(status)}
                >
                  {status}
                </Button>
              ))}
            </div>
            <div className="sm:ml-auto">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <SearchSelect
                  value={latePunchInEmployeeFilter}
                  onChange={(e) => setLatePunchInEmployeeFilter(e.target.value)}
                  className="h-11 w-full rounded-lg border border-input bg-white px-3 text-sm text-foreground sm:h-9 sm:w-auto sm:min-w-[220px]"
                >
                  <option value="">All employees</option>
                  {Array.from(new Set((latePunchInRequests || []).map((r) => r.employee_name).filter(Boolean))).sort().map((name) => (
                    <option key={name} value={name}>{name}</option>
                  ))}
                </SearchSelect>
                {latePunchInStatusFilter === 'Pending' && (
                  <Button
                    size="sm"
                    className="h-11 w-full bg-green-600 text-white hover:bg-green-700 sm:h-9 sm:w-auto"
                    onClick={handleApproveAllLatePunchIn}
                    disabled={latePunchInLoading}
                  >
                    Approve All Pending
                  </Button>
                )}
              </div>
            </div>
          </div>

          {latePunchInLoading ? (
            <div className="flex items-center justify-center py-8">
              <div role="status" aria-label="Loading" className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary/60" />
            </div>
          ) : latePunchInRequests.filter((req) => !latePunchInEmployeeFilter || req.employee_name === latePunchInEmployeeFilter).length === 0 ? (
            <p className="text-center py-8 text-muted-foreground">No {latePunchInStatusFilter.toLowerCase()} late punch-in requests.</p>
          ) : (
            <ResponsiveTable>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border bg-muted">
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Date</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Employee</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground min-w-[220px]">Employee reason</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Punch In Time</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Minutes Late</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Status</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Requested</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {latePunchInRequests
                    .filter((req) => !latePunchInEmployeeFilter || req.employee_name === latePunchInEmployeeFilter)
                    .map((req) => {
                    const employeeReason = (req.employee_reason || req.employeeReason || '').trim();
                    const status = req.status || req.request_status || latePunchInStatusFilter;
                    return (
                    <tr key={req.id} className="border-b border-border hover:bg-muted/50">
                      <td className="py-3 px-4 font-mono text-foreground">{req.punch_in_date}</td>
                      <td className="py-3 px-4">
                        <span className="font-medium text-foreground">{req.employee_name}</span>
                        <span className="text-xs text-muted-foreground block">{req.employee_id}</span>
                      </td>
                      <td className="py-3 px-4 align-top max-w-[360px]">
                        <div className="rounded-lg border border-border bg-muted px-3 py-2 text-sm text-foreground whitespace-pre-wrap break-words">
                          {employeeReason || <span className="text-amber-700 font-medium">No reason on file — contact employee or check app version.</span>}
                        </div>
                      </td>
                      <td className="py-3 px-4 font-mono font-semibold text-foreground">{formatPunchTime(req.punch_in_time)}</td>
                      <td className="py-3 px-4">
                        <span className="inline-block px-2 py-1 rounded text-xs font-medium bg-red-100 text-red-700">
                          {req.minutes_late !== null && req.minutes_late !== undefined ? req.minutes_late : '0'} min
                        </span>
                      </td>
                      <td className="py-3 px-4">
                        <span className={`inline-block px-2 py-1 rounded text-xs font-medium ${
                          status === 'Approved'
                            ? 'bg-green-100 text-green-700'
                            : status === 'Rejected'
                              ? 'bg-red-100 text-red-700'
                              : 'bg-yellow-100 text-yellow-700'
                        }`}>
                          {status}
                        </span>
                      </td>
                      <td className="py-3 px-4 text-xs text-muted-foreground">
                        {new Date(req.requested_at).toLocaleString()}
                      </td>
                      <td className="py-3 px-4">
                        {status === 'Pending' ? (
                          <div className="flex gap-2">
                            <Button
                              size="sm"
                              className="bg-green-600 hover:bg-green-700 text-white h-8"
                              onClick={() => handleApproveLatePunchIn(req.id, 'Approved')}
                            >
                              <Check className="h-4 w-4 mr-1" />
                              Approve
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              className="border-red-300 text-red-700 hover:bg-red-50 h-8"
                              onClick={() => handleApproveLatePunchIn(req.id, 'Rejected')}
                            >
                              <X className="h-4 w-4 mr-1" />
                              Reject
                            </Button>
                          </div>
                        ) : (
                          <span className="text-xs text-muted-foreground">Already processed</span>
                        )}
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </ResponsiveTable>
          )}
        </Card>
      )}

      {/* Late Punch-Out Requests - Admin / HR */}
      {canManageAttendanceFull && activeTab === 'latepunchout' && (
        <Card className="p-4 sm:p-6 overflow-hidden">
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between [&>button]:h-10 [&>button]:self-start sm:[&>button]:h-9 sm:[&>button]:self-auto">
            <div>
              <h3 className="text-lg font-semibold text-foreground">Late Punch-Out Approval Requests</h3>
              <p className="text-sm text-muted-foreground">
                Employees who punched out after 7:30 PM. Each request includes the <strong>reason</strong> they entered before punching out.
              </p>
            </div>
            <Button 
              size="sm" 
              className="bg-primary text-primary-foreground hover:bg-primary/90"
              onClick={() => fetchLatePunchOutRequests(latePunchOutStatusFilter)}
              disabled={latePunchOutLoading}
            >
              {latePunchOutLoading ? 'Refreshing...' : 'Refresh'}
            </Button>
          </div>

          <div className="mb-4 flex flex-col sm:flex-row sm:items-center gap-3">
            <div className="grid grid-cols-3 gap-2 sm:flex [&_button]:h-11 sm:[&_button]:h-9">
              {['Pending', 'Approved', 'Rejected'].map((status) => (
                <Button
                  key={status}
                  size="sm"
                  variant={latePunchOutStatusFilter === status ? 'default' : 'outline'}
                  className={latePunchOutStatusFilter === status ? '' : 'border-border'}
                  onClick={() => setLatePunchOutStatusFilter(status)}
                >
                  {status}
                </Button>
              ))}
            </div>
            <div className="sm:ml-auto">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <SearchSelect
                  value={latePunchOutEmployeeFilter}
                  onChange={(e) => setLatePunchOutEmployeeFilter(e.target.value)}
                  className="h-11 w-full rounded-lg border border-input bg-white px-3 text-sm text-foreground sm:h-9 sm:w-auto sm:min-w-[220px]"
                >
                  <option value="">All employees</option>
                  {Array.from(new Set((latePunchOutRequests || []).map((r) => r.employee_name).filter(Boolean))).sort().map((name) => (
                    <option key={name} value={name}>{name}</option>
                  ))}
                </SearchSelect>
                {latePunchOutStatusFilter === 'Pending' && (
                  <Button
                    size="sm"
                    className="h-11 w-full bg-green-600 text-white hover:bg-green-700 sm:h-9 sm:w-auto"
                    onClick={handleApproveAllLatePunchOut}
                    disabled={latePunchOutLoading}
                  >
                    Approve All Pending
                  </Button>
                )}
              </div>
            </div>
          </div>

          {latePunchOutLoading ? (
            <div className="flex items-center justify-center py-8">
              <div role="status" aria-label="Loading" className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary/60" />
            </div>
          ) : latePunchOutRequests.filter((req) => !latePunchOutEmployeeFilter || req.employee_name === latePunchOutEmployeeFilter).length === 0 ? (
            <p className="text-center py-8 text-muted-foreground">No {latePunchOutStatusFilter.toLowerCase()} late punch-out requests.</p>
          ) : (
            <ResponsiveTable>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border bg-muted">
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Date</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Employee</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground min-w-[220px]">Employee reason</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Punch Out Time</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Minutes Late</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Status</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Requested</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {latePunchOutRequests
                    .filter((req) => !latePunchOutEmployeeFilter || req.employee_name === latePunchOutEmployeeFilter)
                    .map((req) => {
                    const employeeReason = (req.employee_reason || req.employeeReason || '').trim();
                    const status = req.status || req.request_status || latePunchOutStatusFilter;
                    return (
                    <tr key={req.id} className="border-b border-border hover:bg-muted/50">
                      <td className="py-3 px-4 font-mono text-foreground">{req.punch_out_date}</td>
                      <td className="py-3 px-4">
                        <span className="font-medium text-foreground">{req.employee_name}</span>
                        <span className="text-xs text-muted-foreground block">{req.employee_id}</span>
                      </td>
                      <td className="py-3 px-4 align-top max-w-[360px]">
                        <div className="rounded-lg border border-border bg-muted px-3 py-2 text-sm text-foreground whitespace-pre-wrap break-words">
                          {employeeReason || <span className="text-amber-700 font-medium">No reason on file — contact employee or check app version.</span>}
                        </div>
                      </td>
                      <td className="py-3 px-4 font-mono text-foreground">{req.punch_out_time}</td>
                      <td className="py-3 px-4">
                        <span className="inline-block px-2 py-1 rounded text-xs font-medium bg-orange-100 text-orange-700">
                          {req.minutes_late} min
                        </span>
                      </td>
                      <td className="py-3 px-4">
                        <span className={`inline-block px-2 py-1 rounded text-xs font-medium ${
                          status === 'Approved'
                            ? 'bg-green-100 text-green-700'
                            : status === 'Rejected'
                              ? 'bg-red-100 text-red-700'
                              : 'bg-yellow-100 text-yellow-700'
                        }`}>
                          {status}
                        </span>
                      </td>
                      <td className="py-3 px-4 text-xs text-muted-foreground">
                        {new Date(req.requested_at).toLocaleString()}
                      </td>
                      <td className="py-3 px-4">
                        {status === 'Pending' ? (
                          <div className="flex gap-2">
                            <Button
                              size="sm"
                              className="bg-green-600 hover:bg-green-700 text-white h-8"
                              onClick={() => handleApproveLatePunchOut(req.id, 'Approved')}
                            >
                              <Check className="h-4 w-4 mr-1" />
                              Approve
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              className="border-red-300 text-red-700 hover:bg-red-50 h-8"
                              onClick={() => handleApproveLatePunchOut(req.id, 'Rejected')}
                            >
                              <X className="h-4 w-4 mr-1" />
                              Reject
                            </Button>
                          </div>
                        ) : (
                          <span className="text-xs text-muted-foreground">Already processed</span>
                        )}
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </ResponsiveTable>
          )}
        </Card>
      )}

      {/* Half Day Punch-In Requests - Admin / HR */}
      {canManageAttendanceFull && activeTab === 'halfdaypunchin' && (
        <Card className="p-4 sm:p-6 overflow-hidden">
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between [&>button]:h-10 [&>button]:self-start sm:[&>button]:h-9 sm:[&>button]:self-auto">
            <div>
              <h3 className="text-lg font-semibold text-foreground">Half Day Punch-In Approval Requests</h3>
              <p className="text-sm text-muted-foreground">
                Employees who punched in after 10:00 AM. Each request includes the <strong>reason</strong> they entered before punching.
              </p>
            </div>
            <Button size="sm" onClick={() => fetchHalfDayPunchInRequests(halfDayPunchInStatusFilter)} disabled={halfDayPunchInLoading}>
              {halfDayPunchInLoading ? 'Refreshing...' : 'Refresh'}
            </Button>
          </div>
          <div className="mb-4 grid grid-cols-3 gap-2 sm:flex [&_button]:h-11 sm:[&_button]:h-9">
            {['Pending', 'Approved', 'Rejected'].map((status) => (
              <Button key={status} size="sm" variant={halfDayPunchInStatusFilter === status ? 'default' : 'outline'} className={halfDayPunchInStatusFilter === status ? '' : 'border-border'} onClick={() => setHalfDayPunchInStatusFilter(status)}>
                {status}
              </Button>
            ))}
          </div>
          {halfDayPunchInLoading ? (
            <div className="flex items-center justify-center py-8"><div role="status" aria-label="Loading" className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary/60" /></div>
          ) : halfDayPunchInRequests.length === 0 ? (
            <p className="text-center py-8 text-muted-foreground">No {halfDayPunchInStatusFilter.toLowerCase()} half-day punch-in requests.</p>
          ) : (
            <ResponsiveTable>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border bg-muted">
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Date</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Employee</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground min-w-[220px]">Reason</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Punch In</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Min after 10 AM</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Status</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {halfDayPunchInRequests.map((req) => {
                    const status = req.status || halfDayPunchInStatusFilter;
                    const employeeReason = (req.employee_reason || '').trim();
                    return (
                      <tr key={req.id} className="border-b border-border hover:bg-muted/50">
                        <td className="py-3 px-4 font-mono">{req.punch_in_date}</td>
                        <td className="py-3 px-4"><span className="font-medium">{req.employee_name}</span><span className="text-xs text-muted-foreground block">{req.employee_id}</span></td>
                        <td className="py-3 px-4 max-w-[360px]"><div className="rounded-lg border border-border bg-muted px-3 py-2 text-sm whitespace-pre-wrap">{employeeReason || '—'}</div></td>
                        <td className="py-3 px-4 font-mono">{formatPunchTime(req.punch_in_time)}</td>
                        <td className="py-3 px-4">{req.minutes_after_threshold ?? 0} min</td>
                        <td className="py-3 px-4"><span className="inline-block px-2 py-1 rounded text-xs font-medium bg-yellow-100 text-yellow-700">{status}</span></td>
                        <td className="py-3 px-4">
                          {status === 'Pending' ? (
                            <div className="flex gap-2">
                              <Button size="sm" className="bg-green-600 hover:bg-green-700 text-white h-8" onClick={() => handleApproveHalfDayPunchIn(req.id, 'Approved')}><Check className="h-4 w-4 mr-1" />Approve</Button>
                              <Button size="sm" variant="outline" className="border-red-300 text-red-700 h-8" onClick={() => handleApproveHalfDayPunchIn(req.id, 'Rejected')}><X className="h-4 w-4 mr-1" />Reject</Button>
                            </div>
                          ) : <span className="text-xs text-muted-foreground">Already processed</span>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </ResponsiveTable>
          )}
        </Card>
      )}

      {/* Early Punch-Out Requests - Admin / HR */}
      {canManageAttendanceFull && activeTab === 'earlypunchout' && (
        <Card className="p-4 sm:p-6 overflow-hidden">
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between [&>button]:h-10 [&>button]:self-start sm:[&>button]:h-9 sm:[&>button]:self-auto">
            <div>
              <h3 className="text-lg font-semibold text-foreground">Early Punch-Out Approval Requests</h3>
              <p className="text-sm text-muted-foreground">
                Employees who punched out before 6:15 PM. Each request includes the <strong>reason</strong> they entered before punching out.
              </p>
            </div>
            <Button size="sm" onClick={() => fetchEarlyPunchOutRequests(earlyPunchOutStatusFilter)} disabled={earlyPunchOutLoading}>
              {earlyPunchOutLoading ? 'Refreshing...' : 'Refresh'}
            </Button>
          </div>
          <div className="mb-4 grid grid-cols-3 gap-2 sm:flex [&_button]:h-11 sm:[&_button]:h-9">
            {['Pending', 'Approved', 'Rejected'].map((status) => (
              <Button key={status} size="sm" variant={earlyPunchOutStatusFilter === status ? 'default' : 'outline'} className={earlyPunchOutStatusFilter === status ? '' : 'border-border'} onClick={() => setEarlyPunchOutStatusFilter(status)}>
                {status}
              </Button>
            ))}
          </div>
          {earlyPunchOutLoading ? (
            <div className="flex items-center justify-center py-8"><div role="status" aria-label="Loading" className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary/60" /></div>
          ) : earlyPunchOutRequests.length === 0 ? (
            <p className="text-center py-8 text-muted-foreground">No {earlyPunchOutStatusFilter.toLowerCase()} early punch-out requests.</p>
          ) : (
            <ResponsiveTable>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border bg-muted">
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Date</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Employee</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground min-w-[220px]">Reason</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Punch Out</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Min early</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Status</th>
                    <th className="text-left py-3 px-4 font-semibold text-foreground">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {earlyPunchOutRequests.map((req) => {
                    const status = req.status || earlyPunchOutStatusFilter;
                    const employeeReason = (req.employee_reason || '').trim();
                    return (
                      <tr key={req.id} className="border-b border-border hover:bg-muted/50">
                        <td className="py-3 px-4 font-mono">{req.punch_out_date}</td>
                        <td className="py-3 px-4"><span className="font-medium">{req.employee_name}</span><span className="text-xs text-muted-foreground block">{req.employee_id}</span></td>
                        <td className="py-3 px-4 max-w-[360px]"><div className="rounded-lg border border-border bg-muted px-3 py-2 text-sm whitespace-pre-wrap">{employeeReason || '—'}</div></td>
                        <td className="py-3 px-4 font-mono">{formatPunchTime(req.punch_out_time)}</td>
                        <td className="py-3 px-4">{req.minutes_early ?? 0} min</td>
                        <td className="py-3 px-4"><span className="inline-block px-2 py-1 rounded text-xs font-medium bg-yellow-100 text-yellow-700">{status}</span></td>
                        <td className="py-3 px-4">
                          {status === 'Pending' ? (
                            <div className="flex gap-2">
                              <Button size="sm" className="bg-green-600 hover:bg-green-700 text-white h-8" onClick={() => handleApproveEarlyPunchOut(req.id, 'Approved')}><Check className="h-4 w-4 mr-1" />Approve</Button>
                              <Button size="sm" variant="outline" className="border-red-300 text-red-700 h-8" onClick={() => handleApproveEarlyPunchOut(req.id, 'Rejected')}><X className="h-4 w-4 mr-1" />Reject</Button>
                            </div>
                          ) : <span className="text-xs text-muted-foreground">Already processed</span>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </ResponsiveTable>
          )}
        </Card>
      )}

      {/* Report by date range - Admin/HR */}
      {canManageAttendanceFull && activeTab === 'report' && (
        <Card className="p-4 sm:p-6 overflow-hidden">
          <h3 className="text-lg font-semibold text-foreground mb-4">Attendance Report (Date Range)</h3>
          <div className="mb-4 grid grid-cols-1 gap-3 sm:flex sm:flex-wrap">
            <div>
              <label htmlFor="attendance-field-5" className="block text-xs text-muted-foreground mb-1">Start</label>
              <input id="attendance-field-5"
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="h-11 w-full rounded-lg border border-input px-3 text-sm text-foreground sm:h-10 sm:w-auto"
              />
            </div>
            <div>
              <label htmlFor="attendance-field-6" className="block text-xs text-muted-foreground mb-1">End</label>
              <input id="attendance-field-6"
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
                className="h-11 w-full rounded-lg border border-input px-3 text-sm text-foreground sm:h-10 sm:w-auto"
              />
            </div>
            <div>
              <label htmlFor="attendance-field-7" className="block text-xs text-muted-foreground mb-1">Employee</label>
              <SearchSelect id="attendance-field-7"
                value={selectedEmployee}
                onChange={(e) => setSelectedEmployee(e.target.value)}
                className="h-11 w-full rounded-lg border border-input bg-white px-3 text-sm text-foreground sm:h-10 sm:w-auto sm:min-w-[180px]"
              >
                <option value="">All employees</option>
                {employees.map((emp) => (
                  <option key={emp.employee_id} value={emp.employee_id}>{emp.name} ({emp.employee_id})</option>
                ))}
              </SearchSelect>
            </div>
            <div className="flex items-end sm:items-end">
              <Button className="h-11 w-full sm:h-10 sm:w-auto" onClick={fetchReport} disabled={reportLoading}>
                {reportLoading ? 'Loading…' : 'Load Report'}
              </Button>
            </div>
          </div>
          <ResponsiveTable className="border border-border rounded-lg">
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-muted border-b border-border">
                  <th className="text-left p-3 font-medium text-foreground">Date</th>
                  <th className="text-left p-3 font-medium text-foreground">Employee</th>
                  <th className="text-left p-3 font-medium text-foreground">Punch In (IST)</th>
                  <th className="text-left p-3 font-medium text-foreground">Punch Out (IST)</th>
                  <th className="text-left p-3 font-medium text-foreground">Hours</th>
                  <th className="text-left p-3 font-medium text-foreground">Status</th>
                </tr>
              </thead>
              <tbody>
                {report.map((row, idx) => (
                  <tr key={`${row.date}-${row.employee_id}-${idx}`} className="border-b border-border hover:bg-muted">
                    <td className="p-3 font-mono text-foreground">{row.date}</td>
                    <td className="p-3 text-foreground">{row.employee_name}</td>
                    <td className="p-3 font-mono text-foreground">{formatPunchTime(row.punch_in)}</td>
                    <td className="p-3 font-mono text-foreground">{formatPunchTime(row.punch_out)}</td>
                    <td className="p-3 font-mono text-foreground">{row.work_hours?.toFixed(2) ?? '0'}</td>
                    <td className="p-3">
                      <span
                        className={`px-2 py-0.5 rounded text-xs font-medium ${
                          row.status === 'Present' ? 'bg-green-50 text-green-700' :
                          row.status === 'Late' ? 'bg-amber-50 text-amber-700' :
                          row.status === 'Absent' ? 'bg-red-50 text-red-700' :
                          row.status === 'Holiday' ? 'bg-muted text-foreground' :
                          'bg-muted text-foreground'
                        }`}
                      >
                        {row.status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ResponsiveTable>
          {report.length === 0 && !reportLoading && (
            <p className="text-center py-8 text-muted-foreground">Select date range and click Load Report.</p>
          )}
        </Card>
      )}

      {/* Monthly summary - summary tab when tabs shown; always for employees without tab bar */}
      {(activeTab === 'summary' || (!showAttendanceTabs && !canManageAttendance)) && (
        <Card className="p-4 sm:p-6 overflow-hidden">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-4">
            <div>
              <h3 className="text-lg font-semibold text-foreground">Monthly Overview</h3>
              <p className="text-sm text-muted-foreground">
                {canManageAttendance ? 'Present, late, absent summary per employee' : 'Your attendance summary'}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2 [&_input]:h-11 sm:[&_input]:h-10 [&_button]:h-11 sm:[&_button]:h-10">
              <label htmlFor="attendance-field-8" className="text-sm font-medium text-foreground">Month</label>
              <input id="attendance-field-8"
                type="month"
                value={summaryMonth}
                onChange={(e) => setSummaryMonth(e.target.value)}
                className="h-11 w-full rounded-lg border border-input px-3 text-sm text-foreground sm:h-10 sm:w-auto"
              />
              <Button
                type="button"
                variant="outline"
                className="h-10 border-input"
                onClick={downloadMonthlyOverview}
                disabled={attendanceSummary.length === 0}
              >
                <Download className="h-4 w-4 mr-2" />
                Download
              </Button>
            </div>
          </div>
          <ResponsiveTable className="border border-border rounded-lg">
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-muted border-b border-border">
                  <th className="text-left p-3 font-medium text-foreground">{canManageAttendance ? 'Employee' : 'Summary'}</th>
                  <th className="text-left p-3 font-medium text-foreground">Present</th>
                  <th className="text-left p-3 font-medium text-foreground">Late</th>
                  <th className="text-left p-3 font-medium text-foreground">Half Day</th>
                  <th className="text-left p-3 font-medium text-foreground">Absent</th>
                  <th className="text-left p-3 font-medium text-foreground">Total Days</th>
                </tr>
              </thead>
              <tbody>
                {attendanceSummary.map((row) => (
                  <tr key={row.employee_id} className="border-b border-border hover:bg-muted">
                    <td className="p-3">
                      <div className="font-medium text-foreground">{canManageAttendance ? row.employee_name : 'My Attendance'}</div>
                      {canManageAttendance && <div className="text-xs text-muted-foreground">{row.employee_id}</div>}
                    </td>
                    <td className="p-3 text-green-700 font-medium">{formatDayCount(row.present_days)}</td>
                    <td className="p-3 text-amber-700 font-medium">{row.late_days}</td>
                    <td className="p-3 text-accent-foreground font-medium">{row.half_day_days}</td>
                    <td className="p-3 text-red-700 font-medium">{formatDayCount(row.absent_days)}</td>
                    <td className="p-3 text-foreground font-medium">{row.total_days}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ResponsiveTable>
          {attendanceSummary.length === 0 && (
            <p className="text-center py-8 text-muted-foreground">No summary for this month.</p>
          )}
        </Card>
      )}

      {/* Recent attendance history - employees: only on punch tab when tab bar exists */}
      {!canManageAttendance && (!showAttendanceTabs || activeTab === 'punch') && (
        <Card className="p-4 sm:p-6 overflow-hidden">
          <h3 className="text-lg font-semibold text-foreground mb-4">Recent History</h3>
          <ResponsiveTable>
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border">
                  <th className="text-left p-3 text-muted-foreground font-medium">Date</th>
                  <th className="text-left p-3 text-muted-foreground font-medium">Punch In (IST)</th>
                  <th className="text-left p-3 text-muted-foreground font-medium">Punch Out (IST)</th>
                  <th className="text-left p-3 text-muted-foreground font-medium">Hours</th>
                  <th className="text-left p-3 text-muted-foreground font-medium">Status</th>
                </tr>
              </thead>
              <tbody>
                {attendance
                  .filter((r) => r.employee_id === user?.employee_id)
                  .slice(0, 15)
                  .map((record) => (
                    <tr key={record.id} className="border-b border-border hover:bg-muted">
                      <td className="p-3 font-mono text-foreground">{record.date}</td>
                      <td className="p-3 font-mono text-foreground">{formatPunchTime(record.punch_in)}</td>
                      <td className="p-3 font-mono text-foreground">{formatPunchTime(record.punch_out)}</td>
                      <td className="p-3 font-mono text-foreground">{record.work_hours?.toFixed(2) ?? 0}</td>
                      <td className="p-3">
                        <span
                          className={`px-2 py-0.5 rounded text-xs font-medium ${
                            record.status === 'Present' ? 'bg-green-50 text-green-700' :
                            record.status === 'Late' ? 'bg-amber-50 text-amber-700' :
                            record.status === 'Absent' ? 'bg-red-50 text-red-700' :
                            record.status === 'Holiday' ? 'bg-muted text-foreground' :
                            'bg-muted text-foreground'
                          }`}
                        >
                          {record.status}
                        </span>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </ResponsiveTable>
          {attendance.filter((r) => r.employee_id === user?.employee_id).length === 0 && (
            <p className="text-center py-8 text-muted-foreground">No attendance records yet.</p>
          )}
        </Card>
      )}

      {/* Punch Out Work Log Dialog - MANDATORY */}
      {/* Late punch-in / punch-out reason — required before admin approval request */}
      <Dialog open={showLateReasonDialog} onOpenChange={(open) => { if (!open) handleCancelLateReasonDialog(); }}>
        <DialogContent className="sm:max-w-md p-0 pointer-events-auto">
          <div className="border-b border-border px-5 py-5">
            <DialogHeader>
              <DialogTitle className="text-lg font-semibold text-foreground flex items-center gap-2">
                <AlertCircle className="h-5 w-5 text-primary" />
                {pendingLatePunch?.punchType ? punchReasonDialogTitle(pendingLatePunch.punchType) : (pendingLatePunch?.action === 'punch_out' ? 'Late punch-out' : 'Late punch-in')}
              </DialogTitle>
              <DialogDescription className="text-muted-foreground text-sm mt-1">
                {pendingLatePunch?.punchType
                  ? punchReasonDialogDescription(pendingLatePunch.punchType)
                  : 'Enter a reason below. Your request is sent to admin only after you submit this form.'}
              </DialogDescription>
            </DialogHeader>
          </div>
          <div className="space-y-3 p-5">
            <Label htmlFor="late-reason-text" className="text-sm font-semibold text-foreground">
              Reason (required) *
            </Label>
            <textarea
              id="late-reason-text"
              value={lateReasonText}
              onChange={(e) => setLateReasonText(e.target.value)}
              rows={4}
              placeholder="e.g. Client meeting ran over, production issue, traffic, approved overtime…"
              className="w-full border border-input rounded-lg px-3 py-2 text-sm text-foreground placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-ring focus:border-transparent"
            />
          </div>
          <div className="flex gap-2 justify-end p-5 border-t border-border bg-muted">
            <Button type="button" variant="outline" className="border-input" onClick={handleCancelLateReasonDialog} disabled={punchLoading}>
              Cancel
            </Button>
            <Button
              type="button"
              className="bg-primary text-primary-foreground hover:bg-primary/90"
              onClick={handleSubmitLateReasonAndPunch}
              disabled={punchLoading || !lateReasonText.trim()}
            >
              {punchLoading ? 'Submitting…' : 'Submit for approval'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={showTourReasonDialog} onOpenChange={(open) => { if (!open) handleCancelTourReasonDialog(); }}>
        <DialogContent className="sm:max-w-md p-0 pointer-events-auto">
          <div className="border-b border-border px-5 py-5">
            <DialogHeader>
              <DialogTitle className="text-lg font-semibold text-foreground flex items-center gap-2">
                <Briefcase className="h-5 w-5 text-primary" />
                Tour details required
              </DialogTitle>
              <DialogDescription className="text-muted-foreground text-sm mt-1">
                You are punching outside office. Enter tour place and reason so it can be sent for admin/manager approval.
              </DialogDescription>
            </DialogHeader>
          </div>
          <div className="space-y-3 p-5">
            <div className="space-y-1.5">
              <Label htmlFor="tour-place-text" className="text-sm font-semibold text-foreground">
                Tour place (required) *
              </Label>
              <Input
                id="tour-place-text"
                value={tourPlaceText}
                onChange={(e) => setTourPlaceText(e.target.value)}
                placeholder="e.g. Client site - Salt Lake, Kolkata"
                className="h-10"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="tour-reason-text" className="text-sm font-semibold text-foreground">
                Tour reason (required) *
              </Label>
              <textarea
                id="tour-reason-text"
                value={tourReasonText}
                onChange={(e) => setTourReasonText(e.target.value)}
                rows={4}
                placeholder="e.g. On-site installation, client meeting, field verification..."
                className="w-full border border-input rounded-lg px-3 py-2 text-sm text-foreground placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-fuchsia-500 focus:border-transparent"
              />
            </div>
          </div>
          <div className="flex gap-2 justify-end p-5 border-t border-border bg-muted">
            <Button type="button" variant="outline" className="border-input" onClick={handleCancelTourReasonDialog} disabled={punchLoading}>
              Cancel
            </Button>
            <Button
              type="button"
              className="bg-fuchsia-600 text-white hover:bg-fuchsia-700"
              onClick={handleSubmitTourReasonAndPunch}
              disabled={punchLoading || !tourPlaceText.trim() || !tourReasonText.trim()}
            >
              {punchLoading ? 'Submitting…' : 'Submit tour request'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={showPunchOutWorkLogDialog} onOpenChange={() => {}} >
        <DialogContent className="sm:max-w-md p-0 pointer-events-auto">
          <div className="border-b border-border px-6 py-5">
            <DialogHeader>
              <DialogTitle className="text-lg font-semibold text-foreground flex items-center gap-2">
                <AlertCircle className="h-5 w-5 text-amber-600" />
                Work log required before punch out
              </DialogTitle>
              <DialogDescription className="text-muted-foreground text-sm mt-1">
                You must submit your work summary before you can punch out. This is mandatory.
              </DialogDescription>
            </DialogHeader>
          </div>

          <div className="space-y-4 p-6">
            <div className="bg-amber-50 border border-amber-200 rounded-lg p-3 text-sm text-amber-800">
              <p className="font-semibold">📋 Please describe what you worked on today</p>
              <p className="text-xs text-amber-700 mt-1">Include tasks completed, achievements, and any blockers or challenges faced.</p>
            </div>
            <div>
              <Label htmlFor="punch-work-summary" className="text-sm font-semibold text-foreground block mb-2">
                Today's Work Summary *
              </Label>
              <textarea
                id="punch-work-summary"
                value={workLogSummary}
                onChange={(e) => setWorkLogSummary(e.target.value)}
                placeholder="E.g., Completed bug fixes for feature X, attended team meeting, started documentation for API..."
                rows={4}
                className="w-full border border-input rounded-lg px-3 py-2 text-sm text-foreground placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-amber-500 focus:border-transparent"
              />
              <p className="text-xs text-muted-foreground mt-1">{workLogSummary.trim().length} characters entered</p>
            </div>
          </div>

          <div className="flex gap-3 justify-end p-6 border-t border-border bg-muted">
            <Button
              className="bg-amber-600 text-white hover:bg-amber-700 px-4 py-2 disabled:opacity-50 disabled:cursor-not-allowed"
              onClick={handleSubmitPunchOutWorkLog}
              disabled={isSubmittingWorkLog || !workLogSummary.trim()}
            >
              {isSubmittingWorkLog ? (
                <>
                  <span className="inline-block animate-spin mr-2">⏳</span>
                  Submitting...
                </>
              ) : (
                'Submit & Punch Out'
              )}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
};

