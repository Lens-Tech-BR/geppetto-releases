/**
 * Tema "Cyberpunk": torre corporativa noturna, com neon (ciano, magenta, âmbar), chuva fina nas janelas e
 * letreiros piscando. Arte 100% procedural e original em Canvas 2D (pixel art nítida, sem smoothing) e
 * sem imagem externa. Contrato dos temas: `./types.ts`. A geometria (estações, porta, interruptor, pausas)
 * mora em `./cyberpunk-layout.ts` (pura, testada em Node); aqui só o desenho.
 *
 * Estático (em cache, UMA vez por snapshot): `drawCommon`, `drawRoom`, `drawStation`. Vivo (≤ 24 FPS, só
 * `fillRect`/`fillText` baratos): `drawCommonLive` (título com tubo falhando, relógio, elevador, holograma,
 * vapor do ramen, telas do arcade, LEDs das cápsulas, chuva e letreiros da janela) e `drawRoomLive` (chuva e
 * letreiros nas janelas, LEDs da parede, portal, painel da luz e as telas dos terminais: código descendo
 * enquanto o agente digita, âmbar piscando quando ele pede atenção). Com movimento reduzido tudo fica parado
 * num quadro bonito (letreiros acesos, sem chuva).
 *
 * A luz do prédio é fixa de noite e multiplica o cenário (≈0,66 de brilho): as cores abaixo já são as
 * "pré-multiplicadas"; os personagens são desenhados depois da luz e por isso brilham sobre o neon.
 */
import * as art from '../../../vendor/habblaud/client/src/art'
import type { Appearance } from '../../../vendor/habblaud/client/src/art/api'
import { mulberry32 } from '../../../vendor/habblaud/shared/hash'
import {
  BAY_LEFT, BAY_RIGHT, CYBER_LAYOUT, DIVIDER_RIGHT, GATE_HEIGHT, ROOM_RIGHT, STATION_SCREENS, WALL_FACE,
  fixtures, type Box,
} from './cyberpunk-layout'
import type { CommonScene, LiveFrame, OfficeTheme, RoomScene } from './types'

type Ctx = CanvasRenderingContext2D

// ------------------------------------------------------------------------------------------------ cores
interface Neon { hi: string; mid: string; lo: string; dk: string }
const CYAN: Neon = { hi: '#c2fdff', mid: '#2cf3ff', lo: '#0c93a8', dk: '#053e4c' }
const MAG: Neon = { hi: '#ffc4ee', mid: '#ff3bc3', lo: '#9a1c78', dk: '#4a0c3a' }
const AMB: Neon = { hi: '#ffe9ae', mid: '#ffb83a', lo: '#a8691a', dk: '#4d2e08' }
const GRN: Neon = { hi: '#c8ffe2', mid: '#4dff9a', lo: '#15985c', dk: '#07452a' }
const VIO: Neon = { hi: '#dac6ff', mid: '#9d6bff', lo: '#5b36b5', dk: '#271252' }
const NEONS: readonly Neon[] = [CYAN, MAG, AMB, GRN, VIO]
/** Superfícies (do mais fundo ao mais claro). */
const S = { void: '#05040c', deep: '#0a0916', ink: '#100e24', s1: '#171534', s2: '#211e46', s3: '#2e2a5c', s4: '#3d3878', s5: '#5a54a8', s6: '#8c86d2' }
const CODE = [GRN.mid, CYAN.mid, MAG.mid, AMB.mid, VIO.mid]
const MONO = 'ui-monospace, "SF Mono", Menlo, Consolas, monospace'

// ------------------------------------------------------------------------------------------------ primitivas
const rect = (c: Ctx, col: string, x: number, y: number, w = 1, h = 1) => { c.fillStyle = col; c.fillRect(x, y, w, h) }
const pick = <T>(list: readonly T[], i: number): T => list[((i % list.length) + list.length) % list.length]
/** Hash inteiro (0..2³²) de até três inteiros. */
function ih(a: number, b = 0, s = 0): number {
  let h = Math.imul(a | 0, 0x9e3779b1) ^ Math.imul(b | 0, 0x85ebca77) ^ Math.imul(s | 0, 0xc2b2ae3d)
  h ^= h >>> 15; h = Math.imul(h, 0x2c1b3c6d); h ^= h >>> 12
  return h >>> 0
}
/** Brilho em camadas (retângulos translúcidos concêntricos): "glow" pixelado que cabe em pixel art. */
function halo(c: Ctx, col: string, x: number, y: number, w: number, h: number, r = 3, base = 0.07) {
  c.save(); c.fillStyle = col
  for (let k = r; k > 0; k--) { c.globalAlpha = base + base * 0.8 * (r - k); c.fillRect(x - k, y - k, w + 2 * k, h + 2 * k) }
  c.restore()
}
const veil = (c: Ctx, col: string, alpha: number, x: number, y: number, w: number, h: number) => {
  c.save(); c.globalAlpha = alpha; c.fillStyle = col; c.fillRect(x, y, w, h); c.restore()
}
/** Moldura de 1 px. */
function frame(c: Ctx, col: string, x: number, y: number, w: number, h: number) {
  rect(c, col, x, y, w, 1); rect(c, col, x, y + h - 1, w, 1); rect(c, col, x, y, 1, h); rect(c, col, x + w - 1, y, 1, h)
}
/** Piscada rápida e rara (tubo de neon falhando): true durante `dur` ms a cada `every` ms, defasada por `salt`. */
function flicker(time: number, salt: number, every = 3400, dur = 260): boolean {
  const ph = (time + salt * 937) % every
  return ph < dur && Math.floor(ph / 52) % 2 === 0
}
const cut = (c: Ctx, text: string, max: number) => {
  if (c.measureText(text).width <= max) return text
  let t = text
  while (t.length > 1 && c.measureText(`${t}…`).width > max) t = t.slice(0, -1)
  return `${t}…`
}

