"""
Gera a arte de fundo do instalador .dmg do macOS: packaging/dmg/background.png (660x420 px, 72 dpi) e
packaging/dmg/background@2x.png (1320x840 px, 144 dpi). O tema é um teatro de marionetes: o Geppetto.app
é a marionete pendurada por fios num controle (cruzeta) de madeira, e o usuário a leva pelo palco até Applications.

Pillow é necessário SÓ para este script e NÃO está no requirements.txt: os PNGs gerados são versionados no
repositório, então o build normal não precisa dele. Para regerar (num venv descartável, fora do repo):

    python3 -m venv /tmp/geppetto-art-venv
    /tmp/geppetto-art-venv/bin/python -m pip install pillow
    /tmp/geppetto-art-venv/bin/python packaging/make_dmg_background.py [--preview DIR]

Tudo é desenhado geometricamente num master de 4 px por ponto (2640x1680), sem imagens externas: o @2x sai do
master reduzido com LANCZOS e o 1x idem (o @2x NÃO é ampliação do 1x). Só o texto depende de fontes do sistema
macOS (com lista de alternativas e fallback para a fonte padrão do Pillow).

O contrato de layout (WINDOW, ICON_SIZE, posições dos ícones) é o mesmo usado pelo `dmgbuild` em
packaging/build.py: não altere sem alterar lá.

Autoverificação: o Finder escreve o nome de cada ícone em preto (modo claro) ou branco (modo escuro) sobre o
fundo, então atrás de cada nome há uma plaquinha de madeira de luminância relativa WCAG uniforme (0,16 a 0,20),
que dá contraste >= 4,2:1 com ambas as cores. O script mede a luminância média dessas áreas nos PNGs gerados e
termina com exit code 1 se alguma sair da faixa.

--preview DIR grava preview-light.png e preview-dark.png (fundo @2x + ícones reais + nomes do Finder simulados).
A prévia é só para conferência visual e não deve ser versionada.
"""

import argparse
import math
import random
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

# --- Contrato de layout (em pontos; origem no canto superior esquerdo) -------------------------------------
WINDOW = (660, 420)
ICON_SIZE = 128
APP_POS = (170, 230)  # centro do Geppetto.app
APPS_POS = (490, 230)  # centro do atalho Applications
LABEL_TOP, LABEL_BOTTOM = 298, 322  # faixa onde o Finder escreve os nomes
PLAQUE_W, PLAQUE_H = 154, 30  # plaquinha atrás de cada nome (y 295-325)
PLAQUE_Y0 = 295
LUM_MIN, LUM_MAX = 0.16, 0.20  # faixa de luminância relativa WCAG exigida para a área dos nomes

# --- Parâmetros de renderização ------------------------------------------------------------------------------
S = 4  # pixels do master por ponto
OUT_DIR = Path(__file__).with_name("dmg")
ICNS = Path(__file__).with_name("geppetto.icns")
APPS_ICNS = Path("/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/ApplicationsFolderIcon.icns")

TITLE = "GEPPETTO"
CAPTION = "Arraste o Geppetto até a pasta Applications para instalar"

# Paleta
WALL_TOP = (12, 15, 24)
WALL_BOTTOM = (22, 28, 44)
VELVET_DARK = (52, 8, 22)
VELVET_MID = (112, 20, 42)
VELVET_LIGHT = (176, 46, 68)
GOLD = (222, 180, 92)
GOLD_LIGHT = (255, 230, 160)
GOLD_DARK = (140, 98, 36)
CREAM = (244, 233, 208)
BLUE = (94, 168, 255)  # #5ea8ff, destaque do app
WOOD_PLAQUE = (155, 108, 68)  # média da plaquinha (calibrada para L ~ 0,18)
FLOOR_HORIZON = 330

FONT_TITLE = [
    ("/System/Library/Fonts/Supplemental/Copperplate.ttc", 0),
    ("/System/Library/Fonts/Supplemental/Didot.ttc", 0),
    ("/System/Library/Fonts/Supplemental/Baskerville.ttc", 0),
    ("/System/Library/Fonts/Supplemental/Georgia.ttf", 0),
]
FONT_BODY = [
    ("/System/Library/Fonts/HelveticaNeue.ttc", 0),
    ("/System/Library/Fonts/Avenir Next.ttc", 0),
    ("/System/Library/Fonts/SFNS.ttf", 0),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
    ("/System/Library/Fonts/Supplemental/Verdana.ttf", 0),
]


def px(v: float) -> int:
    return int(round(v * S))


def lerp(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(len(a)))


