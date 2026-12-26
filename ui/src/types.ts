import type { ThemeId } from './components/office/themes/ids'

export type AgentStatus =
  | 'waiting'
  | 'queued'
  | 'starting'
  | 'running'
  | 'idle'
  | 'exited'
  | 'failed'
  | 'blocked'
  | 'killed'

export type Role = 'orchestrator' | 'executor' | 'session'

export interface AgentUsage {
  cost_usd?: number | null
  context_pct?: number | null
  tokens_in?: number | null
  tokens_out?: number | null
  context_size?: number | null
  model?: string | null
  lines_added?: number | null
  lines_removed?: number | null
  calls?: number | null
  updated_at?: number
}

export interface Agent {
  id: string
  workspace_id: string
  role: Role
  needs_user?: boolean
  attention_kind?: 'trust' | 'question' | ''
  question?: string
  denied?: { at?: number; tool?: string; detail?: string; source?: string }[]
  /** Id GERADO do perfil (IA + modelo + effort) no momento da abertura. */
  profile_id: string
  /** "Nome do agente" do perfil no momento da abertura ('' = o perfil não tem): sobrevive a mudanças de id e de rótulo. */
  profile_label?: string
  provider_id: string
  adapter: 'claude' | 'generic'
  model: string
  /** Claude/Codex: esforço explícito da sessão ('' = padrão do CLI/modelo). */
  effort?: string
  title: string
  name: string
  activity?: string
  hidden: boolean
  cwd: string
  prompt: string | null
  depends_on: string[]
  isolate: boolean
  /** Escolha do executor registrada pelo orquestrador no spawn. */
  task_type: string
  reason: string
  difficulty: string
  retry_of: string | null
  corrections: number
  status: AgentStatus
  result: string | null
  error: string | null
  branch: string | null
  exit_code: number | null
  turns: number
  attention: boolean
  /** Orquestrador Claude com Remote Control (claude.ai/code, app do Claude) ligado. */
  remote_control?: boolean
  session_id: string | null
  created_at: number
  started_at: number | null
  finished_at: number | null
  usage: AgentUsage
}

export interface Workspace {
  id: string
  name: string
  slug: string
  summary?: string
  cwd: string
  orchestrator_profile: string
  orchestrator_id: string | null
  orchestrator_label?: string
  orchestrator_provider?: string
  orchestrator_model?: string
  created_at: number
  open: boolean
  closed_at: number | null
}

export interface RateWindow {
  used_percentage?: number
  resets_at?: number
}

export interface QuotaWindow {
  key: string
  label: string
  used_percentage: number | null
  resets_at: number | null
  detail: string
  group?: string
  kind?: string
}

export interface QuotaGroupSummary {
  name: string
  weekly: { used_percentage: number | null; resets_at: number | null } | null
  '5h': { used_percentage: number | null; resets_at: number | null } | null
  resets_at: number | null
  description?: string
  models?: string[]
}

export interface QuotaSummaryEntry {
  group: string
  used_percentage: number | null
  resets_at: number | null
}

export interface ProviderQuota {
  windows: QuotaWindow[]
  groups?: QuotaGroupSummary[]
  summary?: { weekly?: QuotaSummaryEntry; '5h'?: QuotaSummaryEntry }
  updated_at: number | null
  checked_at: number
  refreshing: boolean
  error: string | null
  source: string
}

export interface ProviderUsage {
  agents: number
  active: number
  reporting: number
  cost_usd: number
  tokens_in: number
  tokens_out: number
}

export interface UsageSummary {
  rate_limits: {
    five_hour?: RateWindow
    seven_day?: RateWindow
    spend_limit?: RateWindow
    updated_at?: number
  }
  session_cost_usd: number
  today_cost_usd: number
  by_workspace: Record<string, number>
  by_provider: Record<string, ProviderUsage>
  active: number
  total_agents: number
  quota?: Record<string, ProviderQuota>
}

export interface Provider {
  id: string
  name: string
  command: string
  adapter: 'claude' | 'generic'
  models: string[]
  args: string[]
  model_args: string[]
  prompt_args: string[]
  mcp_args: string[]
  can_orchestrate?: boolean // derivado no backend (settings/varredura); não é editado
  dir_args: string[]
  models_cmd: string[]
  auto_args: string[]
  resume_args: string[]
  env: Record<string, string>
  enabled: boolean
}

