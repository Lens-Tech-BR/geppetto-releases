/**
 * CONTRATO DOS TEMAS DO ESCRITÓRIO (Palco)
 * =========================================
 *
 * Um tema é um objeto `OfficeTheme`, definido em UM arquivo próprio desta pasta (`office.ts`,
 * `cyberpunk.ts`, `gym.ts`…) e registrado em `index.ts` (+ o id em `ids.ts` e em `OFFICE_THEMES` de
 * `geppetto_app/settings.py`). O tema muda SÓ o cenário: paleta, iluminação, rótulos, móveis, onde
 * cada coisa fica e como se desenha. NADA de lógica de estado mora no tema.
 *
 * O que é COMUM (não reimplemente no tema)
 * ----------------------------------------
 * - `world.ts`: store → salas. Uma sala por sessão em andamento (workspace aberto + CLI do orquestrador
 *   vivo); sessão encerrada/do histórico NÃO aparece (nada de sala apagada nem de jardim). O prédio
 *   encolhe quando a sala sai. Sem sessões, só a faixa de áreas comuns + a mensagem `labels.empty`.
 * - `simulation.ts`: chegada pela porta, ida até a estação, entrega (📦) ao orquestrador, pausa, saída,
 *   luz apagada pelo orquestrador. Usa apenas os PONTOS e as POSES que o tema declara em `layout`.
 * - `building.ts`: compõe o Canvas — fundo estático em cache (UMA vez por snapshot + tema), cena
 *   dinâmica por quadro, personagens (sprite Habblaud) e as marcas de estado: alerta (mão levantada +
 *   ícone), chuva (falhou), caixa (entrega) e balão "…" (ação negada). Os temas só trocam as CORES
 *   dessas marcas (`palette`), não o mapeamento de estado.
 *
 * O que o tema PRECISA fornecer (tudo em `OfficeTheme`)
 * ------------------------------------------------------
 * 1. Identidade: `id` (um de `ThemeId`), `name` (aparece nos seletores) e `description`.
 * 2. `labels`: título do prédio, aria-label do canvas, mensagem de "nenhuma sessão", os NOMES das
 *    quatro áreas comuns (`areas.lobby`, `areas.breakRoom` — a "cozinha" do escritório, que na academia
 *    pode ser a área de hidratação —, `areas.lounge`, `areas.restrooms` — banheiros/vestiário) e o
 *    texto de cada atividade (`activity`, mostrado em tooltip e no diretório do modal).
 * 3. `palette`: fundo atrás do prédio (`backdrop`, também o "céu"), tinta dos textos (`ink`, `caption`) e
 *    as cores das marcas de estado (`bubble*`, `rain*`).
 * 4. `lighting`: ciclo do dia pelo relógio local (`clock`) ou hora fixa (`fixed`, p.ex. noite eterna no
 *    cyberpunk), mais um `tint` multiplicativo opcional (neon, luz fria de academia).
 * 5. `layout` (PURO: números e funções, sem Canvas, sem arte): largura do prédio, altura da faixa de
 *    áreas comuns, altura de cada sala em função do nº de estações, a âncora de cada ESTAÇÃO, a PORTA, o
 *    INTERRUPTOR da luz, os pontos de PAUSA e as POSES. Tudo em px do prédio. A simulação leva
 *    o personagem a esses pontos; portanto o desenho tem de combinar com eles (a mesa/aparelho precisa
 *    estar sob `station`, a porta sobre `door`, o café/bebedouro ao lado de um `breaks`…).
 * 6. Desenho (`draw*`, Canvas 2D, pixel art procedural ORIGINAL com os helpers do vendor Habblaud —
 *    `art.drawFloor`, `art.drawWallFace`, `art.furnitureSprites`, `PixelBuf` — ou Canvas próprio; sem
 *    imagem externa nem asset de terceiros):
 *    - `drawCommon`  : faixa de áreas comuns (0 ≤ y < `layout.commonHeight`): lobby, pausa, lounge,
 *                      banheiros/vestiário, com os nomes de `labels.areas`. Estático.
 *    - `drawRoom`    : casca de UMA sala de sessão (chão, paredes, corredor da porta, decoração, nome da
 *                      sala `room.room.name`). Estático. NÃO desenha as estações.
 *    - `drawStation` : UMA estação de trabalho (mesa + computador / esteira / terminal neon…), chamada
 *                      uma vez por residente presente, DEPOIS de `drawRoom`. Estático. O orquestrador
 *                      (`resident.principal`) deve ser distinguível (p.ex. a barra de destaque).
 *    - `drawCommonLive` / `drawRoomLive` (opcionais): partes que mudam por quadro (título com relógio,
 *                      interruptor aceso/apagado, letreiro piscando). Desenhadas por cima do fundo e
 *                      ANTES do multiplicador de luz e dos personagens.
 * 7. Opcional: `dress` (retoca a aparência do personagem, p.ex. fone no cyberpunk, tiara na academia).
 *
 * Regras de desenho
 * -----------------
 * - Os `draw*` estáticos rodam UMA vez por (snapshot, tema) e vão para um canvas em cache: podem ser
 *   caros, mas devem ser determinísticos (use `scene.seed` / `hash32`, nunca `Math.random()` ou `Date`).
 * - Os `draw*Live` rodam a ~24 FPS: só `fillRect`/`fillText`/`drawImage` de sprites já prontos.
 * - Cores/estilo próprios do tema; mas a faixa de áreas comuns tem de caber em
 *   `layout.width × layout.commonHeight` e uma sala em `layout.width × room.h`.
 * - Posições relativas ao topo da sala (`roomY`) e à altura (`roomH`): as salas se empilham e crescem.
 * - Nenhuma dependência npm nova. Sem rede, sem áudio, sem imagens externas.
 * - `layout.station(i, …)` deve devolver pontos distintos e dentro de `[roomY, roomY + roomH)` para
 *   qualquer `i` (a sala cresce com `roomHeight`); o índice 0 é sempre o orquestrador.
 * - `layout.door` fica na borda da sala acessível por corredor livre: a simulação anda sempre por um
 *   "corredor" horizontal abaixo das estações (`aisleBelow` px abaixo do ponto mais baixo da rota,
 *   limitado ao `y` da porta), então não deixe móveis nesse corredor.
 */
