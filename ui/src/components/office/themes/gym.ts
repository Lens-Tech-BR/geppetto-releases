/**
 * Tema "Academia" (academia de ginástica): cenário completo e original em pixel art procedural.
 * Contrato dos temas: ver `./types.ts`.
 *
 * Clima: academia moderna e clara, luz pelo relógio, piso de borracha grafite com detalhes
 * energéticos em laranja e verde-limão, espelhos na parede, catraca na recepção, bar de vitaminas,
 * área de alongamento com tatames, vestiários e estações que alternam entre esteira, bicicleta
 * ergométrica e banco com halteres.
 */
import * as art from '../../../vendor/habblaud/client/src/art'
import type { Appearance, FurnitureKind, Sprite } from '../../../vendor/habblaud/client/src/art/api'
import type { LiveFrame, OfficeTheme, RoomScene, StationScene, ThemeLayout } from './types'

const C = {
  graphite: '#262c34',
  graphiteDark: '#1b2026',
  graphiteMid: '#343b46',
  graphiteLight: '#495260',
  orange: '#f97316',
  orangeBright: '#fb923c',
  lime: '#a3e635',
  limeDark: '#65a30d',
  cyan: '#38bdf8',
  chrome: '#cbd5e1',
  chromeDark: '#64748b',
  wallBase: '#e4e9ef',
  mirrorBg: '#bfd8ea',
  mirrorHi: '#e6f4fc',
  mirrorFrame: '#7c8b99',
} as const

/** Geometria pura da Academia (testável em Node sem DOM). */
export const GYM_LAYOUT: ThemeLayout = {
  width: 480,
  commonHeight: 160,
  roomGap: 8,
  bottomPad: 12,
  roomHeight: stations => Math.max(152, 64 + Math.ceil(Math.max(1, stations) / 5) * 64),
  station: (index, roomY) => ({ x: 140 + (index % 5) * 66, y: roomY + 78 + Math.floor(index / 5) * 64 }),
  door: (roomY, roomH) => ({ x: 48, y: roomY + roomH - 22 }),
  lights: (roomY, roomH) => ({ x: 106, y: roomY + roomH - 25 }),
  breaks: (roomY, roomH) => [0, 1, 2].map(k => ({ x: 74, y: roomY + roomH - 22 - k * 18 })),
  deliveryOffset: { x: 24, y: 0 },
  aisleBelow: 20,
  poses: {
    work: { pose: 'run', dir: 'up' },
    attention: { pose: 'raise_hand', dir: 'down' },
    rest: { pose: 'drink', dir: 'down', held: 'water' },
    restChat: 'talk',
    idle: { pose: 'stretch', dir: 'down' },
    deliver: { pose: 'cheer', dir: 'left' },
    lights: { pose: 'use', dir: 'up' },
  },
}

function sprite(ctx: CanvasRenderingContext2D, s: Sprite, x: number, y: number) {
  ctx.drawImage(s.canvas, Math.round(x - s.ax), Math.round(y - s.ay))
}

function furniture(ctx: CanvasRenderingContext2D, kind: FurnitureKind, x: number, y: number, variant?: string, state = 0) {
  const s = art.furnitureSprites(kind, variant, state)
  sprite(ctx, s.base, x, y)
  if (s.front) sprite(ctx, s.front, x, y)
}