def mix(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(round(c1[i] + (c2[i] - c1[i]) * t)) for i in range(3))


def load_font(candidates, size_pt: float, scale: int = S):
    size = max(1, int(round(size_pt * scale)))
    for path, index in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size, index=index)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size)
    except TypeError:  # Pillow antigo sem o parâmetro de tamanho
        return ImageFont.load_default()


# --- Primitivas ---------------------------------------------------------------------------------------------
def vgradient(w, h, top, bottom) -> Image.Image:
    mask = Image.linear_gradient("L").resize((w, h), Image.BILINEAR)
    top, bottom = tuple(int(c) for c in top), tuple(int(c) for c in bottom)
    return Image.composite(Image.new("RGB", (w, h), bottom), Image.new("RGB", (w, h), top), mask)


def new_mask(size):
    return Image.new("L", size, 0)


def paint(canvas: Image.Image, color, mask: Image.Image, opacity: float = 1.0) -> None:
    """Pinta `color` sobre o canvas (RGB) com a máscara L (e opacidade global)."""
    if opacity < 1.0:
        mask = mask.point(lambda v: int(v * opacity))
    canvas.paste(Image.new("RGB", canvas.size, color), (0, 0), mask)


def glow(canvas, cx, cy, rx, ry, color, strength=1.0, power=1.6) -> None:
    """Brilho radial suave (elipse) centrado em (cx, cy) pt, que decai até zero na borda."""
    w, h = px(2 * rx), px(2 * ry)
    # radial_gradient vale 181 no meio da borda (e 255 só nos cantos): normaliza para zerar exatamente na borda
    base = Image.radial_gradient("L").resize((w, h), Image.BICUBIC)
    base = base.point(lambda v: int(255 * max(0.0, 1.0 - v / 181.0) ** power * strength))
    m = new_mask(canvas.size)
    m.paste(base, (px(cx - rx), px(cy - ry)))
    paint(canvas, color, m)


def blurred(mask: Image.Image, radius_pt: float) -> Image.Image:
    return mask.filter(ImageFilter.GaussianBlur(radius_pt * S))


def smooth_interp(points, y):
    """Interpolação suave (cosseno) entre pontos (y, valor) ordenados por y."""
    if y <= points[0][0]:
        return points[0][1]
    for (y0, v0), (y1, v1) in zip(points, points[1:]):
        if y <= y1:
            t = (y - y0) / (y1 - y0)
            t = (1 - math.cos(math.pi * t)) / 2
            return v0 + (v1 - v0) * t
    return points[-1][1]


def text_tracked(draw, xy, text, font, fill, tracking_px=0.0, anchor="ls"):
    """Texto com espaçamento entre letras; xy é o centro horizontal e a linha de base."""
    widths = [font.getlength(ch) for ch in text]
    total = sum(widths) + tracking_px * (len(text) - 1)
    x = xy[0] - total / 2
    for ch, w in zip(text, widths):
        draw.text((x, xy[1]), ch, font=font, fill=fill, anchor="ls")
        x += w + tracking_px
    return total


# --- Camadas ------------------------------------------------------------------------------------------------
def draw_wall(img: Image.Image) -> None:
    W, H = img.size
    wall = vgradient(W, px(FLOOR_HORIZON + 8), WALL_TOP, WALL_BOTTOM)
    img.paste(wall, (0, 0))
    # Papel de parede do cenário: listras verticais quase invisíveis (veludo azul-noite).
    stripes = new_mask(img.size)
    d = ImageDraw.Draw(stripes)
    for x in range(0, 660, 22):
        d.rectangle((px(x), 0, px(x + 11), px(FLOOR_HORIZON)), fill=255)
    paint(img, (60, 80, 120), blurred(stripes, 1.5), 0.07)


def spotlights(img: Image.Image) -> None:
    """Cones de luz e halos atrás dos ícones. O halo deixa o ícone escuro destacado."""
    for (cx, cy), tint, warm in ((APP_POS, (170, 205, 255), False), (APPS_POS, (255, 214, 140), True)):
        # cone: do foco (acima da sanefa) até o piso
        cone = new_mask(img.size)
        d = ImageDraw.Draw(cone)
        d.polygon([(px(cx - 14), px(30)), (px(cx + 14), px(30)), (px(cx + 140), px(FLOOR_HORIZON + 12)), (px(cx - 140), px(FLOOR_HORIZON + 12))], fill=255)
        fade = ImageOps.invert(Image.linear_gradient("L")).resize(img.size, Image.BILINEAR).point(lambda v: int(255 * (v / 255) ** 1.3))
        fade = ImageChops.multiply(fade, Image.linear_gradient("L").resize(img.size, Image.BILINEAR).point(lambda v: min(255, 140 + v)))
        cone = ImageChops.multiply(blurred(cone, 7), Image.new("L", img.size, 255))
        paint(img, tint, cone, 0.20)
        # halo logo atrás do ícone (a parte visível é o anel fora do quadrado de 128 pt)
        glow(img, cx, cy, 128, 118, tint, 0.85, 1.7)
        glow(img, cx, cy, 82, 82, (255, 250, 238) if warm else (235, 245, 255), 0.34, 1.4)
        # poça de luz no piso
        glow(img, cx, FLOOR_HORIZON + 22, 130, 22, tint, 0.55, 1.5)


