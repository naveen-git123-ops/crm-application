import React from 'react';
import { Outlet } from 'react-router-dom';

export default function StockShell() {
  return (
    <div className="space-y-4 sm:space-y-6" data-testid="stock-management-page">
      <Outlet />
    </div>
  );
}