// ------------------------------------------------------------------------------------------------ janelas (skyline + chuva + letreiros)
interface Sign { x: number; y: number; w: number; h: number; neon: Neon; salt: number }
const signCache = new Map<string, Sign[]>()
/** Letreiros flutuantes de uma janela (posições RELATIVAS ao vidro): determinísticos pela semente e pelo x, nunca pelo y. */
function windowSigns(r: Box, seed: number): Sign[] {
  const key = `${seed}:${r.x}:${r.w}x${r.h}`
  let list = signCache.get(key)
  if (!list) {
    if (signCache.size > 256) signCache.clear()
    const rnd = mulberry32(ih(seed, r.x, 5))
    list = []
    for (let i = 0; i < 2; i++) {
      const w = 5 + Math.floor(rnd() * 6), h = 3 + Math.floor(rnd() * 2)
      list.push({
        x: 3 + Math.floor(rnd() * Math.max(1, r.w - w - 6)), y: 2 + Math.floor(rnd() * Math.max(1, r.h * 0.4 - h)),
        w, h, neon: pick([CYAN, MAG, AMB, GRN], Math.floor(rnd() * 4)), salt: Math.floor(rnd() * 997),
      })
    }
    signCache.set(key, list)
  }
  return list
}
/** Janela com a cidade ao fundo, vista de dentro. `r` = vidro (a moldura fica em volta). */
function drawWindow(c: Ctx, r: Box, seed: number) {
  const rnd = mulberry32(ih(seed, r.x, 7)) // sem o y: a cidade não muda quando a sala sobe de andar
  const bands = ['#170d42', '#2a1470', '#4a1a88', '#852490', '#c23a98']
  const bh = Math.ceil(r.h / bands.length)
  bands.forEach((col, i) => rect(c, col, r.x, r.y + i * bh, r.w, Math.min(bh, r.h - i * bh)))
  const floorY = r.y + r.h
  // dois planos de prédios: o distante (arroxeado) e o próximo (quase preto, janelas acesas)
  for (const layer of [0, 1]) {
    let x = r.x - (layer ? 2 : 5)
    while (x < r.x + r.w) {
      const w = (layer ? 6 : 5) + Math.floor(rnd() * 7), top = Math.floor(r.h * (layer ? 0.3 : 0.42) + rnd() * r.h * (layer ? 0.4 : 0.3))
      const bx = Math.max(x, r.x), bw = Math.min(x + w, r.x + r.w) - bx
      if (bw > 0) {
        rect(c, layer ? '#0f0a2a' : '#3a2282', bx, floorY - top, bw, top)
        if (layer && rnd() < 0.35) rect(c, S.ink, bx + (bw >> 1), floorY - top - 3, 1, 3) // antena
        for (let wy = floorY - top + 2; wy < floorY - 1; wy += 3) {
          for (let wx = bx + 1; wx < bx + bw - 1; wx += 3) {
            if (rnd() < (layer ? 0.24 : 0.12)) rect(c, layer ? pick([AMB.mid, AMB.lo, CYAN.mid, S.s6], Math.floor(rnd() * 4)) : '#6a52c8', wx, wy, 1, layer ? 2 : 1)
          }
        }
      }
      x += w + (layer ? 1 : 0)
    }
  }
  for (const s of windowSigns(r, seed)) { // placa apagada + haste: o `Live` acende
    const sx = r.x + s.x, sy = r.y + s.y
    rect(c, S.s2, sx + (s.w >> 1), sy + s.h, 1, 5)
    rect(c, S.deep, sx - 1, sy - 1, s.w + 2, s.h + 2); rect(c, s.neon.dk, sx, sy, s.w, s.h)
  }
  veil(c, '#ffffff', 0.06, r.x + 3, r.y, 2, r.h); veil(c, '#ffffff', 0.04, r.x + 7, r.y, 1, r.h) // reflexos no vidro
}
function windowFrame(c: Ctx, r: Box, accent: Neon) {
  rect(c, S.deep, r.x - 2, r.y - 2, r.w + 4, r.h + 4)
  frame(c, S.s4, r.x - 1, r.y - 1, r.w + 2, r.h + 2)
  rect(c, accent.lo, r.x - 1, r.y - 1, r.w + 2, 1)
  rect(c, S.s3, r.x - 3, r.y + r.h + 2, r.w + 6, 2) // peitoril
}
/** Janela VIVA: letreiros acesos (pisca) e chuva fina. ≤ 2 + 5 fillRect. */
function windowLive(c: Ctx, r: Box, seed: number, time: number, reduced: boolean) {
  for (const s of windowSigns(r, seed)) {
    if (!reduced && flicker(time, s.salt + seed, 2600 + (s.salt % 5) * 500, 340)) continue
    rect(c, s.neon.mid, r.x + s.x, r.y + s.y, s.w, s.h); rect(c, s.neon.hi, r.x + s.x + 1, r.y + s.y, Math.max(1, s.w - 3), 1)
  }
  if (reduced) return
  c.fillStyle = 'rgba(176,226,255,0.5)'
  for (let i = 0; i < 5; i++) {
    const speed = 34 + (i % 3) * 9, y = r.y + ((time / speed + i * 7.3) % (r.h + 4)) - 3
    const yy = Math.max(r.y, Math.floor(y)), hh = Math.min(r.y + r.h, Math.floor(y) + 3) - yy
    if (hh > 0) c.fillRect(r.x + 2 + ((i * 11 + seed) % (r.w - 3)), yy, 1, hh)
  }
}

// ------------------------------------------------------------------------------------------------ pisos e paredes
function grate(c: Ctx, x0: number, y0: number, x1: number, y1: number, seed: number) {
  rect(c, '#0b0a1b', x0, y0, x1 - x0, y1 - y0)
  for (let y = y0; y < y1; y += 8) {
    for (let x = x0; x < x1; x += 8) {
      const w = Math.min(8, x1 - x), h = Math.min(8, y1 - y)
      rect(c, '#1c1a3c', x, y, w, 1); rect(c, '#15132f', x, y, 1, h) // arestas da barra
      if (w >= 8 && h >= 8) {
        rect(c, S.void, x + 2, y + 2, 5, 5) // furo
        const n = ih(x, y - y0, seed)
        if (n % 21 === 0) rect(c, pick([MAG.dk, CYAN.dk, VIO.dk], n >> 6), x + 3, y + 3, 3, 3) // neon por baixo da grade
      }
    }
  }
}
/** Placas de metal da antessala (16×16, rebites nos cantos). */
function plates(c: Ctx, x0: number, y0: number, x1: number, y1: number, seed: number) {
  rect(c, S.s1, x0, y0, x1 - x0, y1 - y0)
  for (let y = y0; y < y1; y += 16) {
    for (let x = x0; x < x1; x += 16) {
      if (ih(x, y - y0, seed) % 4 === 0) rect(c, '#1b1939', x, y, Math.min(16, x1 - x), Math.min(16, y1 - y))
      rect(c, S.ink, x, y, Math.min(16, x1 - x), 1); rect(c, S.ink, x, y, 1, Math.min(16, y1 - y))
      rect(c, S.s3, x + 2, y + 2, 1, 1); rect(c, S.s3, x + 13, y + 13, 1, 1)
    }
  }
}
/** Face de uma parede norte de `h` px com painéis de 24 px, trilho de LEDs (apagados) e rodapé técnico. */
function wallFace(c: Ctx, x0: number, y0: number, w: number, h: number, seed: number) {
  rect(c, S.s2, x0, y0, w, h)
  rect(c, S.deep, x0, y0, w, 3); rect(c, S.s4, x0, y0 + 3, w, 1) // tampa
  rect(c, S.ink, x0, y0 + h - 8, w, 8); rect(c, S.deep, x0, y0 + h - 8, w, 1) // rodapé
  for (let i = 0, x = x0; x < x0 + w; i++, x += 24) {
    rect(c, S.ink, x, y0 + 4, 1, h - 12); rect(c, S.s3, x + 1, y0 + 4, 1, h - 12)
    const n = ih(i, seed, 3)
    if (x + 24 > x0 + w) continue // último painel (parcial): sem enfeites que passem da borda do prédio
    if (n % 5 === 0) { // grade de ventilação
      for (let k = 0; k < 4; k++) rect(c, S.ink, x + 6, y0 + 12 + k * 3, 12, 1)
      frame(c, S.s4, x + 5, y0 + 10, 14, 13)
    } else if (n % 5 === 1) { // esquema luminoso
      rect(c, S.deep, x + 5, y0 + 9, 14, 10); frame(c, S.s4, x + 4, y0 + 8, 16, 12)
      const col = pick(NEONS, n >> 4)
      for (let k = 0; k < 6; k++) rect(c, col.lo, x + 6 + k * 2, y0 + 17 - (ih(k, i, seed) % 6), 1, 1 + (ih(k, i, seed) % 6))
    } else if (n % 5 === 2) { // cano
      rect(c, S.s4, x + 1, y0 + 8, 24, 3); rect(c, S.s5, x + 1, y0 + 8, 24, 1); rect(c, S.deep, x + 1, y0 + 11, 24, 1)
    }
    rect(c, pick(NEONS, n >> 9).dk, x + 10, y0 + h - 5, 4, 1) // LED (apagado): o `Live` acende
  }
}
function southWall(c: Ctx, x0: number, y: number, w: number) {
  rect(c, S.ink, x0, y, w, 8); rect(c, S.s4, x0, y, w, 1); rect(c, S.deep, x0, y + 7, w, 1)
  for (let x = x0 + 6; x < x0 + w; x += 24) rect(c, CYAN.dk, x, y + 3, 10, 1)
}

