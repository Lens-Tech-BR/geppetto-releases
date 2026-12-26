import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { getState, run, useApp } from '../store'
import { resolveLang, setLang, useLang, useT, type Lang, type MessageKey } from '../i18n'
import { cssRect, useZoom, viewport } from '../zoom'
import { clipToBounds, intersectBox, isFullyVisible, isRendered, placeCard, scrollBlockFor, spotlightBox, type Box } from './tourLayout'
import { Segmented } from './dialogs'
import { EMPTY_SNAPSHOT, TOUR_STEPS, modalTransition, pickTarget, shouldAutoAdvance, stepSatisfied, wantsMenu, type SettingsTab, type TourSnapshot } from './tourSteps'
import { resetScanProbe, useTourProbe } from './tourProbe'
import type { Settings } from '../types'

/** Evento que pede ao menu "CLIs" (WorkspaceView) para abrir/fechar durante o passo Executors. */
export const TOUR_MENU_EVENT = 'geppetto:tour-cli-menu'

/** Existe, está renderizado (sem display:none/ancestral oculto) e tem tamanho; pode estar fora da vista. */
function findRendered(target: string): HTMLElement | null {
  for (const el of document.querySelectorAll<HTMLElement>(`[data-tour="${target}"]`)) {
    if (el.closest('[hidden]')) continue
    if (typeof el.checkVisibility === 'function' && !el.checkVisibility()) continue
    if (isRendered(cssRect(el.getBoundingClientRect()))) return el
  }
  return null
}

/** Ancestral rolável mais próximo (overflow auto/scroll em y). */
function scrollParent(el: HTMLElement): HTMLElement | null {
  for (let p = el.parentElement; p; p = p.parentElement) {
    const oy = getComputedStyle(p).overflowY
    if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight) return p
  }
  return null
}

/** Área visível: janela ∩ contêiner rolável do alvo. */
function visibleBounds(el: HTMLElement): Box {
  const vp = viewport()
  const win: Box = { left: 0, top: 0, width: vp.width, height: vp.height }
  const sp = scrollParent(el)
  if (!sp) return win
  const r = cssRect(sp.getBoundingClientRect())
  return intersectBox(win, { left: r.left, top: r.top, width: r.width, height: r.height }) ?? win
}

const rectBox = (el: HTMLElement): Box => {
  const r = cssRect(el.getBoundingClientRect())
  return { left: r.left, top: r.top, width: r.width, height: r.height }
}

/** Primeiro alvo da cadeia (do específico ao pai) que existe e está renderizado; `box` já recortado à área visível. */
function measure(
  targets: string[],
  scrollOnce: (name: string) => boolean,
): { name: string | null; box: Box | null } {
  const name = pickTarget(targets, (n) => !!findRendered(n))
  const el = name ? findRendered(name) : null
  if (!name || !el) return { name: null, box: null }
  if (scrollOnce(name)) {
    const full = rectBox(el)
    const bounds = visibleBounds(el)
    if (!isFullyVisible(full, bounds)) {
      el.scrollIntoView({ block: scrollBlockFor(full, bounds), inline: 'nearest' })
    }
  }
  return { name, box: clipToBounds(rectBox(el), visibleBounds(el)) }
}

const sameBox = (a: Box | null, b: Box | null) =>
  a === b || (!!a && !!b && a.left === b.left && a.top === b.top && a.width === b.width && a.height === b.height)

interface TourProps {
  onClose: () => void
  onOpenGuide: () => void
  /** Settings aberto agora (pelo usuário ou pelo tutorial). */
  settingsOpen: boolean
  openSettings: (tab: SettingsTab) => void
  closeSettings: () => void
}

