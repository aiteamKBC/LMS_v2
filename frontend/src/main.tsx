import { StrictMode } from 'react'
import './i18n'
import { createRoot } from 'react-dom/client'
import './components/feature/RecordingControls.css'
import './components/feature/WorkspaceColourTheme.css'
import './index.css'
import './learner-theme.css'
import App from './App.tsx'
import './coach-theme.css'
import './components/feature/WorkspaceSidebarTheme.css'
import './components/feature/WorkspaceChromeTheme.css'
import './components/feature/WorkspaceEnrolmentTheme.css'
import './styles/dropdowns.css'
import './styles/search-fields.css'
import { installAuditRequestContext } from './lib/auditRequestContext'
import { installIdempotencyKeys } from './lib/idempotencyKey'
import { installPerformanceDiagnostics } from './lib/performanceDiagnostics'
import { installReviewHistoryGuard } from './lib/reviewHistoryGuard'

installPerformanceDiagnostics()
installAuditRequestContext()
installReviewHistoryGuard()
installIdempotencyKeys()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