// ------------------------------------------------------------------------------------------------ móveis da sala
/** Porta deslizante na parede oeste: dois batentes, folha de vidro recolhida e soleira de alerta. */
function drawPortal(c: Ctx, b: Box) {
  const { x, y, h } = b, top = y + 6, bottom = y + h - 8 // vão: top..bottom (26 px)
  rect(c, '#0c2230', x, top, 4, bottom - top) // fora: corredor iluminado visto pelo vão
  for (let k = 0; k < 8; k++) veil(c, CYAN.mid, 0.2 - k * 0.022, x + 4 + k * 4, top, 4, bottom - top) // luz derramando no piso
  for (let j = 0; j < bottom - top; j++) for (let i = 0; i < 4; i++) rect(c, (i + j) % 6 < 3 ? AMB.mid : S.deep, x + 4 + i, top + j) // soleira listrada
  rect(c, CYAN.lo, x + 1, top, 3, 12); rect(c, CYAN.mid, x + 3, top, 1, 12); rect(c, CYAN.hi, x + 1, top, 1, 12) // folha de vidro semiaberta
  for (const [by, bh] of [[y, 9], [bottom, 9]] as const) { // batentes
    rect(c, S.void, x, by - 1, 10, bh + 2); rect(c, S.s4, x + 1, by, 8, bh); rect(c, S.s5, x + 1, by, 8, 2); rect(c, S.s2, x + 8, by, 1, bh)
  }
  rect(c, CYAN.mid, x + 3, y + 5, 4, 1); rect(c, CYAN.mid, x + 3, bottom, 4, 1) // frisos de neon junto ao vão
  halo(c, CYAN.mid, x + 3, y + 5, 4, 1, 2, 0.06); halo(c, CYAN.mid, x + 3, bottom, 4, 1, 2, 0.06)
  rect(c, S.void, x + 3, y + 2, 4, 2) // LED de status (o `Live` acende)
}
function drawDrinks(c: Ctx, b: Box) {
  const units = [
    { panel: '#08323e', neon: CYAN }, { panel: '#3a2208', neon: AMB }, { panel: '#0a2250', neon: VIO },
  ]
  units.forEach((u, i) => {
    const x = b.x + i * 24, y = b.y, w = 22, h = b.h
    veil(c, u.neon.mid, 0.12, x - 1, y + h, w + 2, 4); veil(c, u.neon.mid, 0.06, x - 2, y + h + 4, w + 4, 3) // brilho no chão
    rect(c, S.void, x - 1, y, w + 2, h + 1)
    rect(c, S.s2, x, y + 1, w, h - 1); rect(c, S.s4, x, y + 1, w, 3); rect(c, u.neon.mid, x + 1, y + 3, w - 2, 1) // topo + neon
    rect(c, u.panel, x + 2, y + 5, w - 4, 27); frame(c, u.neon.lo, x + 2, y + 5, w - 4, 27)
    if (i === 0) { // bebidas: 3 prateleiras de garrafas
      for (let s = 0; s < 3; s++) {
        rect(c, CYAN.lo, x + 3, y + 14 + s * 8, w - 6, 1)
        for (let k = 0; k < 4; k++) { const col = pick([MAG, AMB, GRN, VIO], ih(k, s, 4)); rect(c, col.mid, x + 4 + k * 4, y + 8 + s * 8, 3, 6); rect(c, col.hi, x + 4 + k * 4, y + 8 + s * 8, 1, 6) }
      }
    } else if (i === 1) { // ramen instantâneo: tigela com macarrão
      rect(c, AMB.mid, x + 5, y + 8, 12, 3); rect(c, AMB.hi, x + 6, y + 9, 3, 1)
      rect(c, S.s6, x + 5, y + 16, 12, 6); rect(c, S.s5, x + 6, y + 22, 10, 2)
      for (let k = 0; k < 5; k++) rect(c, AMB.mid, x + 6 + k * 2, y + 15 + (k % 2), 2, 1)
      rect(c, MAG.mid, x + 7, y + 19, 8, 1)
    } else { // água: galão azul dentro do nicho, torneira e copo
      rect(c, S.void, x + 5, y + 7, 12, 13); rect(c, CYAN.lo, x + 6, y + 8, 10, 11); rect(c, CYAN.mid, x + 7, y + 11, 8, 7); rect(c, CYAN.hi, x + 7, y + 9, 2, 6)
      rect(c, S.s4, x + 9, y + 20, 4, 2); rect(c, CYAN.mid, x + 10, y + 22, 2, 2)
      rect(c, S.void, x + 6, y + 25, 10, 5); rect(c, S.s6, x + 8, y + 27, 6, 3)
    }
    rect(c, S.void, x + 4, y + 33, w - 8, 4); rect(c, u.neon.lo, x + 4, y + 33, w - 8, 1) // gaveta de retirada
    rect(c, AMB.mid, x + w - 5, y + 28, 2, 2) // moedeiro
    halo(c, u.neon.mid, x + 2, y + 5, w - 4, 27, 2, 0.05)
  })
}
function drawStool(c: Ctx, b: Box) {
  const { x, y } = b
  rect(c, S.void, x + 3, y + 9, 8, 4); rect(c, S.s2, x + 6, y + 6, 2, 5)
  rect(c, S.s4, x + 2, y + 2, 10, 4); rect(c, S.s4, x, y + 3, 14, 2); rect(c, S.s6, x + 3, y + 2, 8, 1)
  rect(c, MAG.mid, x + 1, y + 5, 12, 1)
  veil(c, MAG.mid, 0.12, x - 1, y + 12, 16, 3)
}
function drawConsole(c: Ctx, b: Box) {
  const { x, y, w, h } = b
  rect(c, S.void, x - 1, y, w + 2, h + 1); rect(c, S.s3, x, y + 1, w, h - 1)
  rect(c, S.s5, x, y + 1, w, 1); rect(c, S.s2, x, y + h - 4, w, 4)
  rect(c, S.deep, x + 1, y + 2, w - 2, 12); rect(c, '#06121d', x + 2, y + 3, w - 4, 10) // tela da luz (o `Live` acende)
  rect(c, CYAN.mid, x + 3, y + 16, 3, 2); rect(c, MAG.mid, x + 8, y + 16, 3, 2); rect(c, AMB.mid, x + 13, y + 16, 2, 2) // botões
  rect(c, S.void, x + 3, y + 20, w - 6, 1)
  halo(c, CYAN.mid, x + 2, y + 3, w - 4, 10, 2, 0.05)
}