export interface EffortSpec {
  mode: 'flag' | 'model_suffix' | 'none'
  label: string
  levels: string[]
  flag: string
  note: string
}

export interface Profile {
  /** GERADO pelo backend (IA + modelo + effort) a cada salvamento; '' em perfil novo. Nunca é digitado. */
  id: string
  provider: string
  model: string
  /** "Nome do agente" (opcional): o nome do personagem no Escritório 2D e no painel. */
  label: string
  description: string
  /** Executores: null = herda do catálogo; uma lista (mesmo vazia) é escolha do usuário. */
  strengths: string[] | null
  avoid_for: string[] | null
  cost_tier: number | null
  /** Claude: --effort; Codex: -c model_reasoning_effort; '' = padrão do CLI/modelo. */
  effort: string
}

/** Ficha do catálogo para uma IA + modelo (POST /api/catalog/resolve). */
export interface CatalogCard {
  cli: string
  cli_name: string
  model: string
  entry: string
  match: 'exact' | 'family' | 'generic'
  model_name: string
  level: string | null
  base_level?: string | null
  /** Claude: effort padrão do modelo; null nos demais CLIs. */
  default_effort: string | null
  effort_mode?: 'flag' | 'model_suffix' | 'none'
  effort_label?: string
  effort_levels?: string[]
  effort_note?: string
  strengths: string[]
  strengths_est: string[]
  avoid_for: string[]
  cost: number
  price: [number, number] | null
  blended_price?: number | null
  price_note?: string
  benchmark_avg?: number | null
  benchmarks?: {
    terminal?: number
    swe_pro?: number
    livebench?: number
  } | null
  orchestrator_fit?: 'ideal' | 'good' | 'avoid' | 'unknown'
  orchestrator_note?: string
  power: number
  speed: 'slow' | 'moderate' | 'fast' | 'fastest'
  context_k: number | null
  mcp: boolean | null
  shell: boolean | null
  turn_end: string
  usage: string
  summary: string
  note: string
  sources: string[]
  estimated: string[]
  short_id: string
}

export interface Settings {
  providers: Provider[]
  orchestrators: Profile[]
  executors: Profile[]
  /** Id antigo → id gerado, por papel. Mantido pelo app; o que a UI mandar de volta é ignorado. */
  id_aliases?: Record<string, Record<string, string>>
  general: {
    default_orchestrator: string
    permission_mode: string
    max_parallel: number
    idle_seconds: number
    auto_mode: boolean
    executor_close_mode: 'auto' | 'review' | 'timer'
    executor_close_after_seconds: number
    orchestrator_extra_instructions: string
    executor_extra_instructions: string
    language: string
    onboarding_done: boolean
    update_channel?: 'stable' | 'beta'
    notifications: boolean
    /** Palco: agentes ativos como personagens na lateral esquerda (opcional, desligado por padrão). */
    agent_stage?: boolean
    /** Tema do Palco ("office" | "cyberpunk" | "gym"); ausente/desconhecido = "office". */
    office_theme?: ThemeId
    trust_wait_seconds?: number
    executor_mcp_timeout_ms?: number
  }
}

export interface Detection {
  command: string
  installed: boolean
  path: string | null
  version: string
  models: string[]
}

export interface Detected {
  providers: Record<string, Detection>
  /** recommended_model/suggested_id: o executor que a varredura cria junto com a IA. */
  presets: (Provider & {
    detection: Detection
    recommended_model?: string
    suggested_id?: string
    cli?: string
    effort_spec?: EffortSpec
  })[]
  scanning: boolean
  updated_at?: number
}

export interface Notice {
  id: number
  level: 'info' | 'warning' | 'error'
  text: string
  /** Detalhes para "Enviar para os devs" (só em avisos de erro). */
  report?: { message: string; source: 'notice' | 'agent' | 'ui' | 'backend' | 'manual'; code?: string }
}

export type UpdateInstallStatus = 'idle' | 'downloading' | 'verifying' | 'ready' | 'installing' | 'error'

export type UpdateErrorCode =
  | 'network'
  | 'too_large'
  | 'bad_redirect'
  | 'checksum_mismatch'
  | 'bad_package'
  | 'not_writable'
  | 'apply_failed'
  | 'cancelled'

