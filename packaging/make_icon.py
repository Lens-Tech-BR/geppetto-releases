"""
Gera packaging/geppetto.ico (Windows) e packaging/geppetto.icns (macOS) a partir dos SVGs oficiais da marca:

- packaging/logo.svg        (1024x1024, com o prompt `>_` na lâmina horizontal) para tamanhos >= 48 px;
- packaging/logo-small.svg  (64x64, simplificado, sem micro-traços) para tamanhos <= 32 px.

No macOS nada precisa ser instalado: o SVG é renderizado em RGBA transparente por um WKWebView offscreen
(WebKit/AppKit já vêm com o pywebview do `.venv`), preservando feDropShadow, gradientes e clipPath. O `.icns`
é empacotado com `/usr/bin/iconutil`; o `.ico` é montado em Python puro (frames PNG RGBA).
Fora do macOS o renderizador usa `cairosvg` se estiver instalado (opcional, fora do requirements.txt) e só o
`.ico` é regerado. Os ícones gerados são versionados, então o build normal não executa este script. Para regerar:

    .venv/bin/python packaging/make_icon.py [--preview caminho.png]

Ao final há uma autoverificação de pixels (cantos transparentes, disco escuro opaco, lâminas azuis).
"""

import argparse
import shutil
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LOGO = HERE / "logo.svg"
LOGO_SMALL = HERE / "logo-small.svg"
OUT = HERE / "geppetto.ico"
OUT_ICNS = HERE / "geppetto.icns"
SIZES = [16, 24, 32, 48, 64, 128, 256]
SMALL_MAX = 32  # <= 32 px usa logo-small.svg
MASTER = 1024
# (arquivo no .iconset, lado em pixels)
ICONSET = [
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
]
PNG_SIG = b"\x89PNG\r\n\x1a\n"

HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><style>"
    "html,body{margin:0;padding:0;width:100%;height:100%;background:transparent;overflow:hidden}"
    "svg{width:100%;height:100%;display:block}</style></head><body>"
    "{svg}</body></html>"
)


def svg_for(size: int) -> Path:
    return LOGO_SMALL if size <= SMALL_MAX else LOGO


# --------------------------------------------------------------------------------------- renderização


def _render_webkit(jobs: list[tuple[Path, int]]) -> dict[tuple[Path, int], bytes]:
    """Renderiza (svg, lado) -> PNG RGBA via WKWebView offscreen com fundo transparente (macOS)."""
    from AppKit import (
        NSApplication,
        NSBackingStoreBuffered,
        NSBitmapImageRep,
        NSCalibratedRGBColorSpace,
        NSColor,
        NSCompositingOperationSourceOver,
        NSGraphicsContext,
        NSMakeRect,
        NSPNGFileType,
        NSRectFill,
        NSWindow,
    )
    from Foundation import NSDate, NSObject, NSRunLoop
    from WebKit import WKSnapshotConfiguration, WKWebView, WKWebViewConfiguration

    class _Delegate(NSObject):
        done = False

        def webView_didFinishNavigation_(self, _view, _nav):  # noqa: N802 - API do Cocoa
            self.done = True

        def webView_didFailNavigation_withError_(self, _view, _nav, _err):  # noqa: N802
            self.done = True

        def webView_didFailProvisionalNavigation_withError_(self, _view, _nav, _err):  # noqa: N802
            self.done = True

    def spin(seconds: float) -> None:
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))

    def spin_until(cond, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            spin(0.02)
        return cond()

    NSApplication.sharedApplication()
    out: dict[tuple[Path, int], bytes] = {}
    for svg_path, size in jobs:
        svg = svg_path.read_text(encoding="utf-8")
        frame = NSMakeRect(0, 0, size, size)
        # Janela borderless fora da tela (alpha 1: janela totalmente transparente pode nem pintar o conteúdo).
        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(-30000, -30000, size, size), 0, NSBackingStoreBuffered, False
        )
        window.setOpaque_(False)
        window.setBackgroundColor_(NSColor.clearColor())
        view = WKWebView.alloc().initWithFrame_configuration_(frame, WKWebViewConfiguration.alloc().init())
        view.setValue_forKey_(False, "drawsBackground")
        delegate = _Delegate.alloc().init()
        view.setNavigationDelegate_(delegate)
        window.contentView().addSubview_(view)
        window.orderBack_(None)
        view.loadHTMLString_baseURL_(HTML.replace("{svg}", svg), None)
        if not spin_until(lambda: delegate.done, 20):
            raise RuntimeError(f"WKWebView não terminou de carregar {svg_path.name}")
        spin(0.35)  # pequeno atraso de pintura (filtros/gradientes)

        box: dict = {}
        config = WKSnapshotConfiguration.alloc().init()
        config.setSnapshotWidth_(size)
        view.takeSnapshotWithConfiguration_completionHandler_(
            config, lambda image, error: box.update(image=image, error=error, ok=True)
        )
        if not spin_until(lambda: box.get("ok"), 20) or box.get("image") is None:
            raise RuntimeError(f"snapshot falhou para {svg_path.name}@{size}: {box.get('error')}")

        # Normaliza para exatamente size x size pixels (o snapshot sai em 2x em telas Retina).
        rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
            None, size, size, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
        )
        rep.setSize_((size, size))
        ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.setCurrentContext_(ctx)
        ctx.setImageInterpolation_(3)  # alta qualidade
        NSColor.clearColor().set()
        NSRectFill(frame)
        box["image"].drawInRect_fromRect_operation_fraction_(
            frame, NSMakeRect(0, 0, 0, 0), NSCompositingOperationSourceOver, 1.0
        )
        NSGraphicsContext.restoreGraphicsState()
        data = rep.representationUsingType_properties_(NSPNGFileType, {})
        out[(svg_path, size)] = bytes(data)

        window.orderOut_(None)
        view.setNavigationDelegate_(None)
        view.removeFromSuperview()
        window.close()
    return out