// ------------------------------------------------------------------------------------------------ estação (terminal)
/** Dimensões (px) e semente dos pixels do teclado. */
function drawTerminal(c: Ctx, x: number, y: number, principal: boolean, seed: number) {
  const accent = principal ? MAG : CYAN
  veil(c, accent.mid, 0.1, x - 19, y - 8, 38, 3) // luz de piso sob a mesa
  // mesa: tampo, frente com faixa de neon
  rect(c, S.void, x - 21, y - 25, 42, 18)
  rect(c, S.s3, x - 20, y - 24, 40, 11); rect(c, S.s4, x - 20, y - 24, 40, 1); rect(c, S.s2, x - 20, y - 14, 40, 1)
  rect(c, S.s1, x - 20, y - 13, 40, 5); rect(c, accent.mid, x - 18, y - 10, 36, 1); rect(c, accent.lo, x - 18, y - 9, 36, 1)
  // monitores (o vidro é apagado aqui: o `Live` pinta o código)
  STATION_SCREENS.forEach((s, i) => {
    const sx = x + s.x, sy = y + s.y
    rect(c, S.void, sx - 1, sy - 1, s.w + 2, s.h + 3)
    rect(c, accent.lo, sx - 1, sy - 1, s.w + 2, 1)
    rect(c, '#07121c', sx, sy, s.w, s.h)
    for (let r = 2; r < s.h; r += 3) rect(c, '#0b1f30', sx + 1, sy + r, 1 + ((r * 5 + i * 3 + seed) % (s.w - 3)), 1) // linhas de código apagadas
    rect(c, S.s3, sx + (s.w >> 1) - 1, sy + s.h + 1, 2, 2) // haste
    halo(c, accent.mid, sx, sy, s.w, s.h, 2, 0.05)
  })
  rect(c, S.s4, x - 4, y - 24, 8, 1)
  // teclado RGB largo (as pontas aparecem dos dois lados da cadeira), mousepad, lata de energético
  rect(c, S.void, x - 17, y - 19, 34, 6); rect(c, S.s1, x - 16, y - 18, 32, 4)
  for (let r = 0; r < 2; r++) for (let k = 0; k < 15; k++) rect(c, pick(NEONS, k + r * 2 + seed).mid, x - 15 + k * 2, y - 17 + r * 2, 1, 1)
  rect(c, S.s1, x + 14, y - 24, 6, 5); frame(c, accent.lo, x + 14, y - 24, 6, 5); rect(c, S.s6, x + 16, y - 22, 2, 2)
  rect(c, MAG.mid, x - 19, y - 23, 3, 4); rect(c, MAG.hi, x - 19, y - 23, 3, 1); rect(c, S.void, x - 19, y - 20, 3, 1)
  // cadeira gamer: encosto alto com abas de neon, base estrela com rodinhas
  rect(c, S.void, x - 3, y + 4, 6, 3); rect(c, S.s2, x - 1, y + 3, 2, 3); rect(c, S.void, x - 9, y + 6, 18, 1)
  for (const dx of [-9, -4, 2, 7]) rect(c, S.void, x + dx, y + 7, 2, 1)
  rect(c, S.void, x - 12, y - 22, 24, 27)
  rect(c, S.s2, x - 11, y - 21, 22, 25); rect(c, S.s3, x - 7, y - 20, 14, 22)
  rect(c, S.s4, x - 5, y - 24, 10, 3); rect(c, S.void, x - 5, y - 25, 10, 1) // apoio de cabeça
  rect(c, accent.lo, x - 11, y - 19, 3, 21); rect(c, accent.lo, x + 8, y - 19, 3, 21)
  rect(c, accent.mid, x - 11, y - 19, 1, 21); rect(c, accent.mid, x + 10, y - 19, 1, 21)
  rect(c, S.s2, x - 9, y - 2, 18, 5) // assento
  if (principal) { // orquestrador: colchete âmbar sobre os monitores
    rect(c, AMB.mid, x - 15, y - 44, 30, 1); rect(c, AMB.lo, x - 15, y - 43, 1, 4); rect(c, AMB.lo, x + 14, y - 43, 1, 4)
    halo(c, AMB.mid, x - 15, y - 44, 30, 1, 2, 0.07)
  }
}

// ------------------------------------------------------------------------------------------------ sala de sessão
function drawRoomShell(c: Ctx, room: RoomScene) {
  const { y, h, seed } = room, fx = fixtures(y, h)
  const top = y + WALL_FACE
  plates(c, BAY_LEFT, top, BAY_RIGHT, y + h - 8, seed)
  grate(c, DIVIDER_RIGHT, top, ROOM_RIGHT - 4, y + h - 8, seed)
  wallFace(c, BAY_LEFT, y, ROOM_RIGHT - BAY_LEFT, WALL_FACE, seed)
  // divisória antessala | grade, com a passagem no pé
  const dh = h - WALL_FACE - GATE_HEIGHT
  rect(c, S.void, BAY_RIGHT, top, DIVIDER_RIGHT - BAY_RIGHT, dh); rect(c, S.s4, BAY_RIGHT + 1, top, 4, dh)
  rect(c, S.s5, BAY_RIGHT + 1, top, 1, dh); rect(c, CYAN.lo, BAY_RIGHT + 4, top, 1, dh)
  for (let k = 10; k < dh - 4; k += 14) rect(c, pick(NEONS, k + seed).mid, BAY_RIGHT + 2, top + k, 2, 1)
  rect(c, S.s5, BAY_RIGHT, top + dh, 6, 3); rect(c, AMB.mid, BAY_RIGHT + 2, top + dh, 2, 1)
  // paredes laterais e sul
  rect(c, S.s3, BAY_LEFT, top, 3, h - WALL_FACE - 8); rect(c, S.s5, BAY_LEFT, top, 1, h - WALL_FACE - 8)
  rect(c, S.s3, ROOM_RIGHT - 4, top, 4, h - WALL_FACE - 8); rect(c, CYAN.lo, ROOM_RIGHT - 4, top, 1, h - WALL_FACE - 8)
  southWall(c, BAY_LEFT, y + h - 8, ROOM_RIGHT - BAY_LEFT)
  // placa com o nome da sala
  const plate: Box = { x: 102, y: y + 6, w: 164, h: 19 }
  rect(c, S.void, plate.x - 1, plate.y - 1, plate.w + 2, plate.h + 2); rect(c, '#07101c', plate.x, plate.y, plate.w, plate.h)
  frame(c, CYAN.lo, plate.x, plate.y, plate.w, plate.h); rect(c, S.void, plate.x, plate.y, 2, 2); rect(c, S.void, plate.x + plate.w - 2, plate.y + plate.h - 2, 2, 2)
  halo(c, CYAN.mid, plate.x, plate.y, plate.w, plate.h, 3, 0.04)
  c.save(); c.textAlign = 'left'; c.font = `bold 10px ${MONO}`
  c.fillStyle = CYAN.mid; c.fillText(cut(c, room.room.name.toUpperCase(), plate.w - 28), plate.x + 8, plate.y + 13)
  c.restore()
  // janelas para a cidade
  for (const wr of roomWindows(y)) { windowFrame(c, wr, MAG); drawWindow(c, wr, seed) }
  // antessala: letreiro, máquinas, banqueta
  rect(c, S.void, 17, y + 7, 66, 14); rect(c, '#240c28', 18, y + 8, 64, 12); frame(c, MAG.lo, 18, y + 8, 64, 12)
  halo(c, MAG.mid, 18, y + 8, 64, 12, 3, 0.04)
  c.save(); c.textAlign = 'center'; c.font = `bold 9px ${MONO}`; c.fillStyle = MAG.mid; c.fillText('BEBIDAS', 50, y + 18); c.restore()
  drawDrinks(c, fx.drinks); drawStool(c, fx.stool)
  drawPortal(c, fx.portal); drawConsole(c, fx.console)
}
const roomWindows = (y: number): Box[] => [278, 342, 406].map(x => ({ x, y: y + 8, w: 52, h: 14 }))

