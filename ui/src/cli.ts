import type { Agent, Settings } from './types'

export type CliKind = 'claude' | 'agy' | 'gemini' | 'codex' | 'cursor' | 'generic'

export interface CliLook {
  kind: CliKind
  label: string
  glyph: string
  /** Cor de destaque (glifo, borda em foco, cursor, seleção). */
  color: string
  /** Degradê opcional (agy/Gemini): usado no glifo e na linha do topo do painel. */
  gradient?: string
}

const GEMINI_GRADIENT = 'linear-gradient(90deg, #4796E4, #847ACE, #C3677F)'

/** ÚNICO lugar com a identidade visual de cada CLI. */
export const CLI_LOOK: Record<CliKind, CliLook> = {
  claude: { kind: 'claude', label: 'Claude Code', glyph: '✻', color: '#D97757' },
  agy: { kind: 'agy', label: 'Antigravity', glyph: '✦', color: '#847ACE', gradient: GEMINI_GRADIENT },
  gemini: { kind: 'gemini', label: 'Gemini CLI', glyph: '✦', color: '#847ACE', gradient: GEMINI_GRADIENT },
  codex: { kind: 'codex', label: 'Codex', glyph: '>_', color: '#d4d4d8' },
  cursor: { kind: 'cursor', label: 'Cursor Agent', glyph: '◆', color: '#a1a1aa' },
  generic: { kind: 'generic', label: 'CLI', glyph: '❯', color: '#5ea8ff' },
}

/** Tipo de CLI pelo basename do comando do provider (com fallback pelo adapter). */
export function cliKind(command: string | undefined, adapter?: string): CliKind {
  const base = (command ?? '').split(/[/\\]/).pop()!.toLowerCase().replace(/\.(exe|cmd|bat|ps1)$/, '')
  if (base === 'claude') return 'claude'
  if (base === 'agy') return 'agy'
  if (base === 'gemini') return 'gemini'
  if (base === 'codex') return 'codex'
  if (base === 'cursor-agent' || base === 'agent' || base === 'cursor') return 'cursor'
  return adapter === 'claude' ? 'claude' : 'generic'
}

export function cliLook(agent: Pick<Agent, 'provider_id' | 'adapter'>, settings: Settings | null): CliLook {
  const provider = settings?.providers.find((p) => p.id === agent.provider_id)
  return CLI_LOOK[cliKind(provider?.command || agent.provider_id, agent.adapter)]
}