def _render_cairosvg(jobs: list[tuple[Path, int]]) -> dict[tuple[Path, int], bytes]:
    try:
        import cairosvg  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit(
            "Fora do macOS é preciso `cairosvg` (opcional): python -m pip install cairosvg"
        ) from exc
    return {
        (svg, size): cairosvg.svg2png(url=str(svg), output_width=size, output_height=size) for svg, size in jobs
    }


def render_all(sizes: set[int]) -> dict[tuple[Path, int], bytes]:
    jobs = sorted({(svg_for(s), s) for s in sizes}, key=lambda j: (j[0].name, j[1]))
    if sys.platform == "darwin":
        try:
            return _render_webkit(jobs)
        except ImportError:
            print("WebKit/AppKit indisponíveis neste Python; tentando cairosvg.", file=sys.stderr)
    return _render_cairosvg(jobs)


# --------------------------------------------------------------------------------------- empacotamento


def build_ico(frames: dict[int, bytes]) -> bytes:
    sizes = sorted(frames)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = len(header) + 16 * len(sizes)
    entries = b""
    payload = b""
    for s in sizes:
        png = frames[s]
        dim = 0 if s == 256 else s
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset + len(payload))
        payload += png
    return header + entries + payload


def build_icns(png_by_size: dict[int, bytes], out: Path) -> None:
    iconutil = shutil.which("iconutil") or "/usr/bin/iconutil"
    tmp_root = ROOT / ".geppetto" / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    iconset = tmp_root / f"geppetto-{int(time.time())}.iconset"
    iconset.mkdir()
    try:
        for name, px in ICONSET:
            (iconset / name).write_bytes(png_by_size[px])
        # Sem hooks de subprocesso: este script é de desenvolvimento e fica fora de geppetto_app/ e core/.
        subprocess.run([iconutil, "-c", "icns", str(iconset), "-o", str(out)], check=True)
    finally:
        shutil.rmtree(iconset, ignore_errors=True)


# --------------------------------------------------------------------------------------- verificação


