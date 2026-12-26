/** Chave de cache da ficha do catálogo: o idioma faz parte dela, senão trocar o idioma serviria a observação antiga. */
export function catalogCardKey(
  provider: { id: string; command: string; adapter: string } | undefined,
  model: string,
  lang: string,
): string {
  return provider ? JSON.stringify([provider.id, provider.command, provider.adapter, model, lang]) : ''
}