def curtain_edge_points():
    # (y, largura da cortina em pt): afunila no laço (y~250) e abre de novo até o piso
    return [(0, 90), (110, 82), (190, 66), (252, 50), (300, 60), (352, 74)]


def draw_curtain(img: Image.Image, side: str) -> None:
    W, H = img.size
    pts = curtain_edge_points()
    y_end = 352
    # máscara da silhueta
    sil = new_mask(img.size)
    d = ImageDraw.Draw(sil)
    outline = [(0, 0)]
    for yp in range(0, y_end + 1, 2):
        outline.append((smooth_interp(pts, yp), yp))
    outline.append((0, y_end))
    if side == "right":
        outline = [(660 - x, y) for x, y in outline]
    d.polygon([(px(x), px(y)) for x, y in outline], fill=255)
    # sombra projetada no cenário
    sh = ImageChops.offset(sil, px(-7) if side == "right" else px(7), 0)
    paint(img, (0, 0, 0), blurred(sh, 9), 0.7)
    # veludo: pregas que seguem a silhueta (período proporcional à largura em cada altura)
    box = (0, 0, px(96), px(y_end))
    bw, bh = box[2], box[3]
    cur = Image.new("RGB", (bw, bh))
    data = []
    nfolds = 6.5
    for y in range(bh):
        ypt = y / S
        edge = smooth_interp(pts, ypt)
        sway = 0.04 * math.sin(ypt / 33.0)
        vshade = 0.78 + 0.22 * min(1.0, ypt / 70.0)  # sombra da sanefa no topo
        vshade *= 1.0 - 0.18 * max(0.0, (ypt - 300) / 52.0)  # escurece perto do piso
        row = []
        for x in range(bw):
            xpt = x / S
            u = xpt / edge + sway
            b = 0.5 + 0.5 * math.cos(2 * math.pi * nfolds * u + 0.6)
            b = b ** 1.5
            # brilho concentrado no meio da cortina, escuro nas bordas
            glossy = 0.75 + 0.25 * math.cos(math.pi * (xpt / edge - 0.55))
            t = max(0.0, min(1.0, b * glossy * vshade))
            if t < 0.5:
                c = lerp(VELVET_DARK, VELVET_MID, t * 2)
            else:
                c = lerp(VELVET_MID, VELVET_LIGHT, (t - 0.5) * 2)
            row.append((int(c[0]), int(c[1]), int(c[2])))
        data.extend(row)
    cur.putdata(data)
    layer = Image.new("RGB", img.size, VELVET_MID)
    layer.paste(cur, (0, 0))
    if side == "right":
        layer = ImageOps.mirror(layer)
    # borda interna levemente iluminada (acabamento da dobra)
    img.paste(layer, (0, 0), sil)
    rim = ImageChops.subtract(sil, ImageChops.offset(sil, px(-1.6) if side == "left" else px(1.6), 0))
    paint(img, (255, 150, 160), blurred(rim, 0.5), 0.35)
    # laço dourado (tieback) com borla
    ty = 250
    edge = smooth_interp(pts, ty)
    band = new_mask(img.size)
    d = ImageDraw.Draw(band)
    x0, x1 = -4, edge + 3
    cord = [(px(x0), px(ty - 4)), (px(x1), px(ty - 3)), (px(x1 + 3), px(ty + 3)), (px(x0), px(ty + 6))]
    if side == "right":
        cord = [(px(660) - x, y) for x, y in cord]
    d.polygon(cord, fill=255)
    gold = vgradient(img.size[0], img.size[1], GOLD_LIGHT, GOLD_DARK)
    ex = edge + 3
    ex = 660 - ex if side == "right" else ex
    img.paste(gold, (0, 0), band)
    # borla
    tassel = new_mask(img.size)
    d = ImageDraw.Draw(tassel)
    tx = ex
    d.ellipse((px(tx - 3.2), px(ty + 1), px(tx + 3.2), px(ty + 7.4)), fill=255)
    for k in range(-3, 4):
        d.line((px(tx + k * 0.9), px(ty + 7), px(tx + k * 1.3), px(ty + 25)), fill=255, width=px(0.9))
    img.paste(gold, (0, 0), tassel)
    # bainha dourada no pé
    hem = new_mask(img.size)
    d = ImageDraw.Draw(hem)
    hem_pts = [(0, y_end - 3), (smooth_interp(pts, y_end), y_end - 3), (smooth_interp(pts, y_end), y_end + 1), (0, y_end + 1)]
    if side == "right":
        hem_pts = [(660 - x, y) for x, y in hem_pts]
    d.polygon([(px(x), px(y)) for x, y in hem_pts], fill=255)
    img.paste(gold, (0, 0), hem)