function ledsLive(c: Ctx, y: number, time: number, reduced: boolean, seed: number) {
  // LEDs do rodapé da parede: onda que percorre os painéis (1 fillRect por LED aceso)
  const step = Math.floor(time / 260)
  for (let i = 0, x = BAY_LEFT; x < ROOM_RIGHT; i++, x += 24) {
    const n = ih(i, seed, 3), col = pick(NEONS, n >> 9)
    if (reduced ? i % 3 !== 0 : (i + step) % 6 > 2) continue
    rect(c, col.mid, x + 10, y + WALL_FACE - 5, 4, 1)
  }
}
function screensLive(c: Ctx, p: { x: number; y: number }, mode: 'type' | 'attention', seed: number, time: number, reduced: boolean) {
  STATION_SCREENS.forEach((s, i) => {
    const sx = p.x + s.x, sy = p.y + s.y
    if (mode === 'attention') {
      if (reduced || Math.floor(time / 450) % 2 === 0) { rect(c, AMB.mid, sx, sy, s.w, s.h); rect(c, AMB.hi, sx + 1, sy + 1, s.w - 2, 1); rect(c, S.void, sx + (s.w >> 1) - 1, sy + 3, 2, Math.max(2, s.h - 7)) }
      return
    }
    // código descendo: linhas novas nascem no topo e escorregam 3 px a cada 340 ms
    const ms = 340 + i * 90, tick = reduced ? 9 : Math.floor(time / ms), shift = reduced ? 0 : Math.floor(((time % ms) / ms) * 3)
    for (let k = 0; k * 3 < s.h + 3; k++) {
      const top = Math.max(sy + shift + k * 3 - 3, sy), bottom = Math.min(sy + shift + k * 3 - 1, sy + s.h)
      if (bottom <= top) continue
      const n = ih(tick - k, seed, i), indent = n % 3 === 0 ? 2 : 0
      c.fillStyle = pick(CODE, n >> 10)
      c.fillRect(sx + 1 + indent, top, Math.min(2 + (n >> 4) % Math.max(1, s.w - 3), s.w - 2 - indent), bottom - top)
    }
  })
}
const idHash = new Map<string, number>()
const hashOf = (id: string) => {
  let h = idHash.get(id)
  if (h === undefined) { if (idHash.size > 512) idHash.clear(); h = art.hash32(id); idHash.set(id, h) }
  return h
}

// ------------------------------------------------------------------------------------------------ áreas comuns
const CX = { hall: [8, 108], ramen: [112, 228], arcade: [232, 364], pods: [368, 472] } as const
const FLOOR_TOP = 60
const FLOOR_BOT = 152
const HALL_WINDOW: Box = { x: 68, y: 35, w: 34, h: 17 }