/** Piso de borracha emborrachado determinístico (placas 16x16 grafite com granulado sutil). */
function drawRubberFloor(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, seed: number) {
  ctx.fillStyle = '#2e343d'
  ctx.fillRect(x, y, w, h)
  const tile = 16
  for (let ty = 0; ty * tile < h; ty++) {
    for (let tx = 0; tx * tile < w; tx++) {
      const px = x + tx * tile
      const py = y + ty * tile
      const tw = Math.min(tile, x + w - px)
      const th = Math.min(tile, y + h - py)
      const odd = (tx + ty) & 1
      ctx.fillStyle = odd ? '#333a44' : '#2c323b'
      ctx.fillRect(px, py, tw, th)
      // Rejunte sutil entre placas de borracha
      ctx.fillStyle = '#232830'
      ctx.fillRect(px, py, tw, 1)
      ctx.fillRect(px, py, 1, th)
      // Granulado determinístico da borracha
      const h0 = art.hash32(`${seed}:${tx}:${ty}`)
      ctx.fillStyle = (h0 & 1) ? '#444d59' : '#3d4550'
      if (tw > 6 && th > 6) ctx.fillRect(px + 2 + (h0 % 9), py + 2 + ((h0 >>> 4) % 9), 1, 1)
      if (tw > 10 && th > 10) {
        ctx.fillStyle = (h0 & 2) ? '#4f5a38' : '#4e3f35'
        ctx.fillRect(px + 3 + ((h0 >>> 8) % 10), py + 3 + ((h0 >>> 12) % 10), 1, 1)
      }
    }
  }
}

/** Espelho de academia na parede norte com moldura metálica e reflexo diagonal. */
function drawWallMirror(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number) {
  ctx.fillStyle = C.mirrorFrame
  ctx.fillRect(x, y, w, h)
  ctx.fillStyle = C.mirrorBg
  ctx.fillRect(x + 1, y + 1, w - 2, h - 2)
  ctx.fillStyle = C.mirrorHi
  for (let i = 3; i < w - 5; i += 14) {
    ctx.fillRect(x + i, y + 2, 2, h - 4)
    ctx.fillRect(x + i + 2, y + 2, 1, Math.max(2, h - 8))
  }
  ctx.fillStyle = '#9bb8ce'
  ctx.fillRect(x + 1, y + h - 2, w - 2, 1)
}

/** Catraca de academia em pixel art (base inox, visor LED e braços giratórios). */
function drawTurnstile(ctx: CanvasRenderingContext2D, x: number, y: number) {
  // Sombra de contato
  ctx.fillStyle = 'rgba(0,0,0,0.22)'
  ctx.fillRect(x - 12, y + 2, 24, 4)
  // Corpo principal
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 11, y - 14, 22, 16)
  ctx.fillStyle = C.chromeDark
  ctx.fillRect(x - 10, y - 13, 20, 14)
  ctx.fillStyle = C.chrome
  ctx.fillRect(x - 10, y - 14, 20, 3)
  // Faixa laranja lateral
  ctx.fillStyle = C.orange
  ctx.fillRect(x - 9, y - 9, 3, 8)
  ctx.fillRect(x + 6, y - 9, 3, 8)
  // Braços da catraca
  ctx.fillStyle = '#e2e8f0'
  ctx.fillRect(x - 4, y - 7, 8, 2)
  ctx.fillRect(x - 1, y - 10, 2, 7)
  // Visor superior
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 4, y - 15, 8, 3)
}

/** Balcão do bar de vitaminas com liquidificador, copos e frutas. */
function drawVitaminBar(ctx: CanvasRenderingContext2D, x: number, y: number) {
  // Balcão
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 24, y - 12, 48, 14)
  ctx.fillStyle = '#f1f5f9'
  ctx.fillRect(x - 23, y - 13, 46, 4)
  ctx.fillStyle = C.orange
  ctx.fillRect(x - 23, y - 9, 46, 3)
  ctx.fillStyle = C.graphiteMid
  ctx.fillRect(x - 23, y - 6, 46, 7)
  // Liquidificador com vitamina verde
  ctx.fillStyle = C.chromeDark
  ctx.fillRect(x - 16, y - 17, 6, 4)
  ctx.fillStyle = C.lime
  ctx.fillRect(x - 15, y - 22, 4, 5)
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 15, y - 23, 4, 1)
  // Garrafinhas / shakes coloridos
  ctx.fillStyle = C.orangeBright
  ctx.fillRect(x - 2, y - 18, 3, 5)
  ctx.fillStyle = '#ec4899'
  ctx.fillRect(x + 3, y - 18, 3, 5)
  ctx.fillStyle = C.cyan
  ctx.fillRect(x + 8, y - 17, 3, 4)
  // Tigela de frutas
  ctx.fillStyle = C.chrome
  ctx.fillRect(x + 14, y - 15, 7, 2)
  ctx.fillStyle = '#ef4444'
  ctx.fillRect(x + 15, y - 17, 2, 2)
  ctx.fillStyle = '#eab308'
  ctx.fillRect(x + 18, y - 17, 2, 2)
}

