/**
 * Ids dos temas do Escritório (Palco). Módulo PURO (sem arte, sem DOM): é usado pelo seletor, pelo
 * Stage e pelos testes (`node --test ui/tests/office.test.mjs`). Espelha `OFFICE_THEMES` em
 * `geppetto_app/settings.py` (`general.office_theme`): acrescentar um tema exige mudar os dois lados.
 */
export const THEME_IDS = ['office', 'cyberpunk', 'gym'] as const
export type ThemeId = (typeof THEME_IDS)[number]
export const DEFAULT_THEME_ID: ThemeId = 'office'

export function isThemeId(value: unknown): value is ThemeId {
  return typeof value === 'string' && (THEME_IDS as readonly string[]).includes(value)
}

/** Valor desconhecido (ausente, de versão futura, editado à mão) cai no tema padrão. Nunca lança. */
export function normalizeThemeId(value: unknown): ThemeId {
  const id = typeof value === 'string' ? value.trim().toLowerCase() : ''
  return isThemeId(id) ? id : DEFAULT_THEME_ID
}
