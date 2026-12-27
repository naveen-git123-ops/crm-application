import React from 'react';
import '@/App.css';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider } from '@/contexts/AuthContext';
import { ThemeProvider } from '@/contexts/ThemeContext';
import { Toaster } from 'sonner';
import { ProtectedRoute, RequireAuth } from '@/components/ProtectedRoute';
import { Layout } from '@/components/Layout';
import { Login } from '@/pages/Login';
import { Dashboard } from '@/pages/Dashboard';
import { Employees } from '@/pages/Employees';
import { Customers } from '@/pages/Customers';
import { Outstanding } from '@/pages/Outstanding';
import { Tasks } from '@/pages/Tasks';
import { Attendance } from '@/pages/Attendance';
import { MonthlyReport } from '@/pages/MonthlyReport';
import { Leaves } from '@/pages/Leaves';
import { Documents } from '@/pages/Documents';
import { IDCards } from '@/pages/IDCards';
import { Settings } from '@/pages/Settings';
import { Expenses } from '@/pages/Expenses';
import { Roles } from '@/pages/Roles';
import { Workspace } from '@/pages/Workspace';
import { Leads } from '@/pages/Leads';
import ViewLead from '@/pages/ViewLead';
import { GovernmentHolidays } from '@/pages/GovernmentHolidays';
import CGWFlowMetre from '@/pages/CGWFlowMetre';
import StockShell from '@/pages/stock/StockShell';
import StockProducts from '@/pages/stock/ProductsPage';
import StockProductDetail from '@/pages/stock/ProductDetailPage';
import { BusinessPotential } from '@/pages/BusinessPotential';
import { BpoDesk } from '@/pages/BpoDesk';
import { BpoSiteVisit } from '@/pages/BpoSiteVisit';
import { Operations } from '@/pages/Operations';
import { OperationWorkspace } from '@/pages/OperationWorkspace';
import { ServiceMaintenance } from '@/pages/ServiceMaintenance';
import { ServiceRequestDetail } from '@/pages/ServiceRequestDetail';
import { SiteVisits } from '@/pages/SiteVisits';
import { userCanAccessSiteVisits } from '@/lib/permissions';

function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <BrowserRouter>
          <Toaster position="top-right" richColors />
          <Routes>
            <Route path="/login" element={<Login />} />

            <Route element={<RequireAuth />}>
              <Route element={<Layout />}>
                <Route
                  path="/dashboard"
                  element={
                    <ProtectedRoute requiredPermission="dashboard">
                      <Dashboard />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/leads"
                  element={
                    <ProtectedRoute requiredPermission="leads">
                      <Leads />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/viewlead/:leadId"
                  element={
                    <ProtectedRoute requiredPermission="leads">
                      <ViewLead />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/employees"
                  element={
                    <ProtectedRoute requiredPermission="employees">
                      <Employees />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/customers"
                  element={
                    <ProtectedRoute requiredPermission="customers">
                      <Customers />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/outstanding"
                  element={
                    <ProtectedRoute requiredPermission="outstanding">
                      <Outstanding />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/create-cgwa/:id"
                  element={
                    <ProtectedRoute requiredPermission="cgw-flow-metre">
                      <CGWFlowMetre mode="create" />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/create-cgwa"
                  element={
                    <ProtectedRoute requiredPermission="cgw-flow-metre">
                      <CGWFlowMetre mode="create" />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/my-cgwa-drafts"
                  element={
                    <ProtectedRoute requiredPermission="cgw-flow-metre">
                      <CGWFlowMetre mode="drafts" />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/view-cgwa"
                  element={
                    <ProtectedRoute requiredPermission="cgw-flow-metre">
                      <CGWFlowMetre mode="view" />
                    </ProtectedRoute>
                  }
                />
                <Route path="/cgw-flow-metre" element={<Navigate to="/view-cgwa" replace />} />

                <Route
                  path="/stock-management"
                  element={
                    <ProtectedRoute requiredPermission="stock-management">
                      <StockShell />
                    </ProtectedRoute>
                  }
                >
                  <Route index element={<Navigate to="products" replace />} />
                  <Route path="products" element={<StockProducts />} />
                  <Route path="products/:itemId" element={<StockProductDetail />} />
                  <Route path="*" element={<Navigate to="/stock-management/products" replace />} />
                </Route>

                <Route
                  path="/business-potential"
                  element={
                    <ProtectedRoute requiredPermission="business-potential">
                      <BusinessPotential />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/bpo-desk"
                  element={
                    <ProtectedRoute requiredPermission="bpo-desk">
                      <BpoDesk />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/bpo-site-visit"
                  element={
                    <ProtectedRoute requiredPermission="bpo-site-visit">
                      <BpoSiteVisit />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/tasks"
                  element={
                    <ProtectedRoute requiredPermission="tasks">
                      <Tasks />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/attendance"
                  element={
                    <ProtectedRoute requiredPermission="attendance">
                      <Attendance />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/monthly-report"
                  element={
                    <ProtectedRoute requiredPermission="monthly-report">
                      <MonthlyReport />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/leaves"
                  element={
                    <ProtectedRoute requiredPermission="leaves">
                      <Leaves />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/operations"
                  element={
                    <ProtectedRoute requiredPermission="operations">
                      <Operations />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/operations/:operationId"
                  element={
                    <ProtectedRoute requiredPermission="operations">
                      <OperationWorkspace />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/service-maintenance"
                  element={
                    <ProtectedRoute requiredPermission="service-maintenance">
                      <ServiceMaintenance />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/service-maintenance/:serviceId"
                  element={
                    <ProtectedRoute requiredPermission="service-maintenance">
                      <ServiceRequestDetail />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/site-visits"
                  element={
                    <ProtectedRoute allow={userCanAccessSiteVisits}>
                      <SiteVisits />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/expenses"
                  element={
                    <ProtectedRoute requiredPermission="expenses">
                      <Expenses />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/roles"
                  element={
                    <ProtectedRoute requiredPermission="roles">
                      <Roles />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/workspace"
                  element={
                    <ProtectedRoute requiredPermission="workspace">
                      <Workspace />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/documents"
                  element={
                    <ProtectedRoute requiredPermission="documents">
                      <Documents />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/government-holidays"
                  element={
                    <ProtectedRoute requiredPermission="holidays">
                      <GovernmentHolidays />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/idcards"
                  element={
                    <ProtectedRoute requiredPermission="idcards">
                      <IDCards />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/settings"
                  element={
                    <ProtectedRoute>
                      <Settings />
                    </ProtectedRoute>
                  }
                />
              </Route>
            </Route>

            <Route path="/" element={<Navigate to="/dashboard" replace />} />
            <Route path="*" element={<Navigate to="/dashboard" replace />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </ThemeProvider>
  );
}

export default App;