/** Tatame de alongamento + colchonetes + kettlebells + bola de pilates. */
function drawStretchingArea(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number) {
  // Base de tatames coloridos (EVA)
  const pad = 6
  const mw = w - pad * 2
  const mh = h - pad * 2
  const mx = x + pad
  const my = y + pad
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(mx - 1, my - 1, mw + 2, mh + 2)
  const halfW = Math.floor(mw / 2)
  const halfH = Math.floor(mh / 2)
  ctx.fillStyle = '#4d7c0f'
  ctx.fillRect(mx, my, halfW, halfH)
  ctx.fillStyle = '#3f6212'
  ctx.fillRect(mx + halfW, my, mw - halfW, halfH)
  ctx.fillStyle = '#365314'
  ctx.fillRect(mx, my + halfH, halfW, mh - halfH)
  ctx.fillStyle = '#4d7c0f'
  ctx.fillRect(mx + halfW, my + halfH, mw - halfW, mh - halfH)
  // Colchonete laranja enrolado/aberto
  ctx.fillStyle = C.orange
  ctx.fillRect(mx + 8, my + 8, 28, 12)
  ctx.fillStyle = C.orangeBright
  ctx.fillRect(mx + 8, my + 8, 4, 12)
  // Colchonete verde-limão
  ctx.fillStyle = C.lime
  ctx.fillRect(mx + 44, my + 12, 28, 12)
  ctx.fillStyle = '#d9f99d'
  ctx.fillRect(mx + 44, my + 12, 4, 12)
  // Bola de pilates azul
  ctx.fillStyle = '#0284c7'
  ctx.fillRect(mx + mw - 22, my + 8, 12, 12)
  ctx.fillStyle = C.cyan
  ctx.fillRect(mx + mw - 20, my + 9, 8, 8)
  ctx.fillStyle = '#bae6fd'
  ctx.fillRect(mx + mw - 18, my + 10, 3, 2)
  // Kettlebells no canto
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(mx + 10, my + mh - 12, 5, 5)
  ctx.fillStyle = C.orange
  ctx.fillRect(mx + 11, my + mh - 14, 3, 2)
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(mx + 18, my + mh - 11, 4, 4)
  ctx.fillStyle = C.lime
  ctx.fillRect(mx + 19, my + mh - 13, 2, 2)
}

/** Armários (lockers) do vestiário na parede norte. */
function drawLockers(ctx: CanvasRenderingContext2D, x: number, y: number, count: number) {
  for (let i = 0; i < count; i++) {
    const lx = x + i * 11
    ctx.fillStyle = C.graphiteDark
    ctx.fillRect(lx, y, 10, 26)
    ctx.fillStyle = i % 2 === 0 ? C.graphiteLight : '#525d6d'
    ctx.fillRect(lx + 1, y + 1, 8, 24)
    // Veneziana e detalhe colorido
    ctx.fillStyle = C.graphiteDark
    ctx.fillRect(lx + 2, y + 4, 6, 1)
    ctx.fillRect(lx + 2, y + 6, 6, 1)
    ctx.fillStyle = i % 2 === 0 ? C.orange : C.lime
    ctx.fillRect(lx + 2, y + 2, 6, 1)
    ctx.fillStyle = C.chrome
    ctx.fillRect(lx + 7, y + 13, 1, 3)
  }
}

