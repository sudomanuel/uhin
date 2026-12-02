# -*- coding: utf-8 -*-
"""
dibujar.py - Dibuja un .ms14 en PNG sin abrir Multisim (hoja completa, a cualquier escala).

    python dibujar.py circuito.ms14 [salida.png] [--escala 1.5] [--sin-grilla] [--recortar]

La captura de Multisim por su API (GetCircuitImage) es una ventana fija de 1200x900 pixeles
desde la esquina de la hoja: en una hoja A3 o mayor sale recortada. Este dibujante lee el
XML y traza lo mismo que Multisim: el simbolo de cada componente (lineas, polilineas,
poligonos, elipses, arcos, rectangulos y rotulos, con sus transformaciones), los cables con
su color, las uniones y el marco de la hoja.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import math
import os
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import msdiseno as md  # noqa: E402

UNIDADES_PULGADA = 100.0
TEXTOS = ("CIITSymTextCompName", "CIITSymTextCompValue", "CODTextComp", "CIITVariableSymText")
# los nombres de capa (A, B) de los interruptores no se ven en Multisim


def _color(v, defecto=(0, 0, 0)):
    """Color de Windows (0x00BBGGRR) -> (r, g, b)."""
    try:
        v = int(v)
    except (TypeError, ValueError):
        return defecto
    if v < 0 or v > 0xFFFFFF:
        return defecto
    return (v & 255, (v >> 8) & 255, (v >> 16) & 255)


def _fuente(tam, negrita=False):
    from PIL import ImageFont
    for nombre in (("arialbd.ttf" if negrita else "arial.ttf"), "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(nombre, tam)
        except OSError:
            continue
    return ImageFont.load_default()


class Lienzo(object):
    def __init__(self, ancho, alto, escala):
        from PIL import Image, ImageDraw
        self.e = escala
        self.im = Image.new("RGB", (int(ancho * escala) + 1, int(alto * escala) + 1), "white")
        self.d = ImageDraw.Draw(self.im)
        self.fuentes = {}

    def p(self, x, y):
        return (x * self.e, y * self.e)

    def linea(self, pts, color, ancho=1):
        if len(pts) >= 2:
            self.d.line([self.p(*q) for q in pts], fill=color, width=max(1, int(round(ancho * self.e))))

    def poligono(self, pts, color, relleno):
        self.d.polygon([self.p(*q) for q in pts], outline=color, fill=color if relleno else None)

    def elipse(self, cx, cy, rx, ry, color, relleno):
        a, b = self.p(cx - rx, cy - ry), self.p(cx + rx, cy + ry)
        self.d.ellipse([a, (max(a[0] + 1, b[0]), max(a[1] + 1, b[1]))], outline=color, fill=color if relleno else None,
                       width=max(1, int(round(self.e))))

    def arco(self, cx, cy, r, a0, a1, color):
        a, b = self.p(cx - r, cy - r), self.p(cx + r, cy + r)
        self.d.arc([a, (max(a[0] + 1, b[0]), max(a[1] + 1, b[1]))], a0, a1, fill=color, width=max(1, int(round(self.e))))

    def texto(self, x, y, s, color, tam=11, negrita=False, halign=0, valign=0):
        if not s:
            return
        k = (int(round(tam * self.e)), negrita)
        if k not in self.fuentes:
            self.fuentes[k] = _fuente(max(6, k[0]), negrita)
        f = self.fuentes[k]
        X, Y = self.p(x, y)
        for i, renglon in enumerate(s.split("\n")):
            l, t, r, b = self.d.textbbox((0, 0), renglon, font=f)
            w, h = r - l, b - t
            dx = {1: -w / 2.0, 2: -w}.get(int(halign or 0), 0)
            dy = {1: -h / 2.0, 2: -h}.get(int(valign or 0), 0)
            self.d.text((X + dx, Y + dy + i * (h + 2)), renglon, fill=color, font=f)


def _pts(e, m):
    return [m.punto(float(q.attrib["X"]), float(q.attrib["Y"])) for q in e.find("Points")]


def _dibujar_objeto(L, e, m, color):
    """Dibuja un elemento grafico de un simbolo con la matriz global m."""
    clase = e.tag
    if e.attrib.get("Hidden") == "1":
        return
    pen = e.attrib.get("Pen-Color", e.attrib.get("PenColor"))
    c = _color(pen, color) if pen not in (None, "0") else color
    if clase == "CODLineComp":
        g = e.attrib
        L.linea([m.punto(float(g["pt0X"]), float(g["pt0Y"])), m.punto(float(g["pt1X"]), float(g["pt1Y"]))], c)
    elif clase == "CODMultiLineComp" and e.find("Points") is not None:
        L.linea(_pts(e, m), c)
    elif clase == "CODPolygonComp" and e.find("Points") is not None:
        L.poligono(_pts(e, m), c, e.attrib.get("Brush-Style", "1") == "0")
    elif clase == "CODRectComp":
        g = e.attrib
        a = m.punto(float(g["pt0X"]), float(g["pt0Y"]))
        b = m.punto(float(g["pt1X"]), float(g["pt1Y"]))
        L.linea([a, (b[0], a[1]), b, (a[0], b[1]), a], c)
    elif clase == "CODEllipseComp":
        g = e.attrib
        cx, cy = m.punto(float(g["CenterX"]), float(g["CenterY"]))
        esc = math.hypot(m.a, m.b)
        L.elipse(cx, cy, float(g["Radius1"]) * esc, float(g["Radius2"]) * esc, c, g.get("Brush-Style", "1") == "0")
    elif clase == "CIITArcComp":
        g = e.attrib
        cx, cy = m.punto(float(g["CenterX"]), float(g["CenterY"]))
        r = float(g["Radius1"]) * math.hypot(m.a, m.b)
        def ang(px, py):
            x, y = m.punto(float(px), float(py))
            return math.degrees(math.atan2(y - cy, x - cx)) % 360
        a0, a1 = ang(g["StartX"], g["StartY"]), ang(g["EndX"], g["EndY"])
        am = ang(g.get("MiddleX", g["StartX"]), g.get("MiddleY", g["StartY"]))
        # PIL dibuja en sentido horario de a0 a a1: si el punto medio no queda en ese tramo, se invierte
        if not ((am - a0) % 360 <= (a1 - a0) % 360):
            a0, a1 = a1, a0
        L.arco(cx, cy, r, a0, a1, c)
    elif clase in TEXTOS:
        s = md.texto(e.attrib.get("Output", ""))
        x, y = m.e, m.f
        negrita = clase in ("CIITSymTextCompName", "CIITSymTextCompValue")
        L.texto(x, y, s, _color(e.attrib.get("PenColor"), color) if clase != "CODTextComp" else color,
                tam=11 if negrita else 9, negrita=negrita,
                halign=e.attrib.get("HorizontalAlign", 0), valign=e.attrib.get("VerticalAlign", 0))


def _dibujar_simbolo(L, s, m_padre, color):
    m = md.Matriz.de(s).por(m_padre)
    obj = s.find("Objects")
    if obj is not None:
        for it in obj:
            if not len(it):
                continue
            e = it[0]
            me = md.Matriz.de(e).por(m)
            if e.tag in ("CIITPinSymbolComp",):
                sub = e.find("Objects")
                if sub is not None:
                    for jt in sub:
                        if len(jt) and jt[0].tag not in ("CIITPinSymTextCompName", "CIITPinSymTextCompNumber",
                                                         "CIITPinConnectorComp"):
                            _dibujar_objeto(L, jt[0], md.Matriz.de(jt[0]).por(me), color)
            elif e.tag == "CODComposite":
                _dibujar_simbolo(L, e, m, color)
            else:
                _dibujar_objeto(L, e, me, color)
    # simbolos animados: Objects ya trae el dibujo de la posicion actual (las capas son copias)


def dibujar(ruta, salida=None, escala=1.0, grilla=True, recortar=False):
    """Dibuja la hoja; con recortar=True, solo el circuito (sin grilla ni marco, con un margen).
    salida=False no escribe archivo. -> ruta del PNG (o la imagen de PIL si salida es False)"""
    from PIL import ImageOps
    grilla = grilla and not recortar
    d = md.Diseno(ruta)
    W = float(d.diagrama.attrib.get("PageWidth", 11.69)) * UNIDADES_PULGADA
    H = float(d.diagrama.attrib.get("PageHeight", 8.27)) * UNIDADES_PULGADA
    L = Lienzo(W, H, escala)
    if grilla:
        gris = (200, 200, 200)
        paso = md.GRILLA * 2
        for x in range(0, int(W), paso):
            for y in range(0, int(H), paso):
                X, Y = L.p(x, y)
                L.d.point((X, Y), fill=gris)
    if not recortar:
        L.linea([(8, 8), (W - 8, 8), (W - 8, H - 8), (8, H - 8), (8, 8)], (120, 120, 120))
    # simbolos
    for it in d.objetos:
        if it.attrib.get("Class") in ("CIITSymbolComp", "CIITAnimationSymbolComp") and len(it):
            s = it[0]
            col = _color(s.attrib.get("PenColor"), (0, 0, 0))
            _dibujar_simbolo(L, s, md.Matriz(), col)
    # cables y uniones
    for it in d.objetos:
        if it.attrib.get("Class") == "CIITLinkComp" and len(it):
            l = it[0]
            L.linea([(float(q.attrib["X"]), float(q.attrib["Y"])) for q in l.find("Points")],
                    _color(l.attrib.get("PenColor", "255"), (255, 0, 0)))
    for jid, x, y in d.uniones():
        L.elipse(x, y, 2.5, 2.5, (255, 0, 0), True)
    im = L.im
    if recortar:
        caja = ImageOps.invert(im.convert("L")).getbbox()
        if caja:
            m = int(20 * escala)
            x0, y0 = max(0, caja[0] - m), max(0, caja[1] - m)
            im = im.crop((x0, y0, min(im.width, caja[2] + m), min(im.height, caja[3] + m)))
            im.info["origen"] = (x0 / float(escala), y0 / float(escala))   # esquina, en unidades de la hoja
    if salida is False:
        return im
    salida = salida or os.path.splitext(ruta)[0] + "_dibujo.png"
    im.save(salida)
    return salida


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(1)
    esc = float(sys.argv[sys.argv.index("--escala") + 1]) if "--escala" in sys.argv else 1.0
    if "--escala" in sys.argv:
        args = [a for a in args if a != sys.argv[sys.argv.index("--escala") + 1]]
    print(dibujar(args[0], args[1] if len(args) > 1 else None, esc, "--sin-grilla" not in sys.argv,
                  "--recortar" in sys.argv))
