# Licenciamento Comercial e Atualizações

> **Versão de referência:** v0.9.1+  
> **Status:** implementado e **desligado por padrão** (base aberta)

> ### ⚠️ Leia primeiro: a API remota está desligada
>
> `geppetto_app/features.py` define `REMOTE_API_ENABLED = False` (constante no código, sem variável de ambiente nem
> chave em `app.json`). **Tudo o que este documento descreve sobre licença, updates pela API e revalidação só vale
> com `True`.** Com `False`:
>
> - **Licença:** o app abre sem licença e tudo conta como licenciado (`licensing.OpenLicense`). `GET /api/license`
>   devolve o formato de sempre com `valid: true`, `status: "active"`, `plan: "open"` e `required: false`. `PUT`,
>   `DELETE` e `POST /api/license/refresh` devolvem o mesmo estado, sem rede. O `license.json` que já existir não é
>   lido, alterado nem apagado. A interface não mostra `LicenseGate`, aviso de dias offline nem a aba Licença.
> - **Updates:** só o caminho do GitHub da §5 (`verified: false`, link fixo): sem instalação dentro do app (§5.1) e
>   sem atualização obrigatória.
> - **Relatório de problema** (`docs/bug-reports-api.md`): a interface não oferece o envio,
>   `POST /api/bugreport/{id}/send` responde `403` com `{"detail": {"code": "reports_disabled", "message"}}`, o reenvio
>   não roda e a fila local fica no disco.
> - **Garantia de rede:** `licensing.api_base()`, por onde passa todo acesso à API, levanta `remote_api_disabled`.
>
> Com `True`, `GET /api/license` traz `required: true` e o resto é o descrito abaixo. Testes: `tests/test_open_mode.py`
> (desligado) e, com a fixture `remote_api_enabled`, os testes de licença, update e relatório (ligado).

---

## 1. Arquitetura de Licenciamento Comercial

O Geppetto adota um modelo de **licenciamento comercial offline-first com revalidação semanal**. O aplicativo valida as licenças localmente na máquina do usuário através de criptografia assimétrica de curva elíptica (**Ed25519**), com **revalidação online obrigatória a cada 7 dias** (ver §4.1); entre revalidações, a operação diária funciona offline.