import type { Appearance, Dir, HeldItem, Pose } from '../../../vendor/habblaud/client/src/art/api'
import type { Ambient } from '../../../vendor/habblaud/client/src/world/render/daylight'
import type { Activity, Building, Floor, Point, Resident } from '../world'
import type { ThemeId } from './ids'

export type { ThemeId }

export type Rgb = readonly [number, number, number]

/** Textos do tema (todos em português, curtos: aparecem em canvas pequeno). */
export interface ThemeLabels {
  /** Título do prédio desenhado pelo tema em `drawCommonLive`, p.ex. "GEPPETTO · ESCRITÓRIO". */
  title: string
  /** aria-label do canvas (descreve o cenário para leitores de tela). */
  aria: string
  /** Mostrado, discreto, sobre o lobby quando não há nenhuma sessão em andamento. */
  empty: string
  /** Nomes das áreas comuns. Mesmas 4 áreas em todo tema; o desenho é livre. */
  areas: {
    lobby: string
    /** "Cozinha" do escritório; na academia, p.ex., a área de hidratação. */
    breakRoom: string
    lounge: string
    /** Banheiros / vestiário. */
    restrooms: string
  }
  /** Texto de cada atividade (tooltip do personagem e diretório do modal). */
  activity: Record<Activity, string>
}

export interface ThemePalette {
  /** Fundo atrás do prédio (CSS). Também é o "céu": aparece nas margens e rodapé do canvas. */
  backdrop: string
  /** Tinta de textos sobre o cenário claro/escuro (títulos, nomes de sala, rótulos de área). */
  ink: string
  /** Tinta de legendas sobre o `backdrop`. */
  caption: string
  /** Balão "ação negada" (fundo e texto). */
  bubble: string
  bubbleText: string
  /** Marca de falha (nuvem e gotas de chuva sobre o personagem). */
  rainCloud: string
  rainDrop: string
}

export interface ThemeLighting {
  /** `clock`: ciclo dia/noite pelo relógio local. `fixed`: sempre a hora `fixedHour` (0–24). */
  mode: 'clock' | 'fixed'
  fixedHour?: number
  /** Multiplicado sobre a luz interior (neutro = [255,255,255]): neon, luz fria, tom quente. */
  tint?: Rgb
}