export type UpdateInAppReason =
  | 'dev_mode'
  | 'unverified'
  | 'platform'
  | 'unsupported_package'
  | 'not_writable'
  | 'translocated'

export interface UpdateInstallError {
  code: UpdateErrorCode
}

export interface UpdateInstallState {
  state: UpdateInstallStatus
  version: string | null
  received: number
  total: number | null
  error: UpdateInstallError | null
  can_install_in_app: boolean
  reason: UpdateInAppReason | null
  running_agents: number
}

/** Aviso de nova versão (evento `update_available`). `verified: false` = veio do GitHub, sem assinatura. */
export interface UpdateInfo {
  version: string
  url: string
  verified: boolean
  sha256?: string
  download_url?: string
  notes_url?: string
  released_at?: number | string
  min_supported?: string
  current_supported?: boolean
  can_install_in_app?: boolean
  reason?: UpdateInAppReason | null
}

export type LicenseStatus =
  | 'none'
  | 'active'
  | 'expired'
  | 'revoked'
  | 'released'
  | 'revalidation_required'
  | 'invalid'

/** `open` = base aberta (API remota desligada): sem licença, tudo liberado. */
export type LicensePlan = 'trial' | 'pro' | 'open'

export interface LicenseSummary {
  status: LicenseStatus
  plan: LicensePlan | null
  exp: number | null
  /** Só vem (como `false`) na base aberta; ausente = licença exigida. */
  required?: boolean
}

/** Resposta de `GET/PUT /api/license`. Timestamps em epoch segundos; quase tudo pode vir null. */
export interface License {
  machine_id: string | null
  machine_id_error?: { code: string; message: string } | null
  installed: boolean
  valid: boolean
  status: LicenseStatus
  plan: LicensePlan | null
  /** `false` = base aberta: a interface não mostra nada de licença nem o envio de relatórios. Ausente = exigida. */
  required?: boolean
  email: string | null
  lid: string | null
  seats: number | null
  ent: string[] | null
  iat: number | null
  nbf: number | null
  exp: number | null
  remote_status: string | null
  checked_at: number | null
  /** Último contato online válido (iat do envelope GEPR1 verificado), epoch s. */
  last_online_at?: number | null
  /** Limite para revalidar online (último contato + 7 dias), epoch s. */
  revalidate_by?: number | null
  /** Dias offline restantes (arredondado para cima; 0 = vencido). */
  offline_days_left?: number | null
  error: { code: string; message: string } | null
}

/** GET /api/executors/suggestions: pacotes de executores por custo-benefício. */
export interface SuggestedProfile {
  id: string
  provider: string
  model: string
  effort: string
  label: string
  strengths: string[]
  groups: string[]
  /** Motivo curto (pt-BR) de o perfil estar no pacote. */
  reason?: string
  price?: [number, number] | null
  blended_price?: number | null
  price_note?: string
  benchmark_avg?: number | null
  cost: number
  quality: number
  efficiency_index: number
}
export interface SuggestionPackage {
  id: 'economico' | 'equilibrado' | 'completo'
  name: string
  tagline: string
  profiles: SuggestedProfile[]
  /** Custo relativo 1–5, qualidade média (≈1–5,5), eficiência índice 0–100. */
  cost: number
  quality: number
  efficiency: number
  efficiency_index: number
  avg_blended_usd?: number | null
  avg_output_usd?: number | null
  benchmark_avg?: number | null
  /** Nome do pacote anterior idêntico (ex.: "Equilibrado"), ou null. */
  same_as: string | null
}
export interface SuggestedOrchestrator {
  tier: 'equilibrado' | 'arquitetura'
  tier_label: string
  id: string
  provider: string
  model: string
  effort: string
  label: string
  reason: string
  price?: [number, number] | null
  blended_price?: number | null
  benchmark_avg?: number | null
  quality: number
  cost: number
}
export interface Suggestions {
  packages: SuggestionPackage[]
  current: (Omit<SuggestionPackage, 'id' | 'name' | 'tagline' | 'same_as'> & { similar_to: string; similar_name: string }) | null
  candidates: number
  methodology?: string
  orchestrators?: SuggestedOrchestrator[]
}