export function Tour({ onClose, onOpenGuide, settingsOpen, openSettings, closeSettings }: TourProps) {
  const t = useT()
  const lang = useLang()
  const zoom = useZoom()
  const [index, setIndex] = useState(0)
  const [box, setBox] = useState<Box | null>(null)
  const [card, setCard] = useState({ width: 360, height: 220 })
  const cardRef = useRef<HTMLDivElement>(null)
  const pending = useRef<Partial<Settings['general']>>({})
  const [menuOpen, setMenuOpen] = useState(false)
  const owns = useRef(false)
  const settingsOpenRef = useRef(settingsOpen)
  settingsOpenRef.current = settingsOpen
  const scrolled = useRef('')
  const step = TOUR_STEPS[index]
  const last = index === TOUR_STEPS.length - 1

  // Foto do estado para as condições de avanço: o rascunho das Configurações (sonda) vale mais que o salvo.
  const settings = useApp((s) => s.settings)
  const workspaces = useApp((s) => s.workspaces)
  const probe = useTourProbe()
  const snap: TourSnapshot = {
    ...EMPTY_SNAPSHOT,
    providersCount: probe.providersCount ?? settings?.providers.length ?? 0,
    hasOrchestrator: probe.hasOrchestrator ?? (settings?.orchestrators.length ?? 0) > 0,
    executorsCount: probe.executorsCount ?? settings?.executors.length ?? 0,
    sessionsCount: Object.keys(workspaces).length,
    settingsOpen,
    detecting: probe.detecting ?? false,
    scanned: probe.scanned ?? false,
    scanFoundNone: probe.scanFoundNone ?? false,
    settingsDirty: probe.settingsDirty ?? false,
    newSessionOpen: probe.newSessionOpen ?? false,
    newSessionHasFolder: probe.newSessionHasFolder ?? false,
  }
  const satisfied = stepSatisfied(step, snap)
  const interactive = !!step.advance
  const blocked = interactive && !satisfied
  // Se a ação já estava cumprida ao entrar no passo, mostra ✓ e libera "Próximo" sem avançar sozinho.
  const entry = useRef({ index: -1, sat: false })
  if (entry.current.index !== index) entry.current = { index, sat: satisfied }
  useEffect(() => resetScanProbe(), [])

  /** Salva parte de `general` preservando o resto; os PUTs acumulam para não se sobrescreverem. */
  const save = useCallback(async (patch: Partial<Settings['general']>) => {
    pending.current = { ...pending.current, ...patch }
    const cur = getState().settings
    if (!cur) return
    await run('PUT', '/api/settings', { ...cur, general: { ...cur.general, ...pending.current } })
  }, [])

  const finish = useCallback(
    (openGuide = false) => {
      void save({ onboarding_done: true })
      if (owns.current) closeSettings() // só fecha o Settings que o próprio tutorial abriu; nada é salvo
      owns.current = false
      onClose()
      if (openGuide) onOpenGuide()
    },
    [save, onClose, onOpenGuide, closeSettings],
  )
  const go = () => setIndex((i) => Math.min(TOUR_STEPS.length - 1, i + 1))
  const next = () => (last ? finish() : blocked ? undefined : go())
  const skipStep = () => (last ? finish() : go())
  const back = () => setIndex((i) => Math.max(0, i - 1))

  // Condição cumprida durante o passo: mostra o ✓ por instantes e avança sozinho.
  const autoAdvance = shouldAutoAdvance(step, entry.current.sat, satisfied)
  useEffect(() => {
    if (!autoAdvance) return
    const id = window.setTimeout(() => setIndex((i) => (i === index ? Math.min(TOUR_STEPS.length - 1, i + 1) : i)), 900)
    return () => window.clearTimeout(id)
  }, [autoAdvance, index])
  // Passo "clique no alvo": o clique real acontece na UI; depois dele o tutorial segue.
  useEffect(() => {
    const a = step.advance
    if (!a || a.kind !== 'click') return
    const onClick = (e: MouseEvent) => {
      const el = e.target as HTMLElement | null
      if (!el?.closest(`[data-tour="${a.target}"]`)) return
      window.setTimeout(() => setIndex((i) => (i === index ? Math.min(TOUR_STEPS.length - 1, i + 1) : i)), 0)
    }
    document.addEventListener('click', onClick, true)
    return () => document.removeEventListener('click', onClick, true)
  }, [step, index])

  // Abre/troca/fecha o Settings conforme o passo (nos dois sentidos); nunca fecha o que o usuário abriu.
  useEffect(() => {
    const tr = modalTransition(step.tab, { open: settingsOpenRef.current, owns: owns.current })
    owns.current = tr.owns
    if (tr.action === 'open' || tr.action === 'switch') openSettings(step.tab as SettingsTab)
    else if (tr.action === 'close') closeSettings()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index])
  // Ao desmontar (pular, Esc, fim), fecha o Settings do tutorial e o menu de CLIs.
  useEffect(
    () => () => {
      if (owns.current) closeSettings()
      window.dispatchEvent(new CustomEvent(TOUR_MENU_EVENT, { detail: false }))
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  )
  useEffect(() => {
    window.dispatchEvent(new CustomEvent(TOUR_MENU_EVENT, { detail: menuOpen }))
  }, [menuOpen])

  // Mede o alvo ao trocar de passo e a cada resize/scroll/zoom; o poll cobre mudanças de layout sem evento
  // (aba do Settings que acaba de renderizar, menu que abriu). Rola o alvo para a vista antes de medir.
  useEffect(() => {
    const update = () => {
      const m = measure(step.targets, (name) => {
        const mark = `${index}:${name}`
        if (scrolled.current === mark) return false
        scrolled.current = mark
        return true
      })
      setBox((prev) => (sameBox(prev, m.box) ? prev : m.box))
      const open = wantsMenu(step, m.name)
      setMenuOpen((prev) => (prev === open ? prev : open))
    }
    update()
    window.addEventListener('resize', update)
    window.addEventListener('scroll', update, true)
    const timer = window.setInterval(update, 250)
    return () => {
      window.removeEventListener('resize', update)
      window.removeEventListener('scroll', update, true)
      window.clearInterval(timer)
    }
  }, [index, step, zoom])

  useLayoutEffect(() => {
    const el = cardRef.current
    if (!el) return
    const w = el.offsetWidth
    const h = el.offsetHeight
    setCard((c) => (c.width === w && c.height === h ? c : { width: w, height: h }))
  }, [index, lang, box])

  useEffect(() => {
    if (!TOUR_STEPS[index].advance) cardRef.current?.focus() // passos interativos preservam o foco do app
  }, [index])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      const inButton = !!el && (el.tagName === 'BUTTON' || el.tagName === 'INPUT' || el.tagName === 'SELECT')
      const inRadio = !!el?.closest('[role="radiogroup"]')
      const typing = !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable)
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        finish()
      } else if ((e.key === 'Enter' && !inButton) || (e.key === 'ArrowRight' && !inRadio && !typing)) {
        e.preventDefault()
        next()
      } else if (e.key === 'ArrowLeft' && !inRadio && !typing) {
        e.preventDefault()
        back()
      }
    }
    // Captura: o Esc do tutorial vem antes do de modais abertos por baixo.
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  })

  const vp = viewport()
  const spot = box ? spotlightBox(box, vp) : null
  const place = placeCard(box, card, vp)
  const key = (suffix: string) => `tour.${step.id}.${suffix}` as MessageKey
  const title = t(key('title'))

  const holeOpen = interactive && !!spot
  return (
    <div className={`tour${holeOpen ? ' tour-hole' : ''}`} data-lang={lang}>
      {spot ? (
        <div
          className={`tour-spot${interactive ? ' pulse' : ''}`}
          style={{ left: spot.left, top: spot.top, width: spot.width, height: spot.height }}
        />
      ) : (
        <div className="tour-dim" />
      )}
      {holeOpen && spot && (
        <>
          {/* Quatro bloqueadores em volta do recorte: só o alvo destacado recebe cliques. */}
          <div className="tour-block" style={{ left: 0, top: 0, right: 0, height: Math.max(0, spot.top) }} />
          <div className="tour-block" style={{ left: 0, right: 0, top: spot.top + spot.height, bottom: 0 }} />
          <div className="tour-block" style={{ left: 0, top: spot.top, width: Math.max(0, spot.left), height: spot.height }} />
          <div className="tour-block" style={{ left: spot.left + spot.width, right: 0, top: spot.top, height: spot.height }} />
        </>
      )}
      <div
        ref={cardRef}
        className={`tour-card placement-${place.placement}`}
        style={{ left: place.left, top: place.top }}
        role="dialog"
        aria-modal="true"
        aria-label={t('tour.dialogAria')}
        aria-labelledby="tour-title"
        tabIndex={-1}
      >
        <span className="tour-step">
          {t('tour.step', { n: index + 1, total: TOUR_STEPS.length })}
          {step.optional && <em className="tour-optional"> · {t('tour.optional')}</em>}
        </span>
        <h3 id="tour-title">{title}</h3>
        <p>{t(key('body'))}</p>
        {step.needsSession && !box && <p className="hint">{t('tour.needsSession')}</p>}
        {step.id === 'cfgDetect' && snap.scanned && snap.scanFoundNone && <p className="tour-help">{t('tour.cfgDetect.none')}</p>}
        {step.id === 'cfgDetect' && snap.detecting && <p className="hint">{t('tour.detecting')}</p>}
        {interactive && (
          <p className={`tour-action${satisfied ? ' done' : ''}`} role="status">
            {satisfied ? `✓ ${t('tour.done')}` : `👉 ${t(key('action'))}`}
          </p>
        )}
        {step.id === 'welcome' && (
          <Segmented<Lang>
            ariaLabel={t('dialogs.settings.general.language')}
            value={resolveLang(lang)}
            options={[
              { value: 'pt-BR', label: t('dialogs.settings.general.langPt') },
              { value: 'en', label: t('dialogs.settings.general.langEn') },
            ]}
            onChange={(l) => {
              setLang(l)
              void save({ language: l })
            }}
          />
        )}
        <div className="tour-actions">
          <button className="btn tour-skip" onClick={() => finish()}>
            {t('tour.skip')}
          </button>
          {blocked && !last && (
            <button className="btn tour-skip" onClick={skipStep}>
              {t('tour.skipStep')}
            </button>
          )}
          <span className="grow" />
          {index > 0 && (
            <button className="btn" onClick={back}>
              {t('tour.back')}
            </button>
          )}
          {step.cta && (
            <button className="btn" onClick={() => finish(true)}>
              {t('tour.guide.cta')}
            </button>
          )}
          <button className="btn primary" onClick={next} disabled={blocked} title={blocked ? t('tour.doAction') : undefined}>
            {last ? t('tour.finish') : step.start ? t('tour.welcome.start') : t('tour.next')}
          </button>
        </div>
      </div>
    </div>
  )
}
