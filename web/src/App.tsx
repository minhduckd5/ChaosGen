import React from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { InfraProvider } from './context/InfraContext';
import { AppShell } from './components/AppShell';
import { DashboardPage } from './pages/DashboardPage';
import { TelemetryAdvisorPage } from './pages/TelemetryAdvisorPage';
import { ExperimentsPage } from './pages/ExperimentsPage';
import { CatalogRoute } from './pages/CatalogPage';
import { AuditPage } from './pages/AuditPage';
import { EvaluationPage } from './pages/EvaluationPage';
import { SettingsPage } from './pages/SettingsPage';
import { ModulesPage } from './pages/ModulesPage';

export const App: React.FC = () => {
  return (
    <BrowserRouter>
      <InfraProvider>
        <Routes>
          <Route element={<AppShell />}>
            <Route index element={<DashboardPage />} />
            <Route path="dashboard" element={<DashboardPage />} />
            <Route path="telemetry" element={<TelemetryAdvisorPage />} />
            <Route path="catalog" element={<CatalogRoute />} />
            <Route path="experiments" element={<ExperimentsPage />} />
            <Route path="modules" element={<ModulesPage />} />
            <Route path="audit" element={<AuditPage />} />
            <Route path="evaluation" element={<EvaluationPage />} />
            <Route path="settings" element={<SettingsPage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </InfraProvider>
    </BrowserRouter>
  );
};