def valance_edge(x: float) -> float:
    """Borda inferior da sanefa em pt: festões (arcos) de 66 pt, pontas em y=38."""
    seg = 66.0
    t = (x % seg) / seg
    return 38 + 17 * math.sin(math.pi * t) ** 0.85


def draw_valance(img: Image.Image) -> None:
    W, H = img.size
    top_h = 62
    sil = new_mask(img.size)
    d = ImageDraw.Draw(sil)
    outline = [(0, 0), (660, 0)]
    for xi in range(660, -1, -1):
        outline.append((xi, valance_edge(xi)))
    d.polygon([(px(x), px(y)) for x, y in outline], fill=255)
    # sombra no cenário
    sh = ImageChops.offset(sil, 0, px(5))
    paint(img, (0, 0, 0), blurred(sh, 7), 0.75)
    # veludo da sanefa: cada festão "estufa" no meio
    bw, bh = W, px(top_h)
    layer = Image.new("RGB", (bw, bh))
    data = []
    for y in range(bh):
        ypt = y / S
        for x in range(bw):
            xpt = x / S
            seg = 66.0
            t = (xpt % seg) / seg
            bulge = math.sin(math.pi * t) ** 1.2
            fold = 0.5 + 0.5 * math.cos(2 * math.pi * (xpt % seg) / 7.3 + 1.1)
            edge = valance_edge(xpt)
            lower = max(0.0, min(1.0, (ypt - 26) / max(1.0, edge - 26)))
            v = (0.25 + 0.55 * bulge) * (0.7 + 0.3 * fold) * (1.0 - 0.35 * lower ** 2)
            v = max(0.0, min(1.0, v))
            if v < 0.5:
                c = lerp(VELVET_DARK, VELVET_MID, v * 2)
            else:
                c = lerp(VELVET_MID, VELVET_LIGHT, (v - 0.5) * 2)
            data.append((int(c[0]), int(c[1]), int(c[2])))
    layer.putdata(data)
    full = Image.new("RGB", img.size, VELVET_MID)
    full.paste(layer, (0, 0))
    img.paste(full, (0, 0), sil)
    gold = vgradient(W, H, GOLD_LIGHT, GOLD_DARK)
    # sarrafo dourado no topo e galão (passamanaria) sob o título
    trim = new_mask(img.size)
    d = ImageDraw.Draw(trim)
    d.rectangle((0, 0, W, px(3)), fill=255)
    d.rectangle((0, px(30.5), W, px(33.5)), fill=255)
    img.paste(gold, (0, 0), trim)
    for xi in range(3, 660, 8):  # losangos do galão
        dm = new_mask(img.size)
        ImageDraw.Draw(dm).polygon([(px(xi), px(29.5)), (px(xi + 2.4), px(32)), (px(xi), px(34.5)), (px(xi - 2.4), px(32))], fill=255)
        paint(img, GOLD_LIGHT, dm)
    # filete dourado seguindo os festões
    line = new_mask(img.size)
    d = ImageDraw.Draw(line)
    pts = [(px(x / 2), px(valance_edge(x / 2))) for x in range(0, 1321)]
    d.line(pts, fill=255, width=px(2.0), joint="curve")
    img.paste(gold, (0, 0), line)
    # franja: fios finos com contas
    fr = new_mask(img.size)
    d = ImageDraw.Draw(fr)
    x = 1.5
    while x < 660:
        e = valance_edge(x)
        d.line((px(x), px(e), px(x), px(e + 6.5)), fill=255, width=px(0.8))
        d.ellipse((px(x - 1.1), px(e + 5.8), px(x + 1.1), px(e + 8.0)), fill=255)
        x += 3.6
    img.paste(gold, (0, 0), fr)
    # luz sutil sobre cada festão
    for k in range(10):
        glow(img, 33 + 66 * k, 44, 30, 12, (255, 120, 140), 0.10, 1.4)