/** Pose do personagem numa atividade. */
export interface PoseSpec { pose: Pose; dir: Dir; held?: HeldItem }
/** Poses por estado. A SIMULAÇÃO decide quando; o tema só escolhe a pose (sentado digitando × correndo). */
export interface ThemePoses {
  /** Atividade `type` (running/starting): digitando no escritório; correndo na esteira na academia. */
  work: PoseSpec
  /** `attention`: mão levantada. */
  attention: PoseSpec
  /** `coffee` (idle): café no escritório, água na academia. Alterna com `restChat`. */
  rest: PoseSpec
  restChat: Pose
  /** `wait`: aguardando. */
  idle: PoseSpec
  /** Entregando o resultado ao orquestrador (leva a caixa). */
  deliver: PoseSpec
  /** Orquestrador apagando a luz ao fechar a sessão. */
  lights: PoseSpec
}

/** Geometria e comportamento do tema. PURO: sem Canvas, sem arte (testável em Node). Unidade: px do prédio. */
export interface ThemeLayout {
  /** Largura do prédio (todas as salas e a faixa de áreas comuns têm esta largura). */
  width: number
  /** Altura da faixa de áreas comuns no topo (lobby, pausa, lounge, banheiros). */
  commonHeight: number
  /** Espaço entre salas e abaixo da última. */
  roomGap: number
  bottomPad: number
  /** Altura de uma sala com `stations` estações presentes (cresce com a população; sem teto). */
  roomHeight(stations: number): number
  /** Âncora (pés) do personagem na estação `index` (0 = orquestrador) da sala em `roomY`, altura `roomH`. */
  station(index: number, roomY: number, roomH: number): Point
  /** Entrada e saída da sala (elevador, catraca, portal…). */
  door(roomY: number, roomH: number): Point
  /** Interruptor da luz da sala. */
  lights(roomY: number, roomH: number): Point
  /** Pontos de pausa (café, bebedouro…). Pelo menos um; cada agente escolhe `created_at % length`. */
  breaks(roomY: number, roomH: number): Point[]
  /** Onde o executor fica, em relação à estação do orquestrador, ao entregar o resultado. */
  deliveryOffset: Point
  /** Folga do corredor horizontal usado nas rotas, abaixo do ponto mais baixo (limitado ao y da porta). */
  aisleBelow: number
  poses: ThemePoses
}

// ---------------------------------------------------------------------------------------- cenas de desenho

export interface CommonScene {
  width: number
  /** Altura da faixa: `layout.commonHeight`. */
  height: number
}
/** Uma sala de sessão: o `Floor` calculado por `layoutBuilding` + dados de desenho. */
export interface RoomScene extends Floor {
  width: number
  /** `hash32(room.id)`: semente estável da sala para variar cores/decoração sem `Math.random()`. */
  seed: number
}
export interface StationScene extends Point {
  room: RoomScene
  resident: Resident
  /** 0 = orquestrador. */
  index: number
}
/** Quadro dinâmico, para `drawCommonLive` / `drawRoomLive`. */
export interface LiveFrame {
  building: Building
  /** ms de animação (não é o relógio de parede). */
  time: number
  reduced: boolean
  /** Luz do ciclo do tema (já considera `lighting`): `outside` serve para céu/janelas. */
  ambient: Ambient
  date: Date
}

export interface OfficeTheme {
  id: ThemeId
  /** Nome nos seletores: "Escritório", "Cyberpunk", "Academia". */
  name: string
  /** Frase curta para o seletor. */
  description: string
  labels: ThemeLabels
  palette: ThemePalette
  lighting: ThemeLighting
  layout: ThemeLayout
  /** Estático: faixa de áreas comuns. */
  drawCommon(ctx: CanvasRenderingContext2D, scene: CommonScene): void
  /** Estático: casca de uma sala de sessão (sem as estações). */
  drawRoom(ctx: CanvasRenderingContext2D, scene: RoomScene): void
  /** Estático: uma estação de trabalho. */
  drawStation(ctx: CanvasRenderingContext2D, scene: StationScene): void
  /** Por quadro: título/relógio e demais partes vivas das áreas comuns. */
  drawCommonLive?(ctx: CanvasRenderingContext2D, frame: LiveFrame): void
  /** Por quadro: partes vivas de uma sala. `lit` = sala com gente ou ainda se apagando. */
  drawRoomLive?(ctx: CanvasRenderingContext2D, scene: RoomScene, lit: boolean, frame: LiveFrame): void
  /** Retoca a aparência (acessórios/roupas). Resultado em cache por tema + residente. */
  dress?(base: Appearance, who: { id: string; principal: boolean }): Appearance
}
