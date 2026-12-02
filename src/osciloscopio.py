# -*- coding: utf-8 -*-
"""
osciloscopio.py - Pone el osciloscopio de Multisim en un .uhin, conectado a las redes que se miden, en el
lugar (arriba del circuito) donde el dibujo queda sin cruces ni cables sobre rotulos.

    python osciloscopio.py circuito.uhin XSC 1=SAL 2=MOD          # 2 canales: A+ = SAL, B+ = MOD
    python osciloscopio.py circuito.uhin XSC4 1=RF 2=OL 3=SAL     # 4 canales
    ... --espejo     # prueba tambien el instrumento reflejado (canales en el orden de las redes)

Los canales van con su borne - abierto: Multisim los refiere a masa. Si el circuito no deja lugar arriba,
lo baja entero (todas las coordenadas). Prueba posiciones en paralelo con el compilador y escribe la mejor
en el mismo archivo (una linea `XSC1 ...` y el pin del instrumento al final de cada `red`). Volver a
correrlo reemplaza el osciloscopio anterior.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import os
import re
import subprocess
import sys
import tempfile
from multiprocessing import Pool

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import uhin  # noqa: E402

PESOS = {"avisos": 5000, "solapes": 800, "cruces": 1000, "sobre cuerpos": 900, "toques": 700,
         "uniones malas": 900, "sobre rotulos": 300}


def quitar(texto, ref="XSC1"):
    """El texto sin el osciloscopio `ref` (linea propia, pines en las redes y comentario)."""
    lineas = []
    for l in texto.splitlines():
        if re.match(r"\s*%s\s" % ref, l) or l.startswith("# osciloscopio:"):
            continue
        if re.match(r"\s*(red|masa)\b", l):
            if re.search(r"\s%s\.\w+" % ref, l):
                l = re.sub(r"\s+color=\w+", "", l)       # el color lo puso el osciloscopio
            l = re.sub(r"\s+%s\.\w+" % ref, "", l)
        lineas.append(l)
    return "\n".join(lineas) + "\n"


def desplazar(texto, dx, dy):
    """Mueve todas las piezas (y los troncos `por`) dx, dy pasos de grilla."""
    def en(m):
        return "en %d,%d" % (int(m.group(1)) + dx, int(m.group(2)) + dy)
    out = []
    for l in texto.splitlines():
        if not l.lstrip().startswith("#"):
            l = re.sub(r"\ben (-?\d+),(-?\d+)", en, l)
            l = re.sub(r"\bpor y=(-?\d+)", lambda m: "por y=%d" % (int(m.group(1)) + dy), l)
            l = re.sub(r"\bpor x=(-?\d+)", lambda m: "por x=%d" % (int(m.group(1)) + dx), l)
        out.append(l)
    return "\n".join(out) + "\n"


def caja(texto):
    prog = uhin.leer(texto)
    xs, ys = [], []
    for c in prog.comps.values():
        if c.x is None:
            continue
        if not c.pines:
            c.colocar()
        for v in c.pines.values():
            xs.append(v[0] / 9.0)
            ys.append(v[1] / 9.0)
    return prog, min(xs), min(ys), max(xs), max(ys)


def poner(texto, tipo, x, y, canales, ref="XSC1", giro=""):
    lineas = texto.rstrip("\n").splitlines()
    desc = "# osciloscopio: " + ", ".join("canal %s = %s" % ({"1": "A", "2": "B"}.get(p, p) if tipo == "XSC" else p, r)
                                         for p, r in canales)
    nuevo = ("%-4s %-7s en %d,%d " % (ref, tipo, x, y) + giro).rstrip()
    # despues de la ultima pieza (antes de la primera red)
    i = next(k for k, l in enumerate(lineas) if re.match(r"\s*(red|masa|cable)\b", l))
    while i > 0 and not lineas[i - 1].strip():
        i -= 1
    lineas[i:i] = [desc, nuevo]
    for p, r in canales:
        for k, l in enumerate(lineas):
            m = re.match(r"(\s*red\s+%s\s*:)(.*)$" % re.escape(r), l, re.I)
            if m:
                cuerpo = m.group(2)
                # el pin va antes de las opciones (orden, por ...)
                mm = re.search(r"\s+(orden|por)\b.*$", cuerpo)
                cola = mm.group(0) if mm else ""
                cuerpo = cuerpo[:mm.start()] if mm else cuerpo
                color = {"1": "azul", "2": "verde", "3": "naranja", "4": "morado"}.get(p)
                lineas[k] = (m.group(1) + cuerpo.rstrip() + " %s.%s" % (ref, p) + cola +
                             (" color=%s" % color if color and "color=" not in l else ""))
                break
        else:
            raise SystemExit("no hay una 'red %s' en el archivo" % r)
    return "\n".join(lineas) + "\n"


def evaluar(args):
    texto, nombre = args
    d = tempfile.mkdtemp(prefix="osc_")
    ruta = os.path.join(d, nombre)
    with open(ruta, "w", encoding="utf-8") as fh:
        fh.write(texto)
    r = subprocess.run([sys.executable, os.path.join(AQUI, "uhin.py"), ruta], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    m = re.search(r"avisos \d+.*", r.stdout)
    if not m:
        return 10 ** 9, r.stdout[-300:] + r.stderr[-300:]
    cuenta = dict((k.strip(), int(v)) for k, v in re.findall(r"([a-z ]+?) (\d+)", m.group(0)))
    return sum(PESOS.get(k, 0) * v for k, v in cuenta.items()), m.group(0)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ruta, tipo = sys.argv[1], sys.argv[2]
    canales = [tuple(a.split("=", 1)) for a in sys.argv[3:] if not a.startswith("--")]
    texto = quitar(open(ruta, encoding="utf-8").read())
    prog, x0, y0, x1, y1 = caja(texto)
    # lugar arriba: los pines del osciloscopio 6 pasos sobre la pieza mas alta (sus rotulos) y la caja
    # del instrumento (9 pasos sobre sus pines) dentro de la hoja
    if y0 < 17:
        texto = desplazar(texto, 0, int(17 - y0 + 0.999))
        prog, x0, y0, x1, y1 = caja(texto)
    yp = int(y0) - 6
    # x del canal A: cerca de las redes que mide
    xs = []
    for p, r in canales:
        red = next((n for n in prog.redes if n.nombre.upper() == r.upper()), None)
        if red:
            for ref, pin in red.pines:
                c = prog.comps[ref]
                if not c.pines:
                    c.colocar()
                xs.append(c.pines[pin][0] / 9.0)
    xm = sum(xs) / len(xs) if xs else (x0 + x1) / 2
    cand = []
    for x in range(int(x0) - 4, int(x1) + 2, 2):
        for dy in (0, -3):
            cand.append((x, yp + dy, ""))
            if "--espejo" in sys.argv:
                cand.append((x + 11, yp + dy, "espejo"))
        # abajo, girado (bornes hacia arriba), bajo los simbolos de masa; con espejo los canales quedan en
        # el mismo orden (1 a la izquierda) que arriba
        for dy in (6, 9):
            cand.append((x + 11, int(y1) + dy, "giro 180"))
            if "--espejo" in sys.argv:
                cand.append((x, int(y1) + dy, "giro 180 espejo"))
    nombre = os.path.basename(ruta)
    trabajos = [(poner(texto, tipo, x, y, canales, giro=g), nombre) for x, y, g in cand]
    with Pool(min(8, len(trabajos))) as pool:
        res = pool.map(evaluar, trabajos)
    mejor = min(range(len(cand)), key=lambda k: (res[k][0], abs(cand[k][0] + (-6 if cand[k][2].startswith("giro 180") and
                                                                             "espejo" not in cand[k][2] else 6) - xm)))
    x, y, g = cand[mejor]
    with open(ruta, "w", encoding="utf-8") as fh:
        fh.write(trabajos[mejor][0])
    print("%s: %s en %d,%d %s -> %s" % (nombre, tipo, x, y, g, res[mejor][1]))


if __name__ == "__main__":
    main()