def draw_floor(img: Image.Image) -> None:
    W, H = img.size
    y0 = px(FLOOR_HORIZON)
    rnd = random.Random(7)
    floor = vgradient(W, H - y0, (92, 58, 34), (40, 24, 15))
    d = ImageDraw.Draw(floor)
    vx, vy = px(330), px(FLOOR_HORIZON - 175)  # ponto de fuga acima da linha do horizonte
    fh = H - y0
    # tábuas em perspectiva: linhas saindo do ponto de fuga
    n = 22
    for i in range(-n, n + 1):
        xh = px(330 + i * 17)
        # intersecção da reta (vx,vy)->(xh,y0) com a base
        t = (H - vy) / (y0 - vy)
        xb = vx + (xh - vx) * t
        tone = rnd.randint(-10, 10)
        xb2 = vx + (xh + px(17) - vx) * t
        poly = [(xh, 0), (xh + px(17), 0), (xb2, fh), (xb, fh)]
        base = (92 + tone, int(58 + tone * 0.6), int(34 + tone * 0.4))
        pm = new_mask((W, fh))
        ImageDraw.Draw(pm).polygon(poly, fill=255)
        shade = vgradient(W, fh, base, tuple(int(c * 0.55) for c in base))
        floor.paste(shade, (0, 0), pm)
        d.line((xh, 0, xb, fh), fill=(18, 10, 6), width=px(0.7))
    # emendas das tábuas (juntas transversais)
    for k in range(1, 6):
        yy = int(fh * (k / 6.0) ** 1.35)
        d.line((0, yy, W, yy), fill=(24, 14, 8), width=px(0.45))
    # veios sutis
    img.paste(floor, (0, y0))
    # meio-fio do palco: friso dourado escuro na linha do horizonte
    lip = new_mask(img.size)
    ImageDraw.Draw(lip).rectangle((0, y0 - px(3), W, y0 + px(1.5)), fill=255)
    paint(img, GOLD_DARK, lip, 0.9)
    hl = new_mask(img.size)
    ImageDraw.Draw(hl).rectangle((0, y0 - px(3), W, y0 - px(2)), fill=255)
    paint(img, GOLD_LIGHT, hl, 0.55)


def vignette(img: Image.Image) -> None:
    W, H = img.size
    v = Image.radial_gradient("L").resize((W, H), Image.BICUBIC)  # 0 no centro, 255 nos cantos
    v = v.point(lambda x: int(max(0, (x - 90)) * 1.55 * 0.62))
    paint(img, (0, 0, 0), v)


