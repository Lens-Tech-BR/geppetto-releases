import logoLarge from '../assets/logo.svg'
import logoSmall from '../assets/logo-small.svg'

/** Marca oficial do Geppetto (G em 4 lâminas + `>_`). Até 32 px usa a variante simplificada. */
export function BrandMark({ size = 22, className = '' }: { size?: number; className?: string }) {
  return (
    <img
      className={`brand-mark ${className}`.trim()}
      src={size <= 32 ? logoSmall : logoLarge}
      width={size}
      height={size}
      alt=""
      aria-hidden="true"
      draggable={false}
    />
  )
}
