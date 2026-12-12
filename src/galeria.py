"""Galeria de ejemplos: una ficha por ejemplo y la prueba de que cada uno se reproduce igual.

Por cada .uhin de la carpeta de ejemplos:
  - ficha: titulo y descripcion (comentarios de cabecera), piezas por tipo, redes, cables, hoja y pruebas;
  - reproduccion: se recompila en una carpeta temporal y el .ms14 nuevo se compara con el guardado, linea a
    linea, sin los InstanceID (Multisim los quiere unicos y UHIN los sortea en cada compilacion);
  - pruebas: cada linea `test` se mide con el motor propio y se compara con lo esperado;
  - miniatura del esquema (dibujar.py, sin Multisim).

    python galeria.py                       # tabla en la consola
    python galeria.py --png galeria.png     # hoja con una tarjeta por ejemplo
    python galeria.py --md ../docs/ejemplos.md

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""
import collections
import glob
import os
import re
import shutil
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
EJEMPLOS = os.path.normpath(os.path.join(AQUI, "..", "examples"))
if not os.path.isdir(EJEMPLOS):
    EJEMPLOS = os.path.join(AQUI, "ejemplos")
GUID = re.compile(r'InstanceID="\{[0-9A-Fa-f-]{36}\}"')
NOMBRES = {  # tipo de pieza -> (singular, plural)
    "res": ("resistencia", "resistencias"), "cap": ("condensador", "condensadores"),
    "cape": ("electrolitico", "electroliticos"), "ind": ("inductor", "inductores"), "pot": ("potenciometro", "potenciometros"),
    "vdc": ("fuente DC", "fuentes DC"), "vac": ("fuente AC", "fuentes AC"), "vcc": ("riel VCC", "rieles VCC"),
    "vee": ("riel VEE", "rieles VEE"), "reloj": ("fuente de reloj", "fuentes de reloj"), "cristal": ("cristal", "cristales"),
    "led": ("LED", "LED"), "spdt": ("conmutador", "conmutadores"), "spst": ("interruptor", "interruptores"),
    "sw_vc": ("llave controlada", "llaves controladas"), "rele5": ("rele", "reles"), "pulsador": ("pulsador", "pulsadores"),
    "XSC": ("osciloscopio", "osciloscopios"), "XFC": ("frecuencimetro", "frecuencimetros"),
    "741": ("op-amp 741", "op-amps 741"), "2N2222A": ("BJT 2N2222A", "BJT 2N2222A"), "J310": ("JFET J310", "JFET J310"),
    "2N3819": ("JFET 2N3819", "JFET 2N3819"),
}


def nombre(tipo, n):
    s, p = NOMBRES.get(tipo, (tipo, tipo))
    return f"{n} {s if n == 1 else p}"


def ejemplos(carpeta=EJEMPLOS):
    return sorted(glob.glob(os.path.join(carpeta, "*.uhin")))


def cabecera(texto):
    """Titulo y descripcion: los comentarios del principio, sin la linea de derechos."""
    lineas = []
    for l in texto.splitlines():
        if not l.startswith("#"):
            break
        l = l[1:].strip()
        if l and not l.startswith("(c)"):
            lineas.append(l)
    titulo = re.sub(r"^\d+\s+", "", lineas[0]) if lineas else ""
    return titulo, " ".join(lineas[1:])


def canon(ruta):
    import ms14
    return GUID.sub('InstanceID="{}"', ms14.leer(ruta))


def miniatura(ms14_ruta, png, ancho=520):
    """Esquema recortado y reducido para la tarjeta."""
    import dibujar
    from PIL import Image
    im = dibujar.dibujar(ms14_ruta, False, escala=1.0, recortar=True)
    if not hasattr(im, "size"):
        im = Image.open(im)
    r = ancho / im.width
    im = im.convert("RGB").resize((ancho, max(1, int(im.height * r))), Image.LANCZOS)
    im.save(png)
    return png


def revisar(uhin, tmp=None, pruebas=True, miniaturas=None):
    """-> dict con la ficha, la reproduccion y las pruebas del ejemplo."""
    import uhin as U
    texto = open(uhin, encoding="utf-8").read()
    titulo, desc = cabecera(texto)
    base = os.path.splitext(os.path.basename(uhin))[0]
    guardado = os.path.splitext(uhin)[0] + ".ms14"
    tmp = tmp or tempfile.mkdtemp(prefix="uhin_galeria_")
    copia = os.path.join(tmp, base + ".uhin")
    shutil.copy(uhin, copia)
    t0 = time.time()
    r = dict(base=base, titulo=titulo, desc=desc, uhin=uhin, ms14=guardado, error=None, tests=[], piezas={},
             reproducible=None, diferencias=0)
    try:
        prog, inf = U.compilar(copia, silencioso=True, probar_tests=pruebas, motor="propio")
        tipos = collections.Counter(c.tipo for c in prog.comps.values() if c.tipo != "gnd")
        r.update(piezas=dict(tipos.most_common()), componentes=inf["componentes"], redes=inf["redes"],
                 cables=inf["cables"], hoja=inf["hoja"], cruces=inf["cruces"], solapes=inf["solapes"],
                 tests=[dict(texto=t["texto"], medido=t["medido"], ok=t["ok"]) for t in inf["tests"]],
                 declarados=inf["tests_declarados"])
        if os.path.exists(guardado):
            a, b = canon(guardado).splitlines(), canon(os.path.splitext(copia)[0] + ".ms14").splitlines()
            r["diferencias"] = sum(1 for x, y in zip(a, b) if x != y) + abs(len(a) - len(b))
            r["reproducible"] = r["diferencias"] == 0
    except Exception as e:
        r["error"] = f"{type(e).__name__}: {e}"
    r["segundos"] = round(time.time() - t0, 1)
    if miniaturas and os.path.exists(guardado):
        try:
            r["png"] = miniatura(guardado, os.path.join(miniaturas, base + ".png"))
        except Exception as e:
            r["png"] = None; r["error"] = r["error"] or f"miniatura: {e}"
    return r


def estado(r):
    """'ok', 'falla' o 'error' para el color de la tarjeta."""
    if r.get("error"):
        return "error"
    if r.get("reproducible") is False or any(not t["ok"] for t in r["tests"]):
        return "falla"
    return "ok"


def hoja_png(resultados, salida, columnas=3):
    """Una tarjeta por ejemplo: miniatura, titulo, piezas, reproduccion y pruebas."""
    from PIL import Image, ImageDraw, ImageFont
    def fuente(t, b=False):
        try: return ImageFont.truetype("segoeuib.ttf" if b else "segoeui.ttf", t)
        except OSError: return ImageFont.load_default()
    def simbolo(xy, ok, t):                       # check o cruz con la fuente de simbolos
        try: f = ImageFont.truetype("seguisym.ttf", t)
        except OSError: f = fuente(t, True)
        d.text(xy, "✔" if ok else "✖", font=f, fill=verde if ok else rojo)
    W, MH, TH = 560, 300, 210
    filas = (len(resultados) + columnas - 1) // columnas
    im = Image.new("RGB", (columnas * (W + 24) + 24, filas * (MH + TH + 24) + 24), "#f3f4f6")
    d = ImageDraw.Draw(im)
    verde, rojo, gris = (22, 163, 74), (217, 48, 37), (90, 90, 90)
    for i, r in enumerate(resultados):
        x, y = 24 + (i % columnas) * (W + 24), 24 + (i // columnas) * (MH + TH + 24)
        e = estado(r)
        d.rounded_rectangle((x, y, x + W, y + MH + TH), 12, fill="white",
                            outline=verde if e == "ok" else rojo, width=3)
        if r.get("png"):
            th = Image.open(r["png"]); th.thumbnail((W - 20, MH - 20))
            im.paste(th, (x + (W - th.width) // 2, y + 10 + (MH - 20 - th.height) // 2))
        yy = y + MH + 4
        d.text((x + 14, yy), f"{r['base'][:2]}  {r['titulo']}"[:52], font=fuente(19, True), fill=(30, 30, 30)); yy += 30
        pz = ", ".join(nombre(k, n) for k, n in list(r["piezas"].items())[:4])
        d.text((x + 14, yy), pz[:70], font=fuente(14), fill=gris); yy += 22
        d.text((x + 14, yy), f"{r.get('componentes', 0)} piezas · {r.get('redes', 0)} redes · {r.get('cables', 0)} cables · "
                             f"hoja {r.get('hoja', '?')} · {r.get('cruces', 0)} cruces", font=fuente(14), fill=gris); yy += 26
        rep = ("se reproduce igual" if r.get("reproducible") else
               f"{r.get('diferencias')} lineas distintas" if r.get("reproducible") is False else "sin .ms14 guardado")
        simbolo((x + 14, yy), bool(r.get("reproducible")), 15)
        d.text((x + 36, yy), rep, font=fuente(15, True), fill=verde if r.get("reproducible") else rojo); yy += 26
        n_ok = sum(t["ok"] for t in r["tests"])
        if r["tests"]:
            d.text((x + 14, yy), f"pruebas {n_ok}/{len(r['tests'])}", font=fuente(15, True),
                   fill=verde if n_ok == len(r["tests"]) else rojo)
            for k, t in enumerate(r["tests"][:3]):
                txt = re.sub(r"\s+", " ", t["texto"]).split(" tran ")[0][:34]
                simbolo((x + 130, yy + 22 * k), t["ok"], 13)
                d.text((x + 150, yy + 22 * k), f"{txt} → {t['medido']}"[:56], font=fuente(13),
                       fill=verde if t["ok"] else rojo)
        elif r.get("error"):
            d.text((x + 14, yy), r["error"][:70], font=fuente(13), fill=rojo)
        else:
            d.text((x + 14, yy), "sin pruebas declaradas", font=fuente(14), fill=gris)
    im.save(salida)
    return salida


def tabla_md(resultados):
    filas = ["| Example | Parts | Nets | Reproduced | Tests |", "|---|---|---|---|---|"]
    for r in resultados:
        n_ok = sum(t["ok"] for t in r["tests"])
        filas.append(f"| `{r['base']}` | {r.get('componentes', '?')} | {r.get('redes', '?')} | "
                     f"{'yes' if r.get('reproducible') else 'no'} | "
                     + (f"{n_ok}/{len(r['tests'])}" if r["tests"] else "-") + " |")
    return "\n".join(filas)


def main(argv=None):
    a = argv if argv is not None else sys.argv[1:]
    png = a[a.index("--png") + 1] if "--png" in a else None
    md = a[a.index("--md") + 1] if "--md" in a else None
    tmp = tempfile.mkdtemp(prefix="uhin_galeria_")
    mini = os.path.join(tmp, "miniaturas") if png else None
    if mini: os.makedirs(mini)
    res = []
    for f in ejemplos():
        r = revisar(f, tmp, miniaturas=mini)
        n_ok = sum(t["ok"] for t in r["tests"])
        print(f"{'OK  ' if estado(r) == 'ok' else 'MAL '} {r['base']:<34} {r.get('componentes', 0):>3} piezas "
              f"{r.get('redes', 0):>3} redes  reproduce: {'si' if r.get('reproducible') else 'sin .ms14' if r.get('reproducible') is None else 'NO'}  "
              f"pruebas {n_ok}/{len(r['tests'])}  {r['segundos']} s" + (f"  {r['error']}" if r["error"] else ""))
        res.append(r)
    if png: print("OK", hoja_png(res, png))
    if md: open(md, "w", encoding="utf-8").write(tabla_md(res) + "\n"); print("OK", md)
    return 0 if all(estado(r) == "ok" for r in res) else 1


if __name__ == "__main__":
    sys.exit(main())