def draw_arrow(img: Image.Image) -> None:
    p0, c, p2 = (246.0, 206.0), (331.0, 108.0), (418.0, 208.0)

    def bez(t):
        a, b, e = (1 - t) ** 2, 2 * (1 - t) * t, t * t
        return (a * p0[0] + b * c[0] + e * p2[0], a * p0[1] + b * c[1] + e * p2[1])

    tan = (p2[0] - c[0], p2[1] - c[1])
    tl = math.hypot(*tan)
    tan = (tan[0] / tl, tan[1] / tl)
    head_len, head_w = 15.0, 13.0
    base = (p2[0] - tan[0] * head_len, p2[1] - tan[1] * head_len)
    # amostra por comprimento de arco
    samples = [bez(i / 600) for i in range(601)]
    acc = [0.0]
    for a, b in zip(samples, samples[1:]):
        acc.append(acc[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = acc[-1]
    dots = new_mask(img.size)
    d = ImageDraw.Draw(dots)
    step = 9.5
    dist = 0.0
    stop = total - head_len - 5
    while dist < stop:
        idx = min(range(len(acc)), key=lambda i: abs(acc[i] - dist))
        x, y = samples[idx]
        r = 1.5 + 1.4 * (dist / total)
        d.ellipse((px(x - r), px(y - r), px(x + r), px(y + r)), fill=255)
        dist += step
    head = new_mask(img.size)
    nx, ny = -tan[1], tan[0]
    ImageDraw.Draw(head).polygon(
        [(px(p2[0]), px(p2[1])), (px(base[0] + nx * head_w / 2), px(base[1] + ny * head_w / 2)), (px(base[0] - tan[0] * 2.5), px(base[1] - tan[1] * 2.5)), (px(base[0] - nx * head_w / 2), px(base[1] - ny * head_w / 2))],
        fill=255,
    )
    mark = ImageChops.lighter(dots, head)
    paint(img, (0, 0, 0), blurred(ImageChops.offset(mark, px(1), px(1.6)), 1.6), 0.55)  # sombra
    paint(img, BLUE, blurred(mark, 3.2), 0.65)  # brilho
    paint(img, BLUE, mark)
    paint(img, (210, 232, 255), blurred(ImageChops.offset(mark, 0, -px(0.5)).point(lambda v: v // 2), 0.4), 0.35)


def draw_puppet_control(img: Image.Image) -> None:
    cx = APP_POS[0]
    bar_y = 112.0
    wood_light, wood_dark = (205, 150, 92), (96, 58, 30)
    wood = vgradient(img.size[0], img.size[1], wood_light, wood_dark)
    string_targets = [cx - 48, cx - 24, cx, cx + 24, cx + 48]  # y = 167, dentro de [106, 234]
    string_starts = [cx - 58, cx - 29, cx, cx + 29, cx + 58]
    cord = new_mask(img.size)
    d = ImageDraw.Draw(cord)
    # fios (creme, ~1 pt)
    sm = new_mask(img.size)
    d2 = ImageDraw.Draw(sm)
    for xs, xt in zip(string_starts, string_targets):
        yb = bar_y + (3.0 if xs != cx else 0.0)
        d2.line((px(xs), px(yb), px(xt), px(167)), fill=255, width=px(1.05))
    # cordão superior até a sanefa
    d.line((px(cx), px(60), px(cx), px(bar_y - 2)), fill=255, width=px(1.7))
    # sombra suave de tudo
    paint(img, (0, 0, 0), blurred(ImageChops.offset(ImageChops.lighter(sm, cord), px(2), px(3)), 1.8), 0.5)
    paint(img, (238, 226, 196), cord)
    paint(img, CREAM, sm, 0.92)
    # pontas dos fios no ícone
    ends = new_mask(img.size)
    d = ImageDraw.Draw(ends)
    for xt in string_targets:
        d.ellipse((px(xt - 1.3), px(167 - 1.3), px(xt + 1.3), px(167 + 1.3)), fill=255)
    paint(img, CREAM, ends)
    # anel de latão onde o cordão se prende
    ring = new_mask(img.size)
    d = ImageDraw.Draw(ring)
    d.ellipse((px(cx - 3.2), px(bar_y - 12), px(cx + 3.2), px(bar_y - 5.6)), outline=255, width=px(1.3))
    img.paste(vgradient(img.size[0], img.size[1], GOLD_LIGHT, GOLD_DARK), (0, 0), ring)
    # cruzeta: barra principal + barra transversal em perspectiva
    bar = new_mask(img.size)
    d = ImageDraw.Draw(bar)
    d.rounded_rectangle((px(cx - 62), px(bar_y - 3.2), px(cx + 62), px(bar_y + 3.4)), radius=px(3.2), fill=255)
    cross = new_mask(img.size)
    d = ImageDraw.Draw(cross)
    d.polygon([(px(cx - 3.0), px(bar_y - 11)), (px(cx + 3.0), px(bar_y - 11)), (px(cx + 5.0), px(bar_y + 16)), (px(cx - 5.0), px(bar_y + 16))], fill=255)
    paint(img, (0, 0, 0), blurred(ImageChops.offset(ImageChops.lighter(bar, cross), px(2), px(3)), 2.0), 0.5)
    img.paste(wood, (0, 0), cross)
    paint(img, (60, 34, 16), cross, 0.35)
    img.paste(wood, (0, 0), bar)
    # realce e veio
    hi = ImageChops.subtract(bar, ImageChops.offset(bar, 0, px(1.4)))
    paint(img, (255, 214, 160), hi, 0.8)
    for k in range(-5, 6):
        xk = cx + k * 11
        dk = new_mask(img.size)
        ImageDraw.Draw(dk).ellipse((px(xk - 1.1), px(bar_y - 1.1), px(xk + 1.1), px(bar_y + 1.1)), fill=255)
        paint(img, (70, 40, 18), dk, 0.85)  # furos por onde passam os fios
    # fios que descem da barra transversal (cabeça) e das pontas
    # (já desenhados acima; furos marcam os pontos de saída)


def make_plaque(img: Image.Image, cx: float) -> None:
    x0, y0 = cx - PLAQUE_W / 2, PLAQUE_Y0
    box = (px(x0), px(y0), px(x0 + PLAQUE_W), px(y0 + PLAQUE_H))
    w, h = box[2] - box[0], box[3] - box[1]
    # sombra suave sob a tábua
    sh = new_mask(img.size)
    ImageDraw.Draw(sh).rounded_rectangle((box[0], box[1] + px(3), box[2], box[3] + px(3)), radius=px(3.5), fill=255)
    paint(img, (0, 0, 0), blurred(sh, 3.0), 0.7)
    # miolo: cor quase uniforme (média WOOD_PLAQUE) com veio horizontal bem sutil
    noise = Image.effect_noise((max(2, w // (S * 9)), h), 30).resize((w, h), Image.BICUBIC)
    noise = noise.point(lambda v: int(max(0, min(255, 128 + (v - 128) * 1.3))))
    light = tuple(min(255, c + 4) for c in WOOD_PLAQUE)
    dark = tuple(max(0, c - 4) for c in WOOD_PLAQUE)
    body = Image.composite(Image.new("RGB", (w, h), light), Image.new("RGB", (w, h), dark), noise)
    pm = new_mask((w, h))
    ImageDraw.Draw(pm).rounded_rectangle((0, 0, w - 1, h - 1), radius=px(3.5), fill=255)
    img.paste(body, (box[0], box[1]), pm)
    # friso: 2 pt de moldura (fora da área medida e do texto)
    fd = ImageDraw.Draw(img)
    fd.rounded_rectangle(box, radius=px(3.5), outline=(86, 56, 32), width=px(1.3))
    inner = (box[0] + px(1.3), box[1] + px(1.3), box[2] - px(1.3), box[3] - px(1.3))
    fd.rounded_rectangle(inner, radius=px(2.6), outline=(120, 82, 50), width=px(0.7))
    hi = new_mask(img.size)
    ImageDraw.Draw(hi).line((box[0] + px(4), box[1] + px(0.6), box[2] - px(4), box[1] + px(0.6)), fill=255, width=px(0.6))
    paint(img, (210, 160, 110), hi, 0.6)


def draw_texts(img: Image.Image) -> None:
    title_font = load_font(FONT_TITLE, 17)
    body_font = load_font(FONT_BODY, 13.5)
    sh = Image.new("L", img.size, 0)
    d = ImageDraw.Draw(sh)
    text_tracked(d, (px(330), px(24.5)), TITLE, title_font, 255, tracking_px=px(3.4))
    cap_y = 384
    wcap = body_font.getlength(CAPTION)
    d.text((px(330) - wcap / 2, px(cap_y)), CAPTION, font=body_font, fill=255, anchor="ls")
    paint(img, (0, 0, 0), blurred(ImageChops.offset(sh, px(0.6), px(1.4)), 1.6), 0.85)
    d = ImageDraw.Draw(img)
    text_tracked(d, (px(330), px(24.5)), TITLE, title_font, (246, 222, 156), tracking_px=px(3.4))
    d.text((px(330) - wcap / 2, px(cap_y)), CAPTION, font=body_font, fill=CREAM, anchor="ls")
    # filetes dourados ao lado da legenda
    ln = new_mask(img.size)
    dl = ImageDraw.Draw(ln)
    half = wcap / 2 / S + 14
    dl.line((px(330 - half - 46), px(cap_y - 4.5), px(330 - half), px(cap_y - 4.5)), fill=255, width=px(0.8))
    dl.line((px(330 + half), px(cap_y - 4.5), px(330 + half + 46), px(cap_y - 4.5)), fill=255, width=px(0.8))
    paint(img, GOLD, ln, 0.75)


# --- Montagem -----------------------------------------------------------------------------------------------
def build_master() -> Image.Image:
    img = Image.new("RGB", (WINDOW[0] * S, WINDOW[1] * S), WALL_TOP)
    draw_wall(img)
    spotlights(img)
    draw_floor(img)
    # a poça de luz precisa ficar sobre o piso
    for (cx, _), tint in ((APP_POS, (170, 205, 255)), (APPS_POS, (255, 214, 140))):
        glow(img, cx, FLOOR_HORIZON + 22, 130, 20, tint, 0.5, 1.5)
    draw_curtain(img, "left")
    draw_curtain(img, "right")
    draw_valance(img)
    vignette(img)
    draw_arrow(img)
    draw_puppet_control(img)
    for cx in (APP_POS[0], APPS_POS[0]):
        make_plaque(img, cx)
    draw_texts(img)
    return img


def export(master: Image.Image) -> tuple[Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    big = master.resize((WINDOW[0] * 2, WINDOW[1] * 2), Image.LANCZOS)
    small = master.resize(WINDOW, Image.LANCZOS)
    p1, p2 = OUT_DIR / "background.png", OUT_DIR / "background@2x.png"
    small.save(p1, dpi=(72, 72), optimize=True)
    big.save(p2, dpi=(144, 144), optimize=True)
    return p1, p2


def rel_lum(rgb) -> float:
    def lin(c):
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = rgb[:3]
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def verify_plaques(path: Path, scale: int) -> list[str]:
    """Mede a luminância relativa WCAG média da faixa dos nomes (x = centro ± 74 pt, y 298-322 pt)."""
    img = Image.open(path).convert("RGB")
    assert img.size == (WINDOW[0] * scale, WINDOW[1] * scale), f"{path.name}: tamanho {img.size}"
    errors = []
    for name, (cx, _) in (("Geppetto", APP_POS), ("Applications", APPS_POS)):
        box = (int((cx - 74) * scale), int(LABEL_TOP * scale), int((cx + 74) * scale), int(LABEL_BOTTOM * scale))
        region = img.crop(box)
        vals = [rel_lum(region.getpixel((x, y))) for y in range(region.height) for x in range(region.width)]
        mean = sum(vals) / len(vals)
        lo, hi = min(vals), max(vals)
        c_black, c_white = (mean + 0.05) / 0.05, 1.05 / (mean + 0.05)
        ok = LUM_MIN <= mean <= LUM_MAX
        print(
            f"  {path.name:<18} {name:<13} L média={mean:.4f} (min {lo:.3f}, max {hi:.3f})"
            f"  contraste preto={c_black:.2f} branco={c_white:.2f}  {'OK' if ok else 'FORA DA FAIXA'}"
        )
        if not ok:
            errors.append(f"{path.name}/{name}: L={mean:.4f} fora de [{LUM_MIN}, {LUM_MAX}]")
    return errors


def load_icon(path: Path, fallback_color) -> Image.Image:
    if path.exists():
        try:
            im = Image.open(path)
            im.load()
            return im.convert("RGBA")
        except Exception:
            pass
    ph = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    ImageDraw.Draw(ph).rounded_rectangle((0, 0, 511, 511), radius=110, fill=fallback_color)
    return ph


def make_previews(bg_2x: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    bg = Image.open(bg_2x).convert("RGBA")
    icon_px = ICON_SIZE * 2
    app = load_icon(ICNS, "#0d1117").resize((icon_px, icon_px), Image.LANCZOS)
    apps = load_icon(APPS_ICNS, "#5ea8ff").resize((icon_px, icon_px), Image.LANCZOS)
    font = load_font(FONT_BODY, 13, scale=2)
    for mode, color in (("light", (0, 0, 0)), ("dark", (255, 255, 255))):
        im = bg.copy()
        for (cx, cy), icon, label in ((APP_POS, app, "Geppetto"), (APPS_POS, apps, "Applications")):
            # sombra suave do ícone, como no Finder
            sh = Image.new("L", im.size, 0)
            sh.paste(icon.getchannel("A").point(lambda v: int(v * 0.45)), (cx * 2 - icon_px // 2, cy * 2 - icon_px // 2 + 6))
            sh = sh.filter(ImageFilter.GaussianBlur(5))
            im.paste(Image.new("RGBA", im.size, (0, 0, 0, 255)), (0, 0), sh)
            im.alpha_composite(icon, (cx * 2 - icon_px // 2, cy * 2 - icon_px // 2))
            ImageDraw.Draw(im).text((cx * 2, 310 * 2), label, font=font, fill=color + (255,), anchor="mm")
        im.convert("RGB").save(out_dir / f"preview-{mode}.png")
        print(f"Prévia gravada: {out_dir / f'preview-{mode}.png'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Gera o fundo do DMG (background.png e background@2x.png).")
    parser.add_argument("--preview", metavar="DIR", help="grava preview-light.png e preview-dark.png em DIR")
    args = parser.parse_args()
    master = build_master()
    p1, p2 = export(master)
    print(f"Fundo gravado: {p1} ({p1.stat().st_size // 1024} KB)")
    print(f"Fundo gravado: {p2} ({p2.stat().st_size // 1024} KB)")
    print("Autoverificação de luminância das plaquinhas:")
    errors = verify_plaques(p1, 1) + verify_plaques(p2, 2)
    if args.preview:
        make_previews(p2, Path(args.preview))
    if errors:
        print("FALHA na autoverificação:", *errors, sep="\n  ", file=sys.stderr)
        return 1
    print("Autoverificação OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