/** Quadro de treino ("WOD / Treino do dia") na parede norte da sala de sessão. */
function drawWorkoutBoard(ctx: CanvasRenderingContext2D, x: number, y: number) {
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x, y, 48, 20)
  ctx.fillStyle = '#f8fafc'
  ctx.fillRect(x + 2, y + 2, 44, 16)
  // Cabeçalho energético
  ctx.fillStyle = C.orange
  ctx.fillRect(x + 3, y + 3, 42, 3)
  // Linhas de séries/exercícios
  ctx.fillStyle = C.graphiteMid
  ctx.fillRect(x + 4, y + 8, 16, 2)
  ctx.fillRect(x + 4, y + 12, 20, 2)
  ctx.fillRect(x + 4, y + 15, 12, 2)
  // Barrinhas de progresso
  ctx.fillStyle = C.limeDark
  ctx.fillRect(x + 28, y + 8, 14, 2)
  ctx.fillStyle = C.cyan
  ctx.fillRect(x + 28, y + 12, 10, 2)
  ctx.fillStyle = C.orange
  ctx.fillRect(x + 28, y + 15, 12, 2)
}

/** Rack compacto de halteres / kettlebells para o canto da sala. */
function drawDumbbellRack(ctx: CanvasRenderingContext2D, x: number, y: number) {
  ctx.fillStyle = 'rgba(0,0,0,0.22)'
  ctx.fillRect(x - 10, y + 2, 20, 4)
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 9, y - 12, 18, 14)
  ctx.fillStyle = C.graphiteLight
  ctx.fillRect(x - 8, y - 11, 16, 2)
  ctx.fillRect(x - 8, y - 5, 16, 2)
  // Halteres coloridos
  for (let i = 0; i < 3; i++) {
    const hx = x - 6 + i * 5
    ctx.fillStyle = i === 1 ? C.orange : C.lime
    ctx.fillRect(hx, y - 13, 3, 2)
    ctx.fillStyle = C.chrome
    ctx.fillRect(hx + 1, y - 7, 2, 2)
  }
}

/** Estação 0: Esteira ergométrica (ancorada nos pés do agente em x, y). */
function drawTreadmill(ctx: CanvasRenderingContext2D, x: number, y: number, accent: string) {
  // Sombra
  ctx.fillStyle = 'rgba(0,0,0,0.28)'
  ctx.fillRect(x - 13, y - 6, 26, 16)
  // Base da esteira (tapete rolante)
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 12, y - 18, 24, 26)
  ctx.fillStyle = '#1e242b'
  ctx.fillRect(x - 9, y - 14, 18, 20)
  // Faixas estáticas do tapete
  ctx.fillStyle = '#2d3540'
  for (let ty = -12; ty <= 4; ty += 4) ctx.fillRect(x - 8, y + ty, 16, 1)
  // Trilhos laterais
  ctx.fillStyle = C.graphiteLight
  ctx.fillRect(x - 12, y - 18, 3, 26)
  ctx.fillRect(x + 9, y - 18, 3, 26)
  ctx.fillStyle = accent
  ctx.fillRect(x - 11, y - 16, 1, 20)
  ctx.fillRect(x + 10, y - 16, 1, 20)
  // Coluna e painel frontal (ao norte, onde o corredor olha)
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 12, y - 28, 24, 11)
  ctx.fillStyle = C.graphiteMid
  ctx.fillRect(x - 11, y - 27, 22, 9)
  // Display digital
  ctx.fillStyle = '#0f172a'
  ctx.fillRect(x - 7, y - 26, 14, 6)
  ctx.fillStyle = C.limeDark
  ctx.fillRect(x - 5, y - 24, 10, 2)
}

