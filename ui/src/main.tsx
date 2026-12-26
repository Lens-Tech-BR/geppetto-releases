import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { connect } from './store'
import './styles.css'
import { installZoom } from './zoom'
import { installErrorReporting } from './bugreport'
import { ErrorBoundary } from './components/ErrorBoundary'

installZoom()
installErrorReporting()
connect()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </StrictMode>,
)