def decode_png(data: bytes) -> tuple[int, int, list[bytearray]]:
    """Decodifica PNG RGBA 8 bits não entrelaçado -> (largura, altura, linhas de bytes RGBA)."""
    if data[:8] != PNG_SIG:
        raise ValueError("assinatura PNG inválida")
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            w, h, depth, ctype, _c, _f, interlace = struct.unpack(">IIBBBBB", body)
            if (depth, ctype, interlace) != (8, 6, 0):
                raise ValueError(f"PNG não é RGBA 8 bits sem entrelaçamento: {(depth, ctype, interlace)}")
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    raw = zlib.decompress(idat)
    stride = w * 4
    rows: list[bytearray] = []
    prev = bytearray(stride)
    i = 0
    for _ in range(h):
        ft = raw[i]
        line = bytearray(raw[i + 1 : i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - 4] if x >= 4 else 0
            b = prev[x]
            c = prev[x - 4] if x >= 4 else 0
            if ft == 1:
                line[x] = (line[x] + a) & 255
            elif ft == 2:
                line[x] = (line[x] + b) & 255
            elif ft == 3:
                line[x] = (line[x] + ((a + b) >> 1)) & 255
            elif ft == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[x] = (line[x] + pred) & 255
        rows.append(line)
        prev = line
    return w, h, rows


def _px(rows: list[bytearray], x: int, y: int) -> tuple[int, int, int, int]:
    r = rows[y]
    return r[x * 4], r[x * 4 + 1], r[x * 4 + 2], r[x * 4 + 3]


def verify(png1024: bytes, png256: bytes) -> list[str]:
    """Autoverificação dos pixels reais; devolve a lista de linhas do relatório (levanta em caso de falha)."""
    report: list[str] = []
    w, h, rows = decode_png(png1024)
    if (w, h) != (MASTER, MASTER):
        raise SystemExit(f"render mestre com dimensão {(w, h)} != {(MASTER, MASTER)}")
    for x, y in ((0, 0), (MASTER - 1, 0), (0, MASTER - 1), (MASTER - 1, MASTER - 1)):
        if _px(rows, x, y)[3] != 0:
            raise SystemExit(f"canto {(x, y)} deveria ter alpha 0: {_px(rows, x, y)}")
    report.append("cantos (0,0),(1023,0),(0,1023),(1023,1023): alpha == 0")
    r, g, b, a = _px(rows, 100, 512)  # dentro do disco, fora do G e da aura
    if a != 255 or not (0x08 <= r <= 0x15 and 0x09 <= g <= 0x18 and 0x0D <= b <= 0x21):
        raise SystemExit(f"interior do disco inesperado em (100,512): {(r, g, b, a)}")
    report.append(f"interior do disco (100,512): rgba={(r, g, b, a)} (escuro, alpha 255)")
    for x, y in ((256, 512), (650, 511)):
        r, g, b, a = _px(rows, x, y)
        if a != 255 or not b > r:
            raise SystemExit(f"lâmina azul esperada em {(x, y)}: {(r, g, b, a)}")
        report.append(f"lâmina azul ({x},{y}): rgba={(r, g, b, a)} (B > R, alpha 255)")
    w2, h2, rows2 = decode_png(png256)
    if (w2, h2) != (256, 256) or _px(rows2, 0, 0)[3] != 0 or _px(rows2, 128, 128)[3] == 0:
        raise SystemExit("frame 256 px do .ico inconsistente (canto opaco ou centro vazio)")
    report.append("frame 256 px do .ico: canto alpha 0, centro opaco")
    return report


# --------------------------------------------------------------------------------------- main


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", help="grava também o PNG de 256 px")
    args = parser.parse_args()
    for svg in (LOGO, LOGO_SMALL):
        if not svg.is_file():
            raise SystemExit(f"SVG oficial ausente: {svg}")

    want_icns = sys.platform == "darwin"
    sizes = set(SIZES) | ({px for _n, px in ICONSET} if want_icns else set()) | {MASTER}
    rendered = render_all(sizes)
    png = {s: rendered[(svg_for(s), s)] for s in sizes}

    OUT.write_bytes(build_ico({s: png[s] for s in SIZES}))
    print(f"Ícone gravado: {OUT}")
    if want_icns:
        build_icns(png, OUT_ICNS)
        print(f"Ícone gravado: {OUT_ICNS}")
    else:
        print("Aviso: .icns só é regerado no macOS (iconutil); arquivo existente mantido.", file=sys.stderr)
    if args.preview:
        Path(args.preview).write_bytes(png[256])
    for line in verify(png[MASTER], png[256]):
        print(f"OK {line}")


if __name__ == "__main__":
    main()
