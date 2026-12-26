import type { Workspace } from './types'
import { getState, notify, run } from './store'
import { confirmDialog } from './confirm'
import { translate } from './i18n'

/** Texto do tooltip de "Pausar", igual no menu lateral e no cabeçalho da sessão. */
export const getPauseHint = () => translate('wsActions.pauseHint')

/**
 * Pausa a sessão (`/close`: fecha os CLIs e guarda o histórico). Se há subagentes trabalhando,
 * pede confirmação dizendo quantos serão interrompidos. Devolve `true` se pausou.
 */
export async function pauseWorkspace(workspace: Pick<Workspace, 'id' | 'slug'>): Promise<boolean> {
  const running = Object.values(getState().agents).filter(
    (a) => a.workspace_id === workspace.id && a.role !== 'orchestrator' && !a.hidden && a.status === 'running',
  ).length
  const runningPart =
    running === 0
      ? translate('wsActions.pauseNone')
      : running === 1
        ? translate('wsActions.pauseRunning.one')
        : translate('wsActions.pauseRunning.other', { count: running })
  const message = runningPart + translate('wsActions.pauseSuffix')
  const ok = await confirmDialog({
    title: translate('wsActions.pauseTitle', { slug: workspace.slug }),
    message,
    confirmLabel: translate('wsActions.pauseLabel'),
    danger: running > 0,
  })
  if (!ok) return false
  return (await run('POST', `/api/workspaces/${workspace.id}/close`)) !== null
}

/** Apaga a sessão do histórico (pede confirmação). */
export async function forgetWorkspace(w: Pick<Workspace, 'id' | 'slug' | 'open'>): Promise<boolean> {
  const ok = await confirmDialog({
    title: translate('wsActions.forgetTitle', { slug: w.slug }),
    message: translate('wsActions.forgetMessage', {
      openPart: w.open ? translate('wsActions.forgetOpenPart') : '',
    }),
    confirmLabel: translate('wsActions.forgetLabel'),
    danger: true,
  })
  if (!ok) return false
  return (await run('DELETE', `/api/workspaces/${w.id}`)) !== null
}

/** Tempo relativo curto ("agora", "5 min", "2 h", "3 d") de um epoch em segundos. */
export function ago(epoch: number | null | undefined): string {
  if (!epoch) return ''
  const s = Math.max(0, Date.now() / 1000 - epoch)
  if (s < 60) return translate('wsActions.agoNow')
  if (s < 3600) return translate('wsActions.agoMin', { n: Math.floor(s / 60) })
  if (s < 86400) return translate('wsActions.agoHour', { n: Math.floor(s / 3600) })
  return translate('wsActions.agoDay', { n: Math.floor(s / 86400) })
}

/** Copia texto para a área de transferência (com plano B para webviews sem a API assíncrona). */
export async function copyText(text: string, what = translate('wsActions.copyDefault')) {
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.cssText = 'position:fixed;opacity:0;pointer-events:none'
    document.body.appendChild(ta)
    ta.select()
    let ok = false
    try {
      ok = document.execCommand('copy')
    } catch {
      /* sem permissão */
    }
    ta.remove()
    if (!ok) return notify(translate('common.copyError'), 'error')
  }
  notify(translate('wsActions.copied', { what }))
}