```
┌────────────────────────────────────────────────────────────────────────┐
│                        Fluxo de Ativação do Cliente                    │
│                                                                        │
│   1. App gera Machine ID único local:                                  │
│      mid: GEP-XXXX-XXXX-XXXX-XXXX                                      │
│                                                                        │
│   2. Usuário acessa o Portal Lens Tech (Web)                           │
│      Cola o Machine ID + Adquire plano Pro/Trial                       │
│                                                                        │
│   3. Portal emite token assinado com chave privada:                    │
│      GEP1.<payload_b64url>.<assinatura_ed25519>                        │
│                                                                        │
│   4. Usuário cola o token no LicenseGate do Geppetto                   │
│      Validação local offline com LICENSE_KEYS (pública)                │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Assinatura Ed25519: Dois Chaveiros Segregados

Para garantir segurança criptográfica absoluta, o backend do Geppetto (`geppetto_app/licensing.py`) opera com **dois chaveiros estritamente separados e não intercambiáveis**:

| Chaveiro | Prefixo de Domínio | Finalidade Exclusiva | Formato |
|---|---|---|---|
| **`LICENSE_KEYS`** | `GEP1` | Validação de tokens de licença colados pelo usuário ou salvos em disco (`license.json`). | `GEP1.<payload>.<sig>` |
| **`RESPONSE_KEYS`** | `GEPR1` | Validação de respostas HTTP assinadas devolvidas pela API de checagem online (`/v1/licenses/{lid}/status`). | `{"payload": ..., "kid": ..., "sig": ...}` com prefixo `GEPR1.` |

### Regra de Ouro da Segregação
A chave que assina as respostas da API remota **nunca é aceita para emitir uma licença**, e vice-versa. Mesmo que um atacante consiga simular o servidor de status com as credenciais da API, ele é matematicamente incapaz de forjar um token de licença `GEP1` válido.

---

## 3. Identificador de Máquina (`Machine ID`)

O Geppetto calcula um identificador de hardware estável no formato canônico:
```
GEP-XXXX-XXXX-XXXX-XXXX
```
- **Privacidade por Design:** O identificador é um hash SHA256 derivado de múltiplos atributos do sistema (como UUID da placa-mãe, MAC address primário e identificadores de processador).
- **Sem Dados Pessoais:** Nenhum dado bruto de hardware ou identificador serial do computador trafega na rede ou sai da máquina do usuário. Apenas a representação formatada em blocos alfanuméricos é utilizada no portal de ativação.

---

## 4. O `LicenseGate` e Suspensão Automática (`suspend_for_license`)

Na inicialização do aplicativo (`Geppetto.app` ou `Geppetto.exe`), o backend executa uma verificação prévia obrigatória:

1. **Bloqueio de Inicialização:**
   Se nenhuma licença válida estiver gravada em `~/.geppetto/license.json`, ou se a licença estiver expirada, revogada ou com o dispositivo liberado (`released`), o aplicativo entra no modo `LicenseGate`:
   - A interface exibe exclusivamente a tela isolada de ativação (`LicenseGate.tsx`, utilizando `LicensePanel.tsx` com rótulo `"Dispositivo liberado"` para `released`).
   - O backend **recusa a inicialização ou restauração de qualquer terminal** (PTY POSIX ou ConPTY) e bloqueia o Remote Control (`RC`).
   - Requisições às rotas de terminais ou despacho MCP devolvem imediatamente código HTTP `403 Forbidden`.
2. **Rotas Liberadas:**
   Apenas as rotas necessárias para gerenciar a licença (`/api/license`, `/api/license/activate`, `/api/license/load`) e ler as configurações permanecem acessíveis com o `ui_token`.
3. **Revalidação Contínua e Suspensão em Tempo Real (`suspend_for_license`):**
   Durante a execução normal, `revalidate_forever()` executa **short-polling a cada 30 segundos** (`RECHECK_INTERVAL = 30`, `RECHECK_POLL = 30`):
   - **Telemetria Horária:** Os campos de telemetria (`v`, `platform`, `uptime_s`) são enviados apenas na primeira checagem e a cada `TELEMETRY_INTERVAL = 3600` (1 hora); nos pings intermediários de 30 s, envia-se apenas `mid`.
   - **Status Remotos (`REMOTE_STATUSES`):** Suporta `"active"`, `"revoked"`, `"expired"` e `"released"` (dispositivo liberado no portal). Ao instalar um novo token (`install()`), um status remoto `"released"` anterior é limpo se o novo token tiver `iat` maior (reativação no portal), enquanto `"revoked"` permanece preservado.
   - **Corte Exato no `exp` Local:** `revalidate_forever()` dispara `on_change` tanto em mudança remota quanto em expiração local ou rollback de relógio (`(valid, status, exp)`), ajustando o `sleep` para acordar no instante exato de `exp` (com margem de 0,5 s) quando a expiração ocorrer dentro da janela de `poll`.
   - **Suspensão Imediata (`suspend_for_license`):** Quando a licença se torna inativa e há CLIs em execução, todos os processos dos agentes são encerrados, o método emite aviso na UI (`self.notice`) e notificação nativa urgente do sistema operacional (`notify.show(..., urgent=True)`), e a interface retorna imediatamente ao `LicenseGate` até nova ativação.

---

## 4.1 Revalidação Online Obrigatória a Cada 7 Dias

O modelo deixou de ser offline indefinido: a licença exige contato online assinado ao menos a cada **7 dias** (`MAX_OFFLINE_SECONDS = 7 * 86400`, sem override por env/config).

- **Fonte do estado remoto:** só o envelope `GEPR1` assinado (`RESPONSE_KEYS`). O envelope bruto (`payload`, `kid`, `sig`) é persistido em `license.json` como `remote_envelope` e **reverificado a cada carga**; campos soltos de status em disco não têm autoridade. O `iat` do envelope é o `last_online_at`.
- **Estado `revalidation_required`:** se `agora - last_online_at > 7 dias` (ou não há envelope válido), a licença fica inativa com `error.code = "revalidation_required"`. O bloqueio reaproveita `suspend_for_license` (CLIs encerrados, notificação, volta ao `LicenseGate`) e **libera sozinho** assim que o polling de 30 s recebe um envelope `active` da API.
- **Recuo offline e log só na transição (`refresh`/`next_delay`):** online o polling segue em **30 s** (`RECHECK_POLL`). Com falhas `Unreachable` consecutivas o intervalo do loop dobra: 30 → 60 → 120 → 240 → máximo de **300 s** (`RECHECK_BACKOFF_MAX`), e volta a 30 s na primeira resposta válida. Não há recuo se a licença local já está bloqueada (`valid` falso, ex. `revalidation_required`), para liberar rápido quando a API voltar; e o recuo nunca passa de `exp`/`revalidate_by` (vale o mínimo). O log é deduplicado: uma linha INFO quando a API fica inalcançável, nenhuma nas falhas repetidas do mesmo tipo, e `status da licença restabelecido após N falhas` na volta; respostas rejeitadas (`LicenseError`, `lid_mismatch`, `bad_response`) logam só na primeira ocorrência ou quando o `code` muda.
- **Campos novos em `status()`:** `last_online_at`, `revalidate_by` (`last_online_at + 7 dias`) e `offline_days_left` (arredondado para cima; 0 = vencido). `LicensePanel.tsx` os exibe.
- **Ativação:** `activate` faz `refresh(force=True)` para obter já o primeiro envelope.
- **Limites conhecidos:** restaurar uma cópia antiga de envelope `active` vale até 7 dias após o `iat` dela; o vínculo `mid` do envelope depende de a API ecoar `mid` na resposta.
- Testes: `tests/test_license_revalidation.py`, `tests/test_licensing.py`.

---

## 5. Atualizações Assinadas (`/v1/updates/latest`)

O Geppetto Desktop consulta atualizações de versão de forma segura:

- **Endpoint Oficial:** `https://api.lenstech.com.br/v1/updates/latest`.
- **Validação de Assinatura:** O payload de atualização retornado pela API inclui a versão mais recente, notas de lançamento, URLs de download dos instaladores e o hash SHA256 do instalador, tudo assinado via envelope `GEPR1`.
- **Polling em Background (`UPDATE_POLL`):** `check_for_updates()` consulta atualizações a cada `10 * 60` segundos (10 minutos), grava o resultado em `manager.latest_update` e o expõe em `"update_available"` no `Manager.snapshot()`, permitindo que `ui/src/store.ts` restaure `updateAvailable` na inicialização ou reconexão WebSocket.
- **Allowlist do `download_url`:** o app só baixa/abre a URL do instalador se for `https`, porta 443, sem userinfo e de host na allowlist (`geppetto_app/update.py`); o SHA256 assinado continua obrigatório.
- **Notificação e Deduplicação:** As notificações são deduplicadas por `(version, verified, current_supported)`. Ao detectar uma nova versão, o backend envia o evento WebSocket `update_available`, exibe `manager.notice(...)` e dispara `notify.show(...)` nativo do sistema operacional (com `urgent=True` quando `current_supported is False`), enquanto `UpdateBanner.tsx` apresenta o aviso na interface.