function hallFloor(c: Ctx) {
  const [x0, x1] = CX.hall
  rect(c, '#0d0b20', x0, FLOOR_TOP, x1 - x0, FLOOR_BOT - FLOOR_TOP)
  for (let y = FLOOR_TOP; y < FLOOR_BOT; y += 16) {
    for (let x = x0; x < x1; x += 16) {
      const n = ih(x, y, 11)
      if (n % 5 === 0) rect(c, '#120f2a', x, y, 16, 16)
      rect(c, '#181539', x, y, 16, 1); rect(c, '#181539', x, y, 1, 16)
      if (n % 7 === 0) rect(c, CYAN.dk, x + 3 + (n >> 5) % 6, y + 5, 5, 1)
    }
  }
  const ring = (rx: number, ry: number, col: string) => { for (let a = 0; a < Math.PI * 2; a += 0.07) rect(c, col, Math.round(58 + Math.cos(a) * rx), Math.round(118 + Math.sin(a) * ry)) }
  ring(20, 9, CYAN.lo); ring(14, 6, MAG.lo); ring(8, 3, CYAN.dk)
  rect(c, S.void, 56, 117, 5, 3); rect(c, CYAN.mid, 57, 118, 3, 1)
}
function drawHall(c: Ctx) {
  hallFloor(c)
  // elevador neon
  rect(c, S.void, 19, 30, 36, 30); rect(c, S.s3, 20, 31, 34, 29); frame(c, CYAN.mid, 19, 30, 36, 30)
  halo(c, CYAN.mid, 19, 30, 36, 30, 4, 0.05)
  rect(c, S.void, 23, 36, 28, 24)
  for (const lx of [24, 38]) { rect(c, S.s4, lx, 37, 13, 23); rect(c, S.s5, lx, 37, 1, 23); rect(c, S.s3, lx + 12, 37, 1, 23); rect(c, S.s5, lx + 2, 45, 9, 1); rect(c, S.s2, lx + 2, 50, 9, 1) }
  rect(c, CYAN.lo, 37, 37, 1, 23) // fresta de luz (o `Live` aumenta)
  rect(c, S.void, 25, 32, 24, 3)
  // janela panorâmica
  windowFrame(c, HALL_WINDOW, CYAN); drawWindow(c, HALL_WINDOW, 77)
  // balcão holográfico da recepção
  veil(c, CYAN.mid, 0.1, 76, 107, 32, 4)
  rect(c, S.void, 77, 95, 31, 14); rect(c, S.s4, 78, 96, 29, 5); rect(c, S.s6, 78, 96, 29, 1); rect(c, S.s1, 78, 101, 29, 7); rect(c, CYAN.mid, 80, 105, 25, 1)
  halo(c, CYAN.mid, 78, 105, 27, 1, 2, 0.06)
  rect(c, S.void, 85, 86, 14, 9); frame(c, CYAN.lo, 85, 86, 14, 9) // tela do balcão
  // bonsai com folhas luminosas
  rect(c, S.void, 14, 126, 12, 9); rect(c, S.s4, 15, 127, 10, 7); rect(c, S.s6, 15, 127, 10, 1); rect(c, MAG.lo, 15, 131, 10, 1)
  rect(c, S.s2, 19, 118, 2, 9)
  for (const [dx, dy, w] of [[-4, -3, 8], [-6, 0, 12], [-3, 3, 8], [-1, -6, 5], [-7, -3, 4]] as const) { rect(c, GRN.lo, 20 + dx, 112 + dy + 6, w, 2); rect(c, GRN.mid, 21 + dx, 112 + dy + 6, w - 2, 1) }
  halo(c, GRN.mid, 12, 114, 16, 12, 2, 0.04)
}
function drawRamen(c: Ctx) {
  const [x0, x1] = CX.ramen
  rect(c, '#1c1228', x0, FLOOR_TOP, x1 - x0, FLOOR_BOT - FLOOR_TOP)
  for (let y = FLOOR_TOP; y < FLOOR_BOT; y += 6) {
    rect(c, '#140b1e', x0, y, x1 - x0, 1)
    for (let x = x0 + (y % 12 ? 0 : 19); x < x1; x += 38) rect(c, '#140b1e', x, y, 1, 6)
    if (ih(y, 5) % 4 === 0) rect(c, '#251833', x0 + 6, y + 1, x1 - x0 - 12, 4)
  }
  rect(c, '#2a0f33', x0 + 50, 128, 14, 2); rect(c, '#2a0f33', x0 + 80, 134, 8, 1) // manchas de caldo
  // cortina noren, letreiro, lanternas
  rect(c, S.s4, 128, 36, 30, 2)
  for (const [k, dx] of [[0, 129], [1, 139], [2, 149]] as const) {
    rect(c, '#3a0f3a', dx, 38, 9, 19); rect(c, '#5a1655', dx, 38, 1, 19); rect(c, S.void, dx + 4, 50, 1, 7)
    rect(c, k === 1 ? AMB.mid : MAG.mid, dx + 2, 42, 5, 1); rect(c, k === 1 ? AMB.mid : MAG.mid, dx + 4, 41, 1, 5)
  }
  rect(c, S.void, 160, 33, 52, 17); rect(c, '#240c28', 161, 34, 50, 15); frame(c, MAG.mid, 161, 34, 50, 15)
  halo(c, MAG.mid, 161, 34, 50, 15, 4, 0.05)
  c.save(); c.textAlign = 'center'; c.font = `bold 11px ${MONO}`; c.fillStyle = MAG.hi; c.fillText('RAMEN', 186, 46); c.restore()
  for (const [lx, col] of [[118, AMB], [219, MAG]] as const) {
    rect(c, S.s3, lx + 4, 28, 1, 9); rect(c, col.lo, lx, 37, 9, 11); rect(c, col.mid, lx + 1, 38, 7, 9); rect(c, col.hi, lx + 2, 39, 2, 4)
    rect(c, S.void, lx + 1, 36, 7, 1); rect(c, S.void, lx + 1, 48, 7, 1)
    halo(c, col.mid, lx, 37, 9, 11, 4, 0.05)
  }
  // prateleira com garrafas e panela
  rect(c, S.s4, 118, 80, 98, 2); rect(c, S.void, 118, 82, 98, 1)
  for (let i = 0; i < 14; i++) { const col = pick([MAG, AMB, CYAN, VIO, GRN], ih(i, 2, 8)); rect(c, col.lo, 120 + i * 7, 70 + (i % 3), 4, 10 - (i % 3)); rect(c, col.mid, 121 + i * 7, 71 + (i % 3), 1, 9 - (i % 3)) }
  // balcão
  veil(c, MAG.mid, 0.12, 118, 112, 100, 4); veil(c, MAG.mid, 0.06, 116, 116, 104, 3)
  rect(c, S.void, 118, 88, 100, 24); rect(c, '#4a3260', 119, 89, 98, 9); rect(c, '#6a4a86', 119, 89, 98, 1); rect(c, '#2a1c3a', 119, 98, 98, 1)
  rect(c, '#1c1230', 119, 99, 98, 11); rect(c, MAG.mid, 121, 108, 94, 1); rect(c, MAG.lo, 121, 109, 94, 1)
  for (const bx of [133, 166, 200]) { // tigelas
    rect(c, S.void, bx - 1, 88, 14, 7); rect(c, S.s6, bx, 90, 12, 4); rect(c, AMB.mid, bx + 1, 89, 10, 2); rect(c, AMB.hi, bx + 2, 89, 3, 1); rect(c, MAG.lo, bx + 2, 93, 8, 1)
    rect(c, S.s5, bx + 10, 86, 1, 5); rect(c, S.s5, bx + 12, 86, 1, 5) // hashis
  }
  for (const sx of [128, 154, 180, 206]) { // banquetas
    rect(c, S.void, sx + 2, 124, 7, 3); rect(c, S.s2, sx + 4, 120, 3, 5); rect(c, S.s4, sx, 116, 11, 4); rect(c, S.s6, sx + 1, 116, 9, 1); rect(c, MAG.mid, sx, 119, 11, 1)
  }
}
function drawArcade(c: Ctx) {
  const [x0, x1] = CX.arcade
  rect(c, '#110c28', x0, FLOOR_TOP, x1 - x0, FLOOR_BOT - FLOOR_TOP)
  const rnd = mulberry32(5)
  for (let i = 0; i < 40; i++) { // trilhas de circuito no carpete
    const x = x0 + 4 + Math.floor(rnd() * (x1 - x0 - 12)), y = FLOOR_TOP + 4 + Math.floor(rnd() * (FLOOR_BOT - FLOOR_TOP - 12)), len = 6 + Math.floor(rnd() * 16)
    const col = pick(['#1c1546', '#241a58', VIO.dk, CYAN.dk], Math.floor(rnd() * 4))
    if (rnd() < 0.5) { rect(c, col, x, y, len, 1); rect(c, col, x + len, y - 1, 3, 3) } else { rect(c, col, x, y, 1, len); rect(c, col, x - 1, y + len, 3, 3) }
  }
  // tela-anúncio na parede
  rect(c, S.void, 250, 33, 96, 21); rect(c, '#0b0820', 251, 34, 94, 19); frame(c, VIO.mid, 251, 34, 94, 19)
  halo(c, VIO.mid, 251, 34, 94, 19, 4, 0.05)
  for (let i = 0; i < 8; i++) rect(c, pick([MAG, CYAN, VIO], i).dk, 253 + i * 11, 36, 10, 15)
  c.save(); c.textAlign = 'center'; c.font = `bold 9px ${MONO}`; c.fillStyle = CYAN.mid; c.fillText('PRESS START', 298, 47); c.restore()
  // fliperamas
  ARCADE_X.forEach((ax, i) => {
    const neon = pick([MAG, CYAN, AMB, GRN], i * 3 + 1)
    veil(c, neon.mid, 0.1, ax - 1, 96, 24, 4)
    rect(c, S.void, ax - 1, 58, 24, 38); rect(c, S.s2, ax, 59, 22, 36); rect(c, S.s3, ax, 59, 3, 36); rect(c, S.s1, ax + 19, 59, 3, 36)
    rect(c, neon.dk, ax + 1, 60, 20, 6); rect(c, neon.mid, ax + 2, 61, 18, 4); rect(c, neon.hi, ax + 4, 62, 6, 1) // frontão
    rect(c, S.void, ax + 3, 68, 16, 13); rect(c, '#07121c', ax + 4, 69, 14, 11) // tela (o `Live` anima)
    rect(c, S.s4, ax + 2, 82, 18, 4); rect(c, S.s5, ax + 2, 82, 18, 1)
    rect(c, S.void, ax + 6, 83, 2, 2); rect(c, MAG.mid, ax + 10, 83, 2, 2); rect(c, CYAN.mid, ax + 14, 83, 2, 2) // joystick + botões
    rect(c, S.ink, ax + 2, 86, 18, 9); rect(c, neon.lo, ax + 2, 90, 18, 1)
    halo(c, neon.mid, ax, 59, 22, 36, 2, 0.04)
  })
  // sofá neon + mesa holográfica
  veil(c, VIO.mid, 0.1, 244, 128, 48, 4)
  rect(c, S.void, 245, 108, 46, 20); rect(c, '#3a1e78', 246, 109, 44, 8); rect(c, '#5430a8', 246, 109, 44, 2)
  rect(c, '#2c1660', 246, 117, 44, 9); rect(c, '#4b2a96', 250, 119, 36, 5); rect(c, MAG.mid, 246, 126, 44, 1)
  rect(c, '#2c1660', 246, 111, 3, 14); rect(c, '#2c1660', 287, 111, 3, 14)
  veil(c, CYAN.mid, 0.1, 318, 126, 38, 3)
  rect(c, S.void, 319, 112, 36, 14); rect(c, S.s3, 320, 113, 34, 6); rect(c, S.s5, 320, 113, 34, 1); rect(c, S.s1, 320, 119, 34, 6); rect(c, CYAN.mid, 322, 124, 30, 1)
  rect(c, CYAN.dk, 332, 114, 10, 3); rect(c, CYAN.lo, 334, 115, 6, 1) // projetor
}
const ARCADE_X = [238, 262, 286, 310]
function drawPods(c: Ctx) {
  const [x0, x1] = CX.pods
  rect(c, '#101828', x0, FLOOR_TOP, x1 - x0, FLOOR_BOT - FLOOR_TOP)
  for (let y = FLOOR_TOP; y < FLOOR_BOT; y += 12) { rect(c, '#18233a', x0, y, x1 - x0, 1); for (let x = x0 + (y % 24 ? 6 : 0); x < x1; x += 12) rect(c, '#18233a', x, y, 1, 12) }
  rect(c, CYAN.dk, x0 + 4, 118, x1 - x0 - 8, 1); rect(c, CYAN.dk, x0 + 4, 136, x1 - x0 - 8, 1) // trilha guia
  POD_X.forEach((px, i) => {
    rect(c, S.void, px - 1, 44, 30, 54)
    rect(c, S.s3, px, 45, 28, 6); rect(c, S.s5, px, 45, 28, 1); rect(c, S.s2, px, 51, 28, 44)
    rect(c, S.void, px + 3, 55, 22, 36); rect(c, '#14305a', px + 4, 56, 20, 34) // porta fosca
    for (let r = 0; r < 34; r += 2) rect(c, r < 16 ? '#1a4474' : '#143a66', px + 4, 56 + r, 20, 1)
    rect(c, CYAN.lo, px + 6, 58, 2, 28); veil(c, '#ffffff', 0.12, px + 9, 58, 1, 28)
    rect(c, S.s5, px + 24, 70, 1, 6) // puxador
    rect(c, S.void, px + 10, 47, 8, 3); rect(c, CYAN.dk, px + 11, 48, 6, 1) // luz de status (o `Live` pulsa)
    rect(c, S.s3, px - 1, 92, 30, 4); rect(c, S.s4, px - 1, 92, 30, 1)
    c.save(); c.textAlign = 'center'; c.font = `bold 6px ${MONO}`; c.fillStyle = S.s6; c.fillText(`0${i + 1}`, px + 14, 95); c.restore()
    veil(c, CYAN.mid, 0.08, px, 96, 28, 4)
    halo(c, CYAN.mid, px + 3, 55, 22, 36, 2, 0.04)
  })
}
const POD_X = [372, 404, 436]

