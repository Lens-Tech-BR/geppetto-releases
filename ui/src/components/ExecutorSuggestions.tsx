import { useEffect, useState } from 'react'
import { Gauge, Plus, Sparkles } from 'lucide-react'
import type { Profile, Settings, SuggestedOrchestrator, SuggestedProfile, SuggestionPackage, Suggestions } from '../types'
import { formatBenchmarkDetail, formatTokenPrice, formatTokenPriceDetail, formatUsdRate, profileIdFor } from '../format'
import { api, notify, useApp } from '../store'
import { useLang, useT } from '../i18n'

const sameProfile = (p: Profile, s: Pick<SuggestedProfile, 'provider' | 'model' | 'effort'>) =>
  p.provider === s.provider && p.model === s.model && (p.effort || '') === (s.effort || '')

function useSuggestions(draft: Settings): { data: Suggestions | null; error: string } {
  const detected = useApp((s) => s.detected)
  const savedSettings = useApp((s) => s.settings)
  const lang = useLang()
  const [data, setData] = useState<Suggestions | null>(null)
  const [error, setError] = useState('')
  const draftKey = JSON.stringify({ providers: draft.providers, executors: draft.executors })
  const savedKey = JSON.stringify({ providers: savedSettings?.providers, executors: savedSettings?.executors })
  useEffect(() => {
    let alive = true
    setError('')
    api<Suggestions>('POST', '/api/executors/suggestions', { providers: draft.providers, executors: draft.executors, language: lang })
      .then((r) => {
        if (!alive) return
        setError('')
        setData(r)
      })
      .catch((err) => alive && setError(String(err)))
    return () => {
      alive = false
    }
    // draftKey e savedKey serializam providers e executors para evitar recálculo por referência nova
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detected?.updated_at, draftKey, savedKey, lang])
  return { data, error }
}

function Bar({ label, value, max, text, title }: { label: string; value: number; max: number; text: string; title?: string }) {
  return (
    <div className="sug-metric" title={title ?? `${label}: ${text}`}>
      <span>{label}</span>
      <div className="sug-bar">
        <i style={{ width: `${Math.max(4, Math.min(100, (value / max) * 100))}%` }} />
      </div>
      <b>{text}</b>
    </div>
  )
}

function Card({ pkg, onApply, missing }: { pkg: SuggestionPackage; onApply: () => void; missing: number }) {
  const t = useT()
  const costText = `${pkg.cost.toFixed(1)}/5`
  const costTitle =
    pkg.avg_blended_usd != null
      ? t('suggestions.costTitleAvg', { cost: pkg.cost.toFixed(1), rate: formatUsdRate(pkg.avg_blended_usd) })
      : t('suggestions.costTitle', { cost: pkg.cost.toFixed(1) })
  return (
    <div className="sug-card">
      <div className="sug-head">
        <b>{pkg.name}</b>
        <span>
          {pkg.tagline}
          {pkg.avg_blended_usd != null ? ` · ~${formatUsdRate(pkg.avg_blended_usd)}/1M tok` : ''}
        </span>
      </div>
      {pkg.same_as && <div className="sug-same">{t('suggestions.sameAs', { name: pkg.same_as })}</div>}
      <ul className="sug-profiles">
        {pkg.profiles.length === 0 && <li className="sug-empty">{t('suggestions.noKnownModels')}</li>}
        {pkg.profiles.map((p) => (
          <li key={p.id} title={p.strengths.join(', ')}>
            <b>{p.label}</b>
            <span>{p.provider} · {p.model}{p.effort ? ` · ${p.effort}` : ''}</span>
            <div className="sug-badges">
              <span className="meta-pill price" title={formatTokenPriceDetail(p.price, p.blended_price, p.price_note)}>
                {formatTokenPrice(p.price, p.price_note)}
              </span>
              {p.benchmark_avg != null && (
                <span className="meta-pill accent" title={formatBenchmarkDetail(p.benchmark_avg)}>
                  {t('suggestions.benchChip', { score: Math.round(p.benchmark_avg) })}
                </span>
              )}
            </div>
            {p.reason && <em className="sug-reason">{p.reason}</em>}
          </li>
        ))}
      </ul>
      <Bar label={t('suggestions.costLabel')} value={pkg.cost} max={5} text={costText} title={costTitle} />
      {pkg.benchmark_avg != null ? (
        <Bar
          label={t('suggestions.demandsLabel')}
          value={pkg.benchmark_avg}
          max={100}
          text={`${Math.round(pkg.benchmark_avg)}/100`}
          title={t('suggestions.demandsTitle', { score: Math.round(pkg.benchmark_avg), quality: pkg.quality.toFixed(1) })}
        />
      ) : (
        <Bar label={t('suggestions.qualityLabel')} value={pkg.quality} max={5.5} text={pkg.quality.toFixed(1)} />
      )}
      <Bar label={t('suggestions.efficiencyLabel')} value={pkg.efficiency_index} max={100} text={`${Math.round(pkg.efficiency_index)}/100`} />
      <button className="btn" disabled={!pkg.profiles.length || missing === 0} onClick={onApply}>
        <Plus size={14} /> {missing === 0 && pkg.profiles.length ? t('suggestions.alreadyAdded') : t('suggestions.apply')}
      </button>
    </div>
  )
}

