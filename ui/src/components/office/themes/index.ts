/**
 * Registro dos temas do Escritório. Para acrescentar um tema: crie `<id>.ts` exportando um `OfficeTheme`
 * (contrato em `./types`), acrescente o id em `./ids` e em `OFFICE_THEMES` de `geppetto_app/settings.py`
 * e registre-o aqui. Valor desconhecido (config antiga, id removido) cai sempre em `office`.
 */
import { DEFAULT_THEME_ID, THEME_IDS, normalizeThemeId, type ThemeId } from './ids'
import { cyberpunkTheme } from './cyberpunk'
import { gymTheme } from './gym'
import { officeTheme } from './office'
import type { OfficeTheme } from './types'

export { DEFAULT_THEME_ID, THEME_IDS, isThemeId, normalizeThemeId, type ThemeId } from './ids'
export type { OfficeTheme } from './types'

export const THEMES: Readonly<Record<ThemeId, OfficeTheme>> = {
  office: officeTheme,
  cyberpunk: cyberpunkTheme,
  gym: gymTheme,
}
/** Na ordem de `THEME_IDS`: é a ordem dos seletores. */
export const THEME_LIST: readonly OfficeTheme[] = THEME_IDS.map(id => THEMES[id])

/** O tema do id dado; qualquer valor desconhecido devolve o escritório. */
export function getTheme(id: unknown): OfficeTheme {
  return THEMES[normalizeThemeId(id)] ?? THEMES[DEFAULT_THEME_ID]
}