/** Estação 1: Bicicleta ergométrica. */
function drawExerciseBike(ctx: CanvasRenderingContext2D, x: number, y: number, accent: string) {
  ctx.fillStyle = 'rgba(0,0,0,0.25)'
  ctx.fillRect(x - 11, y - 4, 22, 12)
  // Base de apoio
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 10, y - 10, 20, 14)
  ctx.fillStyle = C.graphiteMid
  ctx.fillRect(x - 9, y - 9, 18, 12)
  // Roda de inércia (flywheel) à frente
  ctx.fillStyle = C.chromeDark
  ctx.fillRect(x - 6, y - 20, 12, 10)
  ctx.fillStyle = accent
  ctx.fillRect(x - 4, y - 18, 8, 6)
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 2, y - 16, 4, 2)
  // Guidão e painel
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 10, y - 25, 20, 6)
  ctx.fillStyle = '#0f172a'
  ctx.fillRect(x - 5, y - 24, 10, 4)
  ctx.fillStyle = C.cyan
  ctx.fillRect(x - 3, y - 23, 6, 2)
  // Selim
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 4, y - 6, 8, 4)
  ctx.fillStyle = C.graphiteLight
  ctx.fillRect(x - 3, y - 5, 6, 2)
}

/** Estação 2: Banco de supino / halteres com suporte de pesos. */
function drawWeightBench(ctx: CanvasRenderingContext2D, x: number, y: number, accent: string) {
  ctx.fillStyle = 'rgba(0,0,0,0.25)'
  ctx.fillRect(x - 13, y - 5, 26, 14)
  // Estrutura do suporte ao norte
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 13, y - 24, 26, 8)
  ctx.fillStyle = C.chrome
  ctx.fillRect(x - 12, y - 22, 24, 2)
  // Anilhas nas pontas da barra
  ctx.fillStyle = accent
  ctx.fillRect(x - 14, y - 25, 3, 8)
  ctx.fillRect(x + 11, y - 25, 3, 8)
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 15, y - 24, 1, 6)
  ctx.fillRect(x + 14, y - 24, 1, 6)
  // Banco acolchoado
  ctx.fillStyle = C.graphiteDark
  ctx.fillRect(x - 6, y - 16, 12, 20)
  ctx.fillStyle = C.graphiteMid
  ctx.fillRect(x - 5, y - 15, 10, 18)
  ctx.fillStyle = accent
  ctx.fillRect(x - 5, y - 15, 10, 2)
  // Mini timer/monitor de séries no suporte
  ctx.fillStyle = '#0f172a'
  ctx.fillRect(x - 4, y - 23, 8, 4)
}

/** Rótulo de área comum sobre uma pílula grafite legível. */
function drawAreaBadge(ctx: CanvasRenderingContext2D, label: string, x: number, y: number) {
  ctx.font = 'bold 9px sans-serif'
  const tw = Math.ceil(ctx.measureText(label).width)
  const bw = tw + 10
  ctx.fillStyle = 'rgba(27, 32, 38, 0.85)'
  ctx.fillRect(Math.round(x - bw / 2), y - 10, bw, 13)
  ctx.fillStyle = C.lime
  ctx.fillRect(Math.round(x - bw / 2), y + 2, bw, 1)
  ctx.fillStyle = '#f8fafc'
  ctx.textAlign = 'center'
  ctx.fillText(label, x, y)
}