function drawCommonScene(c: Ctx, scene: CommonScene) {
  const { width } = scene
  const left = 8, right = width - 8
  // faixa do letreiro (título e relógio são do `Live`)
  rect(c, S.void, left, 8, right - left, 20); rect(c, S.deep, left + 1, 9, right - left - 2, 18)
  rect(c, S.s4, left, 8, right - left, 1); rect(c, CYAN.lo, left, 27, right - left, 1)
  halo(c, CYAN.mid, left + 10, 12, 190, 12, 3, 0.03)
  rect(c, S.ink, 326, 11, 132, 14); frame(c, MAG.lo, 326, 11, 132, 14)
  // parede
  wallFace(c, left, 28, right - left, 32, 91)
  drawHall(c); drawRamen(c); drawArcade(c); drawPods(c)
  // divisórias de vidro entre as áreas
  for (const dx of [108, 228, 364]) {
    rect(c, S.void, dx, FLOOR_TOP, 4, 46); rect(c, S.s3, dx + 1, FLOOR_TOP, 2, 44); rect(c, CYAN.lo, dx + 1, FLOOR_TOP + 44, 2, 2)
    veil(c, CYAN.mid, 0.12, dx + 1, FLOOR_TOP, 2, 44)
  }
  // moldura inferior e rótulos
  southWall(c, left, FLOOR_BOT, right - left)
}
const AREA_LABEL_X = [58, 170, 298, 420]
function areaLabels(c: Ctx, names: readonly string[]) {
  c.save(); c.textAlign = 'center'; c.font = `bold 9px ${MONO}`
  names.forEach((name, i) => {
    const t = name.toUpperCase(), w = Math.ceil(c.measureText(t).width) + 10, x = AREA_LABEL_X[i], col = pick([CYAN, MAG, VIO, GRN], i)
    veil(c, S.void, 0.75, x - (w >> 1), 136, w, 12); frame(c, col.lo, x - (w >> 1), 136, w, 12)
    c.fillStyle = col.mid; c.fillText(t, x, 145)
  })
  c.restore()
}

// ------------------------------------------------------------------------------------------------ vivo (áreas comuns)
let clockMinute = -1
let clockText = ''
function clockOf(date: Date): string {
  const key = date.getHours() * 60 + date.getMinutes()
  if (key !== clockMinute) { clockMinute = key; clockText = `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}` }
  return clockText
}
const LABELS = {
  title: 'GEPPETTO · NEON HUB',
  aria: 'Torre cyberpunk à noite com uma sala por sessão, hall com elevador, bar de ramen, arcade e cápsulas',
  empty: 'Nenhuma sessão em andamento',
  areas: { lobby: 'Hall', breakRoom: 'Bar de ramen', lounge: 'Arcade', restrooms: 'Cápsulas' },
  activity: { type: 'Codando', attention: 'Precisa de você', coffee: 'Pausa / ramen', wait: 'Aguardando', leave: 'Saindo', rain: 'Falhou' },
}

function commonLive(c: Ctx, { time, reduced, date }: LiveFrame) {
  c.textAlign = 'left'; c.font = `bold 11px ${MONO}`
  // título em neon: o tubo falha de vez em quando (cobre com a cor do fundo da faixa)
  c.fillStyle = CYAN.mid; c.fillText(LABELS.title, 22, 22)
  c.fillStyle = CYAN.hi; c.fillText(LABELS.title.slice(0, 8), 22, 22)
  if (!reduced && flicker(time, 3, 5200, 320)) veil(c, S.deep, 0.78, 20, 12, 150, 13)
  c.font = `bold 10px ${MONO}`; c.textAlign = 'right'; c.fillStyle = MAG.mid
  c.fillText(`NEON ${clockOf(date)}`, 452, 22)
  // letreiro RAMEN falhando
  if (!reduced && flicker(time, 11, 4300, 420)) veil(c, '#240c28', 0.8, 163, 36, 46, 12)
  // elevador: seta de andar + fresta que respira
  const step = Math.floor(time / 700)
  for (let i = 0; i < 3; i++) rect(c, reduced || (step % 3) === i ? CYAN.mid : CYAN.dk, 29 + i * 8, 33, 5, 1)
  rect(c, reduced || Math.floor(time / 1200) % 2 ? CYAN.mid : CYAN.lo, 37, 37, 1, 23)
  // janela do hall
  windowLive(c, HALL_WINDOW, 77, time, reduced)
  // holograma do hall: placa girando sobre o disco do piso
  const spin = reduced ? 0.6 : time / 520, wd = Math.max(1, Math.round(Math.abs(Math.cos(spin)) * 9)), bob = reduced ? 0 : Math.round(Math.sin(time / 600))
  c.save(); c.globalAlpha = 0.14; c.fillStyle = CYAN.mid; c.fillRect(54, 92, 8, 25); c.restore()
  rect(c, CYAN.mid, 58 - (wd >> 1), 98 + bob, wd, 12); rect(c, CYAN.hi, 58 - (wd >> 1), 98 + bob, wd, 1); rect(c, MAG.mid, 58 - (wd >> 1), 104 + bob, wd, 1)
  // tela do balcão
  const bars = reduced ? 3 : Math.floor(time / 300) % 4
  for (let i = 0; i < 4; i++) rect(c, i === bars ? CYAN.hi : CYAN.lo, 87, 88 + i * 2, 3 + ((i * 5 + bars * 3) % 8), 1)
  // vapor sobre as tigelas
  if (!reduced) {
    c.fillStyle = 'rgba(232,226,255,0.42)'
    for (const [bi, bx] of [133, 166, 200].entries()) for (let k = 0; k < 3; k++) {
      const rise = (time / 170 + k * 4 + bi * 3) % 12
      c.fillRect(bx + 3 + k * 3 + Math.round(Math.sin(time / 600 + k + bi)), 87 - Math.floor(rise), 1, 2)
    }
  }
  // telas dos fliperamas
  ARCADE_X.forEach((ax, i) => {
    const t = reduced ? 700 * (i + 1) : time
    const phase = Math.floor(t / (160 + i * 40)), bx = ax + 5 + (phase * 3) % 11, neon = pick([MAG, CYAN, AMB, GRN], i * 3 + 1)
    rect(c, neon.mid, bx, 70 + (phase % 7), 3, 2); rect(c, pick(NEONS, phase + i).lo, ax + 5 + (i * 4 + phase * 5) % 11, 77, 4, 1)
    rect(c, CYAN.hi, ax + 5 + ((phase * 7 + i) % 12), 74 + (i % 3), 1, 1)
  })
  // anúncio do arcade piscando
  if (!reduced && Math.floor(time / 600) % 2) veil(c, '#0b0820', 0.9, 252, 40, 92, 9)
  // mesa holográfica
  const pulse = reduced ? 1 : 1 + Math.floor(Math.abs(Math.sin(time / 500)) * 4)
  c.save(); c.globalAlpha = 0.2; c.fillStyle = CYAN.mid; c.fillRect(336 - pulse * 2, 96, pulse * 4, 18); c.restore()
  rect(c, CYAN.hi, 336 - pulse, 96 + (reduced ? 0 : Math.round(Math.sin(time / 400))), pulse * 2, 1)
  // status das cápsulas: livre (verde) / ocupada (vermelho pulsando)
  POD_X.forEach((px, i) => {
    const busy = ih(i, 9) % 2 === 0, on = reduced || Math.floor(time / 500 + i) % 3 !== 0
    rect(c, busy ? (on ? '#ff4a5a' : '#6a1a22') : GRN.mid, px + 11, 48, 6, 1)
  })
}