### 5.0 Canal de atualização (`stable` / `beta`)

- **Configuração:** `general.update_channel` em `app.json` (`stable` padrão; `beta` opcional; valor desconhecido/ausente em `app.json` antigo vira `stable` via `normalize_update_channel`). **Não há seletor na UI** (removido: betas não são públicas); o `beta` só vale se gravado à mão em `app.json`, e o backend mantém padrão, migração e validação para uso futuro. Trocar de canal descarta o aviso antigo e dispara uma nova checagem na hora (`server.py::_recheck_updates`); se o canal mudar durante uma consulta em andamento, o resultado velho é descartado.
- **Consulta:** o app envia `channel=<canal>` para `/v1/updates/latest`. O payload `GEPR1` assinado **tem de ecoar o mesmo `channel`** (e `platform`); eco diferente é rejeitado (`_from_api`), então um envelope estável nunca é aceito como beta nem o contrário.
- **Canal estável ignora prerelease:** no canal `stable`, `_from_api` descarta qualquer versão com sufixo prerelease (`is_prerelease`), mesmo com envelope `GEPR1` assinado e canal ecoado certo, e `_from_github` faz o mesmo; assim um erro de publicação na API nunca oferece beta a quem está no estável. O canal `beta` continua oferecendo.
- **Sem downgrade:** só é oferecida versão maior que a atual (`is_newer`, onde `0.9.7-beta.1 < 0.9.7`). Quem saiu do beta para o estável só recebe update quando o estável superar a versão instalada.
- **Fallback GitHub:** estável usa `releases/latest` (que ignora prerelease); beta lista `releases?per_page=30` (sem drafts) e fica com a **maior versão entre beta e estável**, para o beta nunca ficar atrás do estável.
- **`GeppettoVersion` (macOS):** `CFBundleShortVersionString`/`CFBundleVersion` só aceitam `x.y.z` (`metadata.numeric_version`); a versão completa (`0.9.7-beta.1`) fica na chave `GeppettoVersion` do `Info.plist` (`geppetto.spec`). `self_update.bundle_version` lê `GeppettoVersion` e cai para `CFBundleShortVersionString` (apps antigos). `build.py::validate_app_bundle` exige `GeppettoVersion == metadata.version()` e as chaves Apple `== metadata.numeric_version()`. No Windows, `FileVersion` usa `x.y.z.0` e `ProductVersion` a versão completa.
- **UI:** versão beta mostra a etiqueta e o aviso `update.betaNotice` no `UpdateBanner`.
- **Publicação:** tag `vX.Y.Z-beta.N` = prerelease via "subir na beta", **só no repositório privado** (o job `public` pula tags com `-`; `docs/RELEASE.md`, "Versões beta / subir na beta"). Betas não chegam pela API nem pelo update in-app, de propósito; a defesa "estável ignora prerelease" e o canal `beta` ficam no código para uso futuro.

