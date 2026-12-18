import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { tokenStore } from "./api/client";
import { AppShell } from "./components/AppShell";
import BaselineDetailPage from "./pages/BaselineDetailPage";
import BaselineListPage from "./pages/BaselineListPage";
import ComparePage from "./pages/ComparePage";
import LoginPage from "./pages/LoginPage";
import NewTaskPage from "./pages/NewTaskPage";
import SamplesPage from "./pages/SamplesPage";
import TaskListPage from "./pages/TaskListPage";
import TaskReportPage from "./pages/TaskReportPage";

function RequireLogin({ children }: { children: React.ReactNode }) {
  const loc = useLocation();
  if (!tokenStore.get()) {
    return <Navigate to={`/login?from=${encodeURIComponent(loc.pathname + loc.search)}`} replace />;
  }
  return <>{children}</>;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        element={
          <RequireLogin>
            <AppShell />
          </RequireLogin>
        }
      >
        <Route path="/" element={<Navigate to="/tasks" replace />} />
        <Route path="/tasks" element={<TaskListPage />} />
        <Route path="/tasks/new" element={<NewTaskPage />} />
        <Route path="/tasks/:taskId" element={<TaskReportPage />} />
        <Route path="/tasks/:taskId/samples" element={<SamplesPage />} />
        <Route path="/compare" element={<ComparePage />} />
        <Route path="/baselines" element={<BaselineListPage />} />
        <Route path="/baselines/:baselineId" element={<BaselineDetailPage />} />
        <Route path="*" element={<Navigate to="/tasks" replace />} />
      </Route>
    </Routes>
  );
}