// ------------------------------------------------------------------------------------------------ vivo (sala)
function roomLive(c: Ctx, room: RoomScene, lit: boolean, { time, reduced }: LiveFrame) {
  const { y, h, seed } = room, fx = fixtures(y, h)
  for (const wr of roomWindows(y)) windowLive(c, wr, seed, time, reduced)
  ledsLive(c, y, time, reduced, seed)
  // placa do nome: LED de "online"
  rect(c, reduced || Math.floor(time / 800) % 2 ? GRN.mid : GRN.lo, 254, y + 9, 3, 3)
  // porta: LED de status e feixe de leitura que desce pelo vão
  const { portal } = fx
  rect(c, reduced || Math.floor(time / 450) % 2 ? GRN.mid : GRN.lo, portal.x + 3, portal.y + 2, 4, 2)
  if (!reduced) { c.fillStyle = 'rgba(44,243,255,0.5)'; c.fillRect(portal.x + 5, portal.y + 7 + Math.floor((time / 80) % 22), 7, 1) }
  // painel da luz
  const k = fx.console
  rect(c, '#06121d', k.x + 2, k.y + 3, k.w - 4, 10)
  if (lit && room.room.open) {
    rect(c, AMB.mid, k.x + 6, k.y + 4, 4, 1); rect(c, AMB.mid, k.x + 5, k.y + 5, 6, 3); rect(c, AMB.hi, k.x + 6, k.y + 5, 2, 1)
    rect(c, AMB.lo, k.x + 6, k.y + 8, 4, 1); rect(c, S.s6, k.x + 7, k.y + 9, 2, 2); rect(c, GRN.mid, k.x + 12, k.y + 11, 2, 1)
  } else {
    rect(c, S.s3, k.x + 6, k.y + 4, 4, 1); rect(c, S.s3, k.x + 5, k.y + 5, 6, 3); rect(c, S.s2, k.x + 6, k.y + 8, 4, 1); rect(c, S.s4, k.x + 7, k.y + 9, 2, 2)
    rect(c, reduced || Math.floor(time / 400) % 2 ? '#ff4a5a' : '#6a1a22', k.x + 12, k.y + 11, 2, 1)
  }
  // terminais: só quem está presente (a estação existe) e trabalhando/pedindo atenção
  for (const r of room.room.residents) {
    const p = room.stations.get(r.id)
    if (!p) continue
    if (r.activity === 'type' || r.activity === 'attention') screensLive(c, p, r.activity, hashOf(r.id), time, reduced)
  }
  // luz apagada / apagando: véu escuro sobre o interior
  if (!lit) veil(c, '#03020c', 0.55, BAY_LEFT, y + WALL_FACE, ROOM_RIGHT - BAY_LEFT, h - WALL_FACE)
  else if (!room.room.open) veil(c, '#03020c', 0.3, BAY_LEFT, y + WALL_FACE, ROOM_RIGHT - BAY_LEFT, h - WALL_FACE)
}

// ------------------------------------------------------------------------------------------------ roupa
const NEON_HAIR = [CYAN.mid, MAG.mid, VIO.mid, GRN.mid, AMB.mid]
const TECHWEAR = ['#35306e', '#2c4a7a', '#4d2a76', '#27585f', '#5a2a5e']
function dress(base: Appearance, who: { id: string; principal: boolean }): Appearance {
  const h = art.hash32(who.id), accent = pick(NEON_HAIR, h >> 3)
  return {
    ...base,
    top: pick(TECHWEAR, h >> 7), topAccent: accent, bottom: '#1c1840', shoes: '#0d0b20',
    hair: (h >> 11) % 3 === 0 ? accent : base.hair,
    accessory: who.principal ? 'sunglasses' : base.accessory === 'none' ? 'headphones' : base.accessory,
    accessoryColor: who.principal ? MAG.mid : accent,
  }
}

export const cyberpunkTheme: OfficeTheme = {
  id: 'cyberpunk',
  name: 'Cyberpunk',
  description: 'Torre noturna com neon, chuva, terminais e bar de ramen.',
  labels: LABELS,
  palette: { backdrop: '#0b0818', ink: '#8ef3ff', caption: '#a79bd6', bubble: '#1a1240', bubbleText: '#ff7ad9', rainCloud: '#4d4a8a', rainDrop: '#46e0ff' },
  // Noite fixa; o tom devolve o azul-violeta que a lâmpada quente de interior (244,220,184) tiraria.
  lighting: { mode: 'fixed', fixedHour: 23, tint: [176, 196, 255] },
  layout: CYBER_LAYOUT,
  dress,
  drawCommon(c, scene) {
    c.save(); c.imageSmoothingEnabled = false
    drawCommonScene(c, scene)
    areaLabels(c, [LABELS.areas.lobby, LABELS.areas.breakRoom, LABELS.areas.lounge, LABELS.areas.restrooms])
    c.restore()
  },
  drawRoom(c, room) { c.save(); c.imageSmoothingEnabled = false; drawRoomShell(c, room); c.restore() },
  drawStation(c, { x, y, resident }) { c.save(); drawTerminal(c, x, y, resident.principal, art.hash32(resident.id) % 7); c.restore() },
  drawCommonLive: commonLive,
  drawRoomLive: roomLive,
}