---

## 5.1 Update dentro do app (`geppetto_app/self_update.py`)

Em vez de abrir o link no navegador, o app baixa, verifica e instala a nova versão e se reabre sozinho. Sem as condições abaixo a UI cai no **link manual** de download (§5).

### Quando é possível (`install_capability` → `can_install_in_app` + `reason`)
`can_install_in_app` só é `true` com app congelado (PyInstaller), evento `update_available` com `verified: true` e plataforma suportada. Caso contrário `reason` explica (e `UpdateBanner` mostra a mensagem):

| `reason` | Significado |
|---|---|
| `dev_mode` | rodando do código-fonte (não congelado) |
| `unverified` | evento veio do fallback do GitHub, sem envelope `GEPR1` assinado |
| `platform` | nem macOS nem Windows |
| `unsupported_package` | `download_url` não termina em `.dmg` (macOS) / `.exe` (Windows), ou o executável não está num `.app` |
| `not_writable` | pasta do bundle/`.app` (macOS) ou da instalação (Windows) sem escrita, ou volume somente leitura |
| `translocated` | app aberto via Gatekeeper App Translocation (`/AppTranslocation/`): arraste para `/Applications` e reabra |

Sem update (`event` nulo) a capacidade é `(False, None)`: não há motivo a exibir. Se o update chega depois de a UI conectar, `check_for_updates` reemite `update_progress` (via `SelfUpdater.emit_state`) logo após o `update_available`, a UI chama `refreshUpdate()` ao recebê-lo e `resolveUpdateView` ignora um `install` ocioso sem `version` (valem os campos do `info`). Evita o banner "verificado" com "sem assinatura verificada".

### Cadeia de confiança
1. Envelope `GEPR1` assinado (Ed25519) → `verified: true` (§5, `update.validate_update`).
2. `sha256` assinado do pacote: o download é recusado (`checksum_mismatch`) se o hash não bater.
3. Download só de hosts permitidos: `https`, porta 443, sem userinfo, host na allowlist de `update.py` + CDNs dos releases do GitHub (`REDIRECT_CDN_HOSTS`) **apenas como saltos**; no máximo 5 redirecionamentos (`MAX_REDIRECTS`), cada salto revalidado (`bad_redirect`) e limite de 1 GiB (`too_large`).
4. **macOS:** monta o DMG somente leitura, copia o `.app` com `ditto` ao lado do bundle atual (mesmo volume → rename atômico) e confere **bundle id**, **versão mais nova** e `codesign --verify` (`prepare_macos`); falha → `bad_package`.
5. **Windows:** quando o `Geppetto.exe` atual tem Authenticode `Valid`, o instalador precisa ter assinatura `Valid` com o **mesmo Subject** (`verify_windows_installer`); app atual não assinado → vale só o SHA-256.

### Fluxo macOS
DMG baixado em `~/.geppetto/updates/<versão>/` (`.part` + rename) → `.app` preparado ao lado do bundle (`.Geppetto.app.update-*`) → `install` lança `geppetto-helper apply-update --pid N --staged P --target P` **numa sessão nova** (`start_new_session`, desanexado; o helper roda de dentro do bundle que ele renomeia, sem cópia do executável) → o app pede saída (`manager.request_exit` após `EXIT_DELAY`; sessões dos CLIs persistem em `workspaces.json` e são retomadas) → o helper espera o PID sair (até 120 s) → `rename(alvo → .old-<ts>)` + `rename(staged → alvo)` com **rollback** se o segundo falhar → grava `updates/last.json` (`{from,to,ok,error,at}`, antes de reabrir) → `open` do app → apaga `.old-*`. No boot seguinte `consume_last_result` emite um aviso (`Geppetto atualizado para vX` ou `A atualização … falhou (código)`), apaga `last.json` e limpa `updates/` e resíduos `.update-*`/`.old-*`.