/** Sugestões de orquestradores recomendados para o conjunto de IAs ativadas. */
export function OrchestratorSuggestions({ draft, onApply }: { draft: Settings; onApply: (patch: Partial<Settings>) => void }) {
  const t = useT()
  const { data, error } = useSuggestions(draft)
  if (error && !data) return null
  const items = data?.orchestrators?.slice(0, 2) ?? []
  if (items.length === 0) return null

  const addOrch = (o: SuggestedOrchestrator) => {
    if (draft.orchestrators.some((p) => sameProfile(p, o))) return
    const next: Profile = {
      id: '',
      provider: o.provider,
      model: o.model,
      label: '',
      description: '',
      strengths: null,
      avoid_for: null,
      cost_tier: null,
      effort: o.effort || '',
    }
    const patch: Partial<Settings> = { orchestrators: [...draft.orchestrators, next] }
    if (draft.orchestrators.length === 0) {
      patch.general = { ...draft.general, default_orchestrator: profileIdFor(o.provider, o.model, o.effort) }
    }
    onApply(patch)
    notify(t('suggestions.orchAdded', { label: o.label }))
  }

  return (
    <div className="orch-sug-block">
      <div className="sug-title">
        <Sparkles size={15} /> <b>{t('suggestions.orchTitle')}</b>
        <span>{t('suggestions.orchDesc')}</span>
      </div>
      <div className="orch-sug-grid">
        {items.map((o) => {
          const exists = draft.orchestrators.some((p) => sameProfile(p, o))
          return (
            <div className="orch-sug-card" key={o.id}>
              <div className="orch-sug-head">
                <span className="meta-pill accent">{o.tier_label}</span>
                <b>{o.label}</b>
                <span>
                  {o.provider} · {o.model}
                  {o.effort ? ` · ${o.effort}` : ''}
                </span>
              </div>
              <div className="sug-badges">
                <span className="meta-pill price" title={formatTokenPriceDetail(o.price, o.blended_price)}>
                  {formatTokenPrice(o.price)}
                </span>
                {o.benchmark_avg != null && (
                  <span className="meta-pill accent" title={formatBenchmarkDetail(o.benchmark_avg)}>
                    {t('suggestions.benchChip', { score: Math.round(o.benchmark_avg) })}
                  </span>
                )}
              </div>
              {o.reason && <em className="sug-reason">{o.reason}</em>}
              <button className="btn" disabled={exists} onClick={() => addOrch(o)}>
                <Plus size={14} /> {exists ? t('suggestions.alreadyAdded') : t('suggestions.useAsOrch')}
              </button>
            </div>
          )
        })}
      </div>
    </div>
  )
}

/** Bloco "Sugestões" da aba de executores. Aplicar só ADICIONA ao rascunho; salvar é o botão da tela. */
export function ExecutorSuggestions({ draft, onApply }: { draft: Settings; onApply: (patch: Partial<Settings>) => void }) {
  const t = useT()
  const { data, error } = useSuggestions(draft)

  if (error && !data) return null
  if (!data) return null
  const empty = draft.executors.length === 0
  const missingOf = (pkg: SuggestionPackage) => pkg.profiles.filter((s) => !draft.executors.some((p) => sameProfile(p, s))).length

  const apply = (pkg: SuggestionPackage) => {
    const executors: Profile[] = [...draft.executors]
    let added = 0
    for (const s of pkg.profiles) {
      if (executors.some((p) => sameProfile(p, s))) continue
      if (!draft.providers.some((p) => p.id === s.provider && p.enabled)) continue
      // Sem id (o backend gera por IA + modelo + effort) e sem nome do agente: o rótulo é do usuário.
      executors.push({ id: '', provider: s.provider, model: s.model, label: '', description: '', strengths: null, avoid_for: null, cost_tier: null, effort: s.effort })
      added++
    }
    onApply({ executors })
    notify(added ? t('suggestions.execAdded', { count: added, name: pkg.name }) : t('suggestions.nothingToAdd'))
  }

  return (
    <div className={`sug-block${empty ? ' sug-hero' : ''}`}>
      <div className="sug-title">
        <Sparkles size={15} /> <b>{t('suggestions.title')}</b>
        <span>{empty ? t('suggestions.execDescEmpty') : t('suggestions.execDesc')}</span>
      </div>
      <div className="sug-grid">
        {data.packages.map((pkg) => (
          <Card key={pkg.id} pkg={pkg} missing={missingOf(pkg)} onApply={() => apply(pkg)} />
        ))}
      </div>
      {!empty && data.current && (
        <div className="sug-current">
          <Gauge size={14} /> {t('suggestions.currentSetupPrefix')} <b>{data.current.similar_name}</b>{' '}
          {t('suggestions.currentSetupMetrics', {
            eff: Math.round(data.current.efficiency_index),
            cost: data.current.cost.toFixed(1),
            quality: data.current.quality.toFixed(1),
          })}
          {data.current.benchmark_avg != null && t('suggestions.currentSetupDemands', { score: Math.round(data.current.benchmark_avg) })}
          {data.current.avg_blended_usd != null && ` · ~${formatUsdRate(data.current.avg_blended_usd)}/1M tok`}
        </div>
      )}
      <div className="sug-footnote">{data.methodology || t('suggestions.footnoteDefault')}</div>
    </div>
  )
}
