import { Component, type ErrorInfo, type ReactNode } from 'react'
import { reportProblem } from '../bugreport'
import { makeError } from '../bugreportCore'
import { translate } from '../i18n'
import { getState, isOpenMode } from '../store'
import { BugReportDialog } from './BugReportDialog'

/** Error Boundary do topo: em vez de tela branca, oferece "Enviar para os devs" e "Recarregar". */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('Erro de renderização', error, info.componentStack)
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    const t = translate
    const canReport = !isOpenMode(getState())
    return (
      <div className="crash-screen" role="alert">
        <h1>{t('bugreport.crashTitle')}</h1>
        <p>{t(canReport ? 'bugreport.crashBody' : 'bugreport.crashBodyOpen')}</p>
        <pre className="crash-detail">{error.message.slice(0, 300)}</pre>
        <div className="crash-actions">
          {canReport && (
            <button className="btn primary" onClick={() => void reportProblem('error', makeError('ui', error))}>
              {t('bugreport.action')}
            </button>
          )}
          <button className="btn" onClick={() => window.location.reload()}>
            {t('bugreport.reload')}
          </button>
        </div>
        <BugReportDialog />
      </div>
    )
  }
}