### Fluxo Windows
Baixa `Geppetto-Setup-<v>.exe`, confere SHA-256 e Authenticode e executa `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /RELAUNCH=1 /LOG=…\install.log` **fora do Job Object do app** (`DETACHED_PROCESS | CREATE_BREAKAWAY_FROM_JOB`; o job do app tem `BREAKAWAY_OK`, os CLIs não; sem permissão de breakaway cai para só `DETACHED_PROCESS`). O Inno fecha o app (Restart Manager) e, com `/RELAUNCH=1`, o `[Run]` com `Check: ShouldRelaunch` reabre o `Geppetto.exe`.

### Rotas (token da UI; sem `licensed`, para o update obrigatório funcionar sem licença)
| Rota | Efeito |
|---|---|
| `GET /api/update` | `{available, install}` — `install` é o `InstallState` |
| `POST /api/update/download` (202) | inicia download+verificação; idempotente para a mesma versão; `409` com `reason`/`no_update` se não puder |
| `POST /api/update/cancel` | cancela e limpa; `409 installing` durante a instalação |
| `POST /api/update/install` (202) | corpo `{"confirm": true}`; só em `state: ready` (senão `409 not_ready`); lança o aplicador e o app sai |

`InstallState` (também no evento WS `update_progress` e em `update_available`): `state` (`idle|downloading|verifying|ready|installing|error`), `version`, `received`, `total`, `error: {code}|null`, `can_install_in_app`, `reason`, `running_agents` (a UI avisa que agentes ativos serão interrompidos).

### Códigos de erro (`ERROR_CODES`)
`network`, `too_large`, `bad_redirect`, `checksum_mismatch`, `bad_package`, `not_writable`, `apply_failed` (inclui aplicador que não conseguiu trocar/reverter), `cancelled`. Espelhados em `ui/src/types.ts` / `updateFlow.ts` e nas chaves `update.error.*`.

### Segurança e invariantes
- Só instala evento `verified` + SHA-256 igual; a limpeza apaga **somente dentro de** `~/.geppetto/updates` (`_is_inside`, sem seguir symlinks).
- O aplicador roda desanexado/fora do Job Object; nunca dentro da árvore do app que vai sair.
- Rollback: alvo intacto ou revertido em qualquer falha (`last.json` com `ok:false`).

### Por que sem Gatekeeper/SmartScreen nos updates
Arquivos baixados pelo próprio processo (via `httpx`) não recebem `com.apple.quarantine` (macOS) nem Mark-of-the-Web (Windows); só downloads de navegador recebem. Por isso o update in-app não dispara aviso do Gatekeeper/SmartScreen — a integridade vem da cadeia acima (`GEPR1` + SHA-256 + `codesign`/Authenticode). A **primeira instalação** (via navegador) continua dependendo de assinatura/notarização (`docs/ASSINATURA.md`).

### Testes
`tests/test_self_update.py`, `tests/test_update_channel.py`, `ui/tests/update-flow.test.cjs` e, só no macOS com `dist/Geppetto.app` gerado, `tests/test_self_update_packaged.py` (E2E real do `apply-update`, sucesso e rollback).

---

## 6. Documentação Relacionada de Segurança e Homologação

Para detalhes específicos sobre infraestrutura corporativa, compilação e assinatura, consulte os guias dedicados:

- **`docs/ASSINATURA.md`** (interno): Diretrizes para assinatura de código no Windows (Azure Trusted Signing, dlib NuGet `Microsoft.ArtifactSigning.Client`, tokens HSM com KSP/CSP e certificados de teste PFX).
- **`docs/LICENCIAMENTO-API.md`** (interno): Especificação completa dos contratos HTTP da API de licenciamento da Lens Tech (endpoints, nonces anti-replay, formato de erro e expiração).
- **`docs/EDR.md`** (interno): Análise de conformidade e boas práticas para evitar falsos positivos em softwares de segurança corporativa (SentinelOne, CrowdStrike, Microsoft Defender for Endpoint).
- **`docs/FALSO-POSITIVO.md`** (interno): Procedimentos formais para submissão e descarte de falsos positivos em laboratórios de antivírus.
- **`docs/RELEASE.md`** (interno): Checklist rigoroso de publicação, geração de instaladores (.dmg / .exe) e publicação de hashes SHA256.
