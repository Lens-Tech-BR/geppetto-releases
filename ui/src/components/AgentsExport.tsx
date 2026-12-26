import { useState } from 'react'
import { Copy, Download, FolderOpen } from 'lucide-react'
import { api, notify } from '../store'
import { copyText } from '../format'
import { useT } from '../i18n'

/** POST /api/agents/export: arquivos gravados e a sugestão de instalação da skill (o app não a executa). */
interface AgentsExportResult {
  dir: string
  markdown: string
  json: string
  skill: string
  skill_dir: string
  install_command: string
  executors: number
  orchestrators: number
  tasks: number
}

const baseName = (path: string) => path.split(/[\\/]/).pop() || path

/**
 * Configurações → Papéis: exporta agentes, categorias (forças por tipo de tarefa) e histórico para o Orca.
 * Usa as configurações SALVAS; funciona também com a licença bloqueada (a tela de licença abre as Configurações).
 */
export function AgentsExport({ dirty }: { dirty: boolean }) {
  const t = useT()
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<AgentsExportResult | null>(null)
  const [error, setError] = useState('')

  const run = async () => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      setResult(await api<AgentsExportResult>('POST', '/api/agents/export'))
    } catch (err) {
      setError(t('agentsExport.error', { error: err instanceof Error ? err.message : String(err) }))
    }
    setBusy(false)
  }

  const reveal = async () => {
    try {
      const { ok } = await api<{ ok: boolean }>('POST', '/api/agents/export/reveal')
      if (!ok) notify(t('agentsExport.openFolderError'), 'error')
    } catch {
      notify(t('agentsExport.openFolderError'), 'error')
    }
  }

  const copy = async (text: string) => notify((await copyText(text)) ? t('common.copied') : t('common.copyError'))

  return (
    <div className="settings-group agents-export">
      <h4>{t('agentsExport.title')}</h4>
      <p className="hint">{t('agentsExport.desc')}</p>
      {dirty && <p className="hint">{t('agentsExport.dirtyHint')}</p>}
      <div className="agents-export-actions">
        <button className="btn" type="button" onClick={run} disabled={busy}>
          <Download size={14} /> {busy ? t('agentsExport.exporting') : t('agentsExport.button')}
        </button>
      </div>
      {error && <span className="error">{error}</span>}
      {result && (
        <div className="agents-export-result">
          <span className="ok-line">
            {t('agentsExport.done', { executors: result.executors, orchestrators: result.orchestrators, tasks: result.tasks })}
          </span>
          <div className="agents-export-actions">
            <span className="hint agents-export-path">
              {t('agentsExport.savedIn')} <code>{result.dir}</code>
            </span>
            <button className="btn small" type="button" onClick={reveal}>
              <FolderOpen size={12} /> {t('agentsExport.openFolder')}
            </button>
            <button className="btn small" type="button" onClick={() => copy(result.dir)}>
              <Copy size={12} /> {t('agentsExport.copyPath')}
            </button>
          </div>
          <b>{t('agentsExport.skillTitle')}</b>
          <p className="hint">{t('agentsExport.skillDesc')}</p>
          <pre className="guide-pre" tabIndex={0}>
            {result.install_command}
          </pre>
          <div className="agents-export-actions">
            <button className="btn small" type="button" onClick={() => copy(result.install_command)}>
              <Copy size={12} /> {t('agentsExport.copyCommand')}
            </button>
          </div>
          <p className="hint">{t('agentsExport.projectAlt', { file: baseName(result.markdown) })}</p>
        </div>
      )}
    </div>
  )
}