export const gymTheme: OfficeTheme = {
  id: 'gym',
  name: 'Academia',
  description: 'Academia moderna com esteiras, bikes, halteres e bar de vitaminas.',
  labels: {
    title: 'GEPPETTO · ACADEMIA',
    aria: 'Academia de ginástica com uma sala de treino por sessão, recepção com catraca, bar de vitaminas, área de alongamento e vestiários',
    empty: 'Nenhuma sessão em andamento',
    areas: {
      lobby: 'Recepção',
      breakRoom: 'Bar de vitaminas',
      lounge: 'Área de alongamento',
      restrooms: 'Vestiários',
    },
    activity: {
      type: 'Treinando',
      attention: 'Pedindo ajuda',
      coffee: 'Hidratando-se',
      wait: 'Descansando',
      leave: 'Saindo',
      rain: 'Falhou',
    },
  },
  palette: {
    backdrop: '#1c2229',
    ink: '#f8fafc',
    caption: '#94a3b8',
    bubble: '#1e252d',
    bubbleText: '#a3e635',
    rainCloud: '#64748b',
    rainDrop: '#38bdf8',
  },
  lighting: { mode: 'clock', tint: [248, 252, 255] },
  layout: GYM_LAYOUT,
  dress(base: Appearance, who: { id: string; principal: boolean }): Appearance {
    // Visual esportivo: camiseta/regata, shorts e tênis; orquestrador ganha faixa/crachá laranja
    return {
      ...base,
      topStyle: base.topStyle === 'shirt_tie' ? 'tshirt' : base.topStyle,
      bottomStyle: 'shorts',
      accessory: who.principal && base.accessory === 'none' ? 'cap' : base.accessory,
      accessoryColor: who.principal ? C.orange : C.lime,
      lanyard: who.principal ? C.orange : base.lanyard,
    }
  },
  drawCommon(c) {
    // Piso geral e parede norte clara com faixa laranja
    art.drawFloor(c, 'marble', 8, 30, 98, 120, { seed: 11 })
    art.drawFloor(c, 'tile_white', 108, 40, 114, 100, { seed: 22 })
    drawRubberFloor(c, 224, 40, 140, 100, 33)
    art.drawFloor(c, 'tile_check', 366, 40, 106, 100, { seed: 44 })
    art.drawWallFace(c, 8, 8, 464, { base: C.wallBase, trim: C.orange, pattern: 'stripes' })

    // 1. Recepção + catraca
    furniture(c, 'reception_desk', 54, 72)
    drawTurnstile(c, 54, 112)

    // 2. Bar de vitaminas
    furniture(c, 'water_cooler', 124, 74)
    drawVitaminBar(c, 168, 76)
    furniture(c, 'fridge', 206, 78)

    // 3. Área de alongamento (tatames + espelho na parede)
    drawWallMirror(c, 240, 14, 108, 20)
    drawStretchingArea(c, 228, 46, 132, 74)

    // 4. Vestiários (armários + banco + pia + espelho)
    drawLockers(c, 374, 14, 5)
    furniture(c, 'sink', 450, 74)
    furniture(c, 'mirror', 450, 38)
    furniture(c, 'bench', 414, 108)

    // Rótulos das 4 áreas comuns
    const a = gymTheme.labels.areas
    drawAreaBadge(c, a.lobby, 57, 139)
    drawAreaBadge(c, a.breakRoom, 165, 139)
    drawAreaBadge(c, a.lounge, 294, 139)
    drawAreaBadge(c, a.restrooms, 419, 139)
  },
  drawRoom(c, room: RoomScene) {
    const { y, h, seed } = room
    // Corredor esquerdo (catraca/porta de acesso + bebedouro)
    art.drawFloor(c, 'concrete', 8, y, 80, h, { seed: 8 })
    drawRubberFloor(c, 96, y + 30, 376, h - 30, seed)

    // Paredes da sala de treino
    art.drawWallFace(c, 96, y, 376, { base: C.wallBase, trim: C.orange, pattern: 'plain' })
    art.drawWallTop(c, 92, y, 4, h - 30, { base: C.wallBase, trim: C.orange })
    art.drawSouthWall(c, 96, y + h - 8, 376, { base: C.wallBase, trim: C.orange })

    // Porta/catraca da sala e bebedouro no corredor esquerdo
    furniture(c, 'door_frame', 48, y + 40)
    drawTurnstile(c, 48, y + 54)
    furniture(c, 'water_cooler', 48, y + 86)

    // Espelhos na parede norte + quadro de treino
    drawWallMirror(c, 114, y + 19, 140, 18)
    drawWorkoutBoard(c, 266, y + 17)
    drawWallMirror(c, 324, y + 19, 116, 18)

    // Interruptor perto da porta e rack de halteres no canto direito
    furniture(c, 'light_switch', room.lights.x, room.lights.y, 'on')
    drawDumbbellRack(c, 452, y + 48)

    // Faixa de destaque para o nome da sala
    c.fillStyle = 'rgba(27, 32, 38, 0.85)'
    c.fillRect(104, y + 3, 210, 13)
    c.fillStyle = C.lime
    c.fillRect(104, y + 3, 3, 13)
    c.textAlign = 'left'
    c.fillStyle = '#f8fafc'
    c.font = 'bold 10px sans-serif'
    c.fillText(room.room.name.slice(0, 36), 111, y + 13)
  },
  drawStation(c, { x, y, index, resident }: StationScene) {
    const accent = resident.principal ? C.orange : (index % 2 === 0 ? C.lime : C.cyan)
    if (resident.principal) {
      // Tapete de destaque do treinador/orquestrador
      c.fillStyle = 'rgba(249, 115, 22, 0.22)'
      c.fillRect(x - 18, y - 30, 36, 42)
      c.fillStyle = C.orange
      c.fillRect(x - 16, y - 33, 32, 2)
    }
    const kind = index % 3
    if (kind === 0) drawTreadmill(c, x, y, accent)
    else if (kind === 1) drawExerciseBike(c, x, y, accent)
    else drawWeightBench(c, x, y, accent)
  },
  drawCommonLive(ctx, { ambient, date, time, reduced }: LiveFrame) {
    // Faixa superior do prédio com título e relógio
    ctx.fillStyle = 'rgba(27, 32, 38, 0.9)'
    ctx.fillRect(12, 12, 456, 16)
    ctx.fillStyle = C.orange
    ctx.fillRect(12, 12, 4, 16)
    ctx.textAlign = 'left'
    ctx.fillStyle = '#f8fafc'
    ctx.font = 'bold 10px sans-serif'
    ctx.fillText(gymTheme.labels.title, 22, 23)
    ctx.textAlign = 'right'
    ctx.fillStyle = C.lime
    ctx.font = 'bold 10px sans-serif'
    ctx.fillText(`${ambient.phase} · ${date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`, 460, 23)

    // LED verde pulsante na catraca da recepção
    const ledOn = reduced || Math.floor(time / 500) % 2 === 0
    ctx.fillStyle = ledOn ? C.lime : C.limeDark
    ctx.fillRect(52, 98, 4, 1)
  },
  drawRoomLive(ctx, room: RoomScene, lit: boolean, { time, reduced }: LiveFrame) {
    furniture(ctx, 'light_switch', room.lights.x, room.lights.y, lit ? 'on' : 'off')
    if (!lit) return

    // Animação leve (~24 FPS) nas estações onde há agente treinando ('type')
    const step = reduced ? 0 : Math.floor(time / 90)
    let index = 0
    for (const [id, pt] of room.stations) {
      const resident = room.room.residents.find(r => r.id === id)
      const active = resident?.activity === 'type'
      if (active) {
        const kind = index % 3
        if (kind === 0) {
          // Esteira: faixas do tapete rolando + barra LED no painel
          if (!reduced) {
            const offset = step % 4
            ctx.fillStyle = '#475569'
            for (let ty = -12 + offset; ty <= 4; ty += 4) {
              ctx.fillRect(pt.x - 8, pt.y + ty, 16, 1)
            }
          }
          ctx.fillStyle = C.lime
          ctx.fillRect(pt.x - 5, pt.y - 24, 3 + (step % 7), 2)
        } else if (kind === 1) {
          // Bike: brilho girando na roda + LED do visor
          const barW = 2 + (step % 5)
          ctx.fillStyle = C.orangeBright
          ctx.fillRect(pt.x - 3, pt.y - 23, barW, 2)
          if (!reduced) {
            ctx.fillStyle = '#f8fafc'
            const rx = (step % 2 === 0) ? pt.x - 3 : pt.x + 1
            ctx.fillRect(rx, pt.y - 17, 2, 4)
          }
        } else {
          // Banco com halteres: contador de séries piscando no mini monitor
          ctx.fillStyle = (reduced || step % 4 < 2) ? C.lime : C.orange
          ctx.fillRect(pt.x - 3, pt.y - 22, 6, 2)
        }
      }
      index++
    }
  },
}
