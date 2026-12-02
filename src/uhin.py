# -*- coding: utf-8 -*-
"""
uhin.py - Compilador de UHIN: circuitos de Multisim 14 escritos en pocas lineas de texto.

    python uhin.py circuito.uhin                 # genera circuito.ms14
    python uhin.py circuito.uhin --verificar     # y lo abre en Multisim (oculto) para
                                                   # comparar el netlist y sacar la captura
    python uhin.py circuito.uhin --normalizar    # ademas Multisim lo vuelve a guardar (hace
                                                   # falta para usar ReplaceComponent encima)
    python uhin.py circuito.uhin --simular       # corre los `test` con el motor propio (sin
                                                   # Multisim; ver analisis.py para las graficas)

Un programa UHIN declara los componentes (tipo, valor, posicion en la grilla, giro) y las
redes. El compilador traza cada red con una regla fija: **el cable va del primer al
ultimo elemento de la serie (el tronco) y los elementos intermedios se unen a ese cable con
una union**; ningun cable pasa sobre un componente, se superpone con otro o toca un pin
ajeno. Ver docs/guia_del_lenguaje.md.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import json
import os
import re
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import msdiseno as md  # noqa: E402

G = md.GRILLA                     # 9 unidades de Multisim por paso de grilla
PLANTILLAS = os.path.join(AQUI, "plantillas_ms.json")
HOJAS = [("A4", 11.692914, 8.26771641), ("A3", 16.535433, 11.692914), ("A2", 23.385826, 16.535433),
         ("A1", 33.110236, 23.385826)]
UNIDADES_PULGADA = 100.0
ANCLAS = ("1", "B", "G", "IN+", "A", "X1", "inA", "L1", "p1pos", "VCC", "VDD", "VEE")
MASAS = ("0", "GND", "MASA", "TIERRA")
GLOBALES = ("vcc", "vdd", "vee")      # simbolos cuyo nombre en Multisim es la red global
INTERACTIVOS = ("pot", "capv")        # piezas con cursor: su posicion va en pos=N (%)
# colores de cable (como los guarda Multisim: 0x00BBGGRR); el osciloscopio dibuja cada canal del color del
# cable que llega a el
COLORES = {"rojo": 0x0000FF, "azul": 0xFF0000, "verde": 0x009000, "naranja": 0x0080FF, "morado": 0x800080,
           "magenta": 0xFF00FF, "cian": 0xA0A000, "negro": 0x000000, "marron": 0x204080}
CRUCE = 150            # castigo por cruzar un cable de otra red (se evita casi siempre)
SALIDA_LATERAL = 60    # castigo por salir de un pin de costado


class ErrorUhin(Exception):
    def __init__(self, linea, msg):
        Exception.__init__(self, "linea %s: %s" % (linea, msg) if linea else msg)
        self.linea = linea


# ---------------------------------------------------------------- modelo

class Comp(object):
    def __init__(self, ref, tipo, plantilla, linea):
        self.ref, self.tipo, self.p, self.linea = ref, tipo, plantilla, linea
        self.valores = {}
        self.x = self.y = None            # posicion del ancla, en pasos de grilla
        self.orient = 0
        self.ancla = None
        self.pines = {}                   # nombre -> (x, y, (dx, dy)) en unidades
        self.caja = None
        self.auto = False                 # masa agregada por el compilador
        self.global_ = None               # nombre de la red global (vcc/vdd/vee)
        self.pos = None                   # % del cursor de pot/capv (50 si no se dice)
        self.osc = {}                     # ajustes del osciloscopio (base, a, b, pa, pb, nivel; c1..c4, p1..p4)
        self.tecla = None                 # tecla de una pieza interactiva (tecla=B); si no, una libre

    def colocar(self, dx=0, dy=0):
        o = md.matriz_orientacion(self.orient)
        a = md.pin_plantilla(self.p, self.ancla)
        ax, ay = o.punto(a["x"], a["y"])
        X, Y = self.x * G + dx, self.y * G + dy
        coloc = o.por(md.Matriz(1, 0, 0, 1, X - ax, Y - ay))
        self.pines = {}
        for q in self.p["pines"]:
            px, py = coloc.punto(q["x"], q["y"])
            ddx, ddy = o.punto(q["dir"][0], q["dir"][1])
            self.pines[q["nombre"]] = (int(round(px)), int(round(py)), (int(round(ddx)), int(round(ddy))))
        c = self.p.get("caja")
        if c:
            p0, p1 = coloc.punto(c[0], c[1]), coloc.punto(c[2], c[3])
            self.caja = (min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1]))
        else:
            xs = [v[0] for v in self.pines.values()]
            ys = [v[1] for v in self.pines.values()]
            self.caja = (min(xs), min(ys), max(xs), max(ys))

    def pin(self, nombre, linea=None):
        if nombre in self.pines:
            return nombre
        for q in self.p["pines"]:
            if q["numero"] == nombre:
                return q["nombre"]
        alias = {"+": "1", "-": "2", "pos": "1", "neg": "2"}
        if alias.get(nombre) in self.pines:
            return alias[nombre]
        raise ErrorUhin(linea, "%s (%s) no tiene el pin '%s'; pines: %s" % (
            self.ref, self.tipo, nombre, " ".join(q["nombre"] for q in self.p["pines"])))


class Red(object):
    _cuenta = 0

    def __init__(self, nombre, pines, linea, por=None, orden=False, color=None):
        self.nombre, self.pines, self.linea, self.por, self.orden = nombre, pines, linea, por, orden
        self.color = color                # color de sus cables en Multisim (0x00BBGGRR); None = el normal
        Red._cuenta += 1
        self.clave = "%s#%d" % (nombre, Red._cuenta)
        self.cables = []                  # [(extremo_a, extremo_b, [puntos])]
        self.uniones = []


class Programa(object):
    def __init__(self):
        self.comps = {}
        self.orden = []
        self.redes = []
        self.cables_fijos = []
        self.masas = []                   # (ref, pin), linea: masa local bajo ese pin
        self.tests = []                   # pruebas de comportamiento (se simulan en Multisim)
        self.sims = []                    # analisis a mostrar: sim op | sim tran ... | sim ac ...
        self.titulo = ""
        self.hoja = None
        self.centrar = True
        self.avisos = []


# ---------------------------------------------------------------- lectura

_CACHE_PLANTILLAS = {}


def cargar_plantillas():
    """Biblioteca de plantillas (se lee una vez por proceso; se recarga si el archivo cambia)."""
    clave = os.path.getmtime(PLANTILLAS)
    if _CACHE_PLANTILLAS.get("t") != clave:
        with open(PLANTILLAS, encoding="utf-8") as fh:
            _CACHE_PLANTILLAS["p"] = json.load(fh)
        _CACHE_PLANTILLAS["t"] = clave
    return _CACHE_PLANTILLAS["p"]


def _orient_2pines(p, clave, linea):
    """Codigo de orientacion para h, v, h-, v- en piezas de dos pines."""
    pines = p["pines"]
    if len(pines) != 2:
        raise ErrorUhin(linea, "'%s' solo vale para piezas de dos pines; usa giro/espejo" % clave)
    a = md.pin_plantilla(p, None)
    b = [q for q in pines if q is not a][0]
    vx, vy = b["x"] - a["x"], b["y"] - a["y"]
    quiero = {"h": (1, 0), "h-": (-1, 0), "v": (0, 1), "v-": (0, -1)}[clave]
    for k in range(4):
        rx, ry = md.matriz_orientacion(k).punto(vx, vy)
        n = max(abs(rx), abs(ry)) or 1
        if (round(rx / n), round(ry / n)) == quiero:
            return k
    raise ErrorUhin(linea, "no se pudo orientar %s" % clave)


def _valor_posicional(p):
    """Nombres de los parametros que se pueden dar en orden tras el tipo."""
    orden = {"vac": ["amp", "f"], "vacp": ["vrms", "f"], "reloj": ["f", "v"],
             "vpulso": ["v1", "v2", "ancho", "periodo"]}
    if p.get("clave") in orden:
        return orden[p["clave"]]
    return ["valor"] if "valor" in p.get("parametros", {}) else []


_RX_POS = re.compile(r"^(?:en|@)$")


def leer(texto_fuente, plantillas=None):
    plantillas = plantillas or cargar_plantillas()
    prog = Programa()
    for n, crudo in enumerate(texto_fuente.splitlines(), 1):
        linea = crudo.split("#", 1)[0].strip()
        if not linea:
            continue
        t = linea.split()
        cab = t[0].lower()
        if cab == "titulo":
            prog.titulo = linea.split(None, 1)[1] if len(t) > 1 else ""
            continue
        if cab == "hoja":
            prog.hoja = t[1].upper() if len(t) > 1 else None
            continue
        if cab == "sin_centrar":
            prog.centrar = False
            continue
        if cab == "red":
            m = re.match(r"^red\s+([^:\s]+)\s*:\s*(.*)$", linea, re.I)
            if not m:
                raise ErrorUhin(n, "se esperaba 'red NOMBRE: A.pin B.pin ...'")
            nombre, resto = m.group(1), m.group(2).split()
            pines, por, orden, color = [], None, False, None
            i = 0
            while i < len(resto):
                tok = resto[i]
                if tok.lower() == "orden":
                    orden = True
                    i += 1
                    continue
                if tok.lower().startswith("color="):
                    nom = tok.split("=", 1)[1].lower()
                    if nom not in COLORES:
                        raise ErrorUhin(n, "color '%s' desconocido; hay: %s" % (nom, " ".join(sorted(COLORES))))
                    color = COLORES[nom]
                    i += 1
                    continue
                if tok.lower() == "por" and i + 1 < len(resto):
                    mm = re.match(r"^([xy])=(-?\d+(?:\.\d+)?)$", resto[i + 1].lower())
                    if not mm:
                        raise ErrorUhin(n, "despues de 'por' va x=N o y=N")
                    por = (mm.group(1), float(mm.group(2)))
                    i += 2
                    continue
                if "." not in tok:
                    raise ErrorUhin(n, "'%s' no es un pin (se escribe REF.PIN, p. ej. R1.2)" % tok)
                pines.append(tuple(tok.split(".", 1)))
                i += 1
            prog.redes.append(Red(nombre, pines, n, por, orden, color))
            continue
        if cab == "test":
            prog.tests.append(_leer_test(linea, n))
            continue
        if cab == "sim":
            prog.sims.append(_leer_sim(linea, n))
            continue
        if cab == "masa":
            for tok in t[1:]:
                if "." not in tok:
                    raise ErrorUhin(n, "'%s' no es un pin (se escribe REF.PIN)" % tok)
                prog.masas.append((tuple(tok.split(".", 1)), n))
            continue
        if cab == "cable":
            # cable A.p B.q [por x,y x,y ...]
            if len(t) < 3:
                raise ErrorUhin(n, "se esperaba 'cable A.pin B.pin [por X,Y ...]'")
            puntos = []
            if len(t) > 3 and t[3].lower() == "por":
                for xy in t[4:]:
                    x, y = xy.split(",")
                    puntos.append((float(x), float(y)))
            prog.cables_fijos.append((tuple(t[1].split(".", 1)), tuple(t[2].split(".", 1)), puntos, n))
            continue
        # componente: REF TIPO [valores] [en X,Y] [h|v|h-|v-] [giro N] [espejo] [ancla P] [k=v]
        if len(t) < 2:
            raise ErrorUhin(n, "linea no reconocida: %s" % linea)
        ref, tipo = t[0], t[1]
        if tipo not in plantillas:
            cand = [k for k in plantillas if k.lower() == tipo.lower()]
            if not cand:
                raise ErrorUhin(n, "tipo '%s' desconocido; tipos: %s" % (tipo, " ".join(sorted(plantillas))))
            tipo = cand[0]
        if ref in prog.comps:
            raise ErrorUhin(n, "%s ya esta declarado (linea %d)" % (ref, prog.comps[ref].linea))
        c = Comp(ref, tipo, plantillas[tipo], n)
        posicional = _valor_posicional(c.p)
        i = 2
        giro, espejo, hv = 0, False, None
        while i < len(t):
            tok = t[i]
            low = tok.lower()
            if _RX_POS.match(low) and i + 1 < len(t):
                xy = t[i + 1].split(",")
                if len(xy) != 2:
                    raise ErrorUhin(n, "posicion invalida '%s' (se escribe en X,Y)" % t[i + 1])
                c.x, c.y = float(xy[0]), float(xy[1])
                i += 2
                continue
            if low.startswith("@"):
                xy = tok[1:].split(",")
                c.x, c.y = float(xy[0]), float(xy[1])
                i += 1
                continue
            if low in ("h", "v", "h-", "v-"):
                hv = low
            elif low == "giro" and i + 1 < len(t):
                giro = int(t[i + 1])
                i += 1
            elif low == "espejo":
                espejo = True
            elif low == "ancla" and i + 1 < len(t):
                c.ancla = t[i + 1]
                i += 1
            elif "=" in tok and tok.split("=", 1)[0] == "pos":
                if tipo not in INTERACTIVOS:
                    raise ErrorUhin(n, "pos= solo vale para %s" % ", ".join(INTERACTIVOS))
                c.pos = _numero_test(tok.split("=", 1)[1].rstrip("%"), n)
                if not 0 <= c.pos <= 100:
                    raise ErrorUhin(n, "pos= va de 0 a 100 (%)")
            elif "=" in tok and c.p.get("instrumento") and re.match(r"^(base|a|b|pa|pb|nivel|[cp][1-4])$", tok.split("=", 1)[0]):
                # osciloscopio: base (s/div), a b / c1..c4 (V/div), pa pb / p1..p4 (posicion, div), nivel (V)
                c.osc[tok.split("=", 1)[0]] = _numero_test(tok.split("=", 1)[1], n)
            elif "=" in tok and tok.split("=", 1)[0] == "tecla":
                c.tecla = tok.split("=", 1)[1]
                if not re.match(r"^([A-Za-z]|Space)$", c.tecla):
                    raise ErrorUhin(n, "tecla= va con una letra (o Space)")
            elif "=" in tok and tok.split("=", 1)[0] == "global":
                if tipo not in GLOBALES:
                    raise ErrorUhin(n, "global= solo vale para %s" % ", ".join(GLOBALES))
                c.global_ = tok.split("=", 1)[1]
            elif "=" in tok:
                k, v = tok.split("=", 1)
                if k not in c.p.get("parametros", {}) and k not in c.p.get("modelo", {}):
                    raise ErrorUhin(n, "%s no tiene el parametro '%s' (tiene: %s)" % (
                        tipo, k, ", ".join(list(c.p.get("parametros", {})) + list(c.p.get("modelo", {}))) or "ninguno"))
                c.valores[k] = v
            else:
                if not posicional:
                    raise ErrorUhin(n, "'%s' no se entiende para %s (sin parametros en orden)" % (tok, tipo))
                c.valores[posicional.pop(0)] = tok
            i += 1
        if c.x is None:
            raise ErrorUhin(n, "%s no tiene posicion (agrega 'en X,Y')" % ref)
        if c.ancla is None:
            nombres = [q["nombre"] for q in c.p["pines"]]
            c.ancla = next((a for a in ANCLAS if a in nombres), nombres[0])
        else:
            try:
                c.ancla = md.pin_plantilla(c.p, c.ancla)["nombre"]
            except KeyError as e:
                raise ErrorUhin(n, str(e))
        if hv:
            c.orient = _orient_2pines(c.p, hv, n)
            if espejo:
                c.orient |= 0x1000
        else:
            c.orient = md.codigo_orientacion(giro, espejo)
        prog.comps[ref] = c
        prog.orden.append(ref)
    for c in prog.comps.values():
        c.colocar()
    _masas_locales(prog, plantillas)
    # validar pines de las redes
    for r in prog.redes:
        vistos = set()
        for i, (ref, pin) in enumerate(r.pines):
            if ref not in prog.comps:
                raise ErrorUhin(r.linea, "la red %s usa %s, que no esta declarado" % (r.nombre, ref))
            pin = prog.comps[ref].pin(pin, r.linea)
            r.pines[i] = (ref, pin)
            if (ref, pin) in vistos:
                raise ErrorUhin(r.linea, "%s.%s esta dos veces en la red %s" % (ref, pin, r.nombre))
            vistos.add((ref, pin))
    for (a, b, puntos, n) in prog.cables_fijos:
        pines = []
        for ref, pin in (a, b):
            if ref not in prog.comps:
                raise ErrorUhin(n, "el cable usa %s, que no esta declarado" % ref)
            pines.append((ref, prog.comps[ref].pin(pin, n)))
        r = Red("cable%d" % n, pines, n)
        pa = prog.comps[pines[0][0]].pines[pines[0][1]][:2]
        pb = prog.comps[pines[1][0]].pines[pines[1][1]][:2]
        poli = [pa] + [(int(round(x * G)), int(round(y * G))) for x, y in puntos] + [pb]
        for (x1, y1), (x2, y2) in zip(poli, poli[1:]):
            if x1 != x2 and y1 != y2:
                raise ErrorUhin(n, "el tramo %s -> %s del cable no es horizontal ni vertical" % (
                    (x1 / float(G), y1 / float(G)), (x2 / float(G), y2 / float(G))))
        r.fijo = _simplificar(poli)
        prog.redes.append(r)
    usados = {}
    for r in prog.redes:
        for rp in r.pines:
            if rp in usados:
                raise ErrorUhin(r.linea, "%s.%s ya esta en la red %s (linea %d): une las dos redes en una" % (
                    rp[0], rp[1], usados[rp].nombre, usados[rp].linea))
            usados[rp] = r
    return prog


_TIPOS_TEST = ("op", "f0", "vpp", "vmax", "vmin", "media", "thd", "ganancia", "fase", "polo", "q")


def _numero_test(tok, linea):
    try:
        return md.numero(md.sin_unidad(tok.replace(",", ".")))
    except ValueError:
        raise ErrorUhin(linea, "'%s' no es un numero" % tok)


def _leer_sim(linea_txt, n):
    """sim op | sim tran T [paso P] [empujon REF] [desde T] | sim ac F0 F1 [puntos N]  (+ [con S1])"""
    t = linea_txt.split()
    if len(t) < 2 or t[1].lower() not in ("op", "tran", "ac"):
        raise ErrorUhin(n, "se esperaba 'sim op', 'sim tran T [paso P] ...' o 'sim ac F0 F1'")
    d = {"tipo": t[1].lower(), "linea": n, "paso": None, "empujon": None, "desde": None, "puntos": 20}
    k = 2
    if d["tipo"] == "tran":
        if len(t) < 3:
            raise ErrorUhin(n, "'sim tran' necesita la duracion (sim tran 100u)")
        d["tran"] = _numero_test(t[2], n)
        k = 3
    elif d["tipo"] == "ac":
        if len(t) < 4:
            raise ErrorUhin(n, "'sim ac' necesita dos frecuencias (sim ac 1k 10M)")
        d["f0"], d["f1"] = _numero_test(t[2], n), _numero_test(t[3], n)
        k = 4
    while k < len(t):
        tok = t[k].lower()
        if tok in ("paso", "desde") and k + 1 < len(t):
            d[tok] = _numero_test(t[k + 1], n)
        elif tok == "puntos" and k + 1 < len(t):
            d["puntos"] = int(_numero_test(t[k + 1], n))
        elif tok == "empujon" and k + 1 < len(t):
            d["empujon"] = t[k + 1]
        elif tok == "con" and k + 1 < len(t):
            d.setdefault("con", []).append(t[k + 1])      # interruptor en su otra posicion
        else:
            raise ErrorUhin(n, "no entiendo '%s' en sim" % t[k])
        k += 2
    return d


def _leer_test(linea_txt, n):
    """test TIPO RED[/RED2] = VALOR [±TOL[%]] [tran T] [paso P] [empujon REF] [desde T] [@ F] [con S1]"""
    t = linea_txt.replace("+-", "±").replace("±", " ± ").split()
    if len(t) < 5 or t[1].lower() not in _TIPOS_TEST or "=" not in t:
        raise ErrorUhin(n, "se esperaba 'test %s RED = VALOR [±TOL] ...'" % "|".join(_TIPOS_TEST))
    tipo = t[1].lower()
    i = t.index("=")
    objetivo = t[2]
    if tipo in ("ganancia", "fase") and "/" not in objetivo:
        raise ErrorUhin(n, "la %s se escribe SALIDA/ENTRADA (dos redes)" % tipo)
    d = {"tipo": tipo, "objetivo": objetivo, "valor": _numero_test(t[i + 1], n), "linea": n,
         "texto": " ".join(linea_txt.split()), "tol": None, "relativa": True,
         "tran": None, "paso": None, "empujon": None, "desde": None, "f": None}
    k = i + 2
    while k < len(t):
        tok = t[k].lower()
        if tok == "±" and k + 1 < len(t):
            v = t[k + 1]
            d["relativa"] = v.endswith("%")
            d["tol"] = _numero_test(v.rstrip("%"), n) / (100.0 if d["relativa"] else 1.0)
            k += 2
            continue
        if tok in ("tran", "paso", "desde") and k + 1 < len(t):
            d[tok] = _numero_test(t[k + 1], n)
            k += 2
            continue
        if tok == "con" and k + 1 < len(t):
            d.setdefault("con", []).append(t[k + 1])      # interruptor en su otra posicion
            k += 2
            continue
        if tok == "empujon" and k + 1 < len(t):
            d["empujon"] = t[k + 1]
            k += 2
            continue
        if tok in ("@", "a") and k + 1 < len(t):
            d["f"] = _numero_test(t[k + 1], n)
            k += 2
            continue
        if tok in ("db", "v", "hz", "grados", "°"):
            k += 1
            continue
        raise ErrorUhin(n, "no entiendo '%s' en el test" % t[k])
    if tipo == "thd":
        # la THD se escribe en %: 'test thd C = 1.3% ±1' (tolerancia en puntos de %)
        d["valor"] = _numero_test(t[i + 1].rstrip("%"), n)
        if d["tol"] is not None and d["relativa"]:
            d["tol"], d["relativa"] = d["tol"] * 100.0, False
    if d["tol"] is None:
        d["tol"], d["relativa"] = {"ganancia": (1.0, False), "fase": (2.0, False), "thd": (1.0, False)}.get(tipo, (0.05, True))
    if tipo in ("f0", "vpp", "vmax", "vmin", "media", "thd") and d["tran"] is None:
        raise ErrorUhin(n, "este test necesita 'tran T' (duracion del transitorio)")
    if tipo in ("ganancia", "fase") and d["f"] is None:
        raise ErrorUhin(n, "la %s necesita '@ FRECUENCIA'" % tipo)
    return d


def cajas_rotulos(c):
    """Cajas aproximadas (x0, y0, x1, y1) de los rotulos de nombre y valor de un componente."""
    if c.tipo == "gnd" or c.caja is None:
        return []
    nombre = "" if c.tipo in GLOBALES else c.ref
    try:
        valor = md.rotulo_valor(c.p, c.valores, c.p.get("valor", "")) if c.valores else c.p.get("valor", "")
    except Exception:
        valor = c.p.get("valor", "")
    if c.p.get("modelo") and c.valores:
        valor = "XTAL_0MHz"
    if c.p.get("rotulo") and "{" not in c.p["rotulo"]:
        valor = c.p["rotulo"]          # rotulo fijo del catalogo (igual que el generador)
    valor = str(valor).strip("\n")
    if c.tipo in INTERACTIVOS:
        valor += "\n%g %%" % (c.pos if c.pos is not None else 50)     # el texto del cursor va debajo
    lugares = md.posiciones_rotulos(c.caja, list(c.pines.values()), len(valor.split("\n")))
    pos = [lugares["CIITSymTextCompName"] + (nombre,), lugares["CIITSymTextCompValue"] + (valor,)]
    out = []
    for x, y, t in pos:
        for i, renglon in enumerate(str(t).split("\n")):
            if renglon.strip():
                out.append((x, y + 14 * i, x + 7.0 * len(renglon), y + 14 * i + 13))
    return out


def _masas_locales(prog, plantillas):
    """'masa R3.2 C1.2': un simbolo de masa propio, a dos pasos del pin en su direccion."""
    for (ref, pin), n in prog.masas:
        if ref not in prog.comps:
            raise ErrorUhin(n, "masa de %s, que no esta declarado" % ref)
        c = prog.comps[ref]
        pin = c.pin(pin, n)
        x, y, (dx, dy) = c.pines[pin]
        k = 1
        while ("GND%d" % k) in prog.comps:
            k += 1
        gnd = Comp("GND%d" % k, "gnd", plantillas["gnd"], n)
        gnd.ancla = "1"
        if (dx, dy) == (0, 1):
            gx, gy = x, y + 2 * G
        elif dy == 0:
            gx, gy = x + dx * 2 * G, y + 2 * G
        else:
            # pin hacia arriba: la masa cuelga al costado del cuerpo, dos pasos fuera de el
            borde = c.caja[2] if c.caja else x
            gx, gy = int(-(-borde // G)) * G + 2 * G, y
        gnd.x, gnd.y = gx / float(G), gy / float(G)
        gnd.colocar()
        prog.comps[gnd.ref] = gnd
        prog.orden.append(gnd.ref)
        prog.redes.append(Red("0", [(ref, pin), (gnd.ref, "1")], n))


# ---------------------------------------------------------------- geometria

def _segs(puntos):
    return [(puntos[i], puntos[i + 1]) for i in range(len(puntos) - 1) if puntos[i] != puntos[i + 1]]


def _en_seg(p, s):
    (x1, y1), (x2, y2) = s
    if x1 == x2 == p[0]:
        return min(y1, y2) <= p[1] <= max(y1, y2)
    if y1 == y2 == p[1]:
        return min(x1, x2) <= p[0] <= max(x1, x2)
    return False


def _solape(s, t):
    """Longitud colineal compartida entre dos segmentos ortogonales."""
    (a1, b1), (a2, b2) = s
    (c1, d1), (c2, d2) = t
    if a1 == a2 == c1 == c2:          # verticales en la misma x
        lo, hi = max(min(b1, b2), min(d1, d2)), min(max(b1, b2), max(d1, d2))
        return max(0, hi - lo)
    if b1 == b2 == d1 == d2:          # horizontales en la misma y
        lo, hi = max(min(a1, a2), min(c1, c2)), min(max(a1, a2), max(c1, c2))
        return max(0, hi - lo)
    return 0


def _cruce(s, t):
    """Cruce propio (en el interior de ambos) entre un segmento horizontal y uno vertical."""
    (a1, b1), (a2, b2) = s
    (c1, d1), (c2, d2) = t
    if b1 == b2 and c1 == c2:
        h, v = s, t
    elif a1 == a2 and d1 == d2:
        h, v = t, s
    else:
        return False
    (hx1, hy), (hx2, _) = h
    (vx, vy1), (_, vy2) = v
    return min(hx1, hx2) < vx < max(hx1, hx2) and min(vy1, vy2) < hy < max(vy1, vy2)


def _atraviesa(s, caja, margen=1):
    (x1, y1), (x2, y2) = s
    X0, Y0, X1, Y1 = caja[0] + margen, caja[1] + margen, caja[2] - margen, caja[3] - margen
    if X0 >= X1 or Y0 >= Y1:
        return False
    if x1 == x2:
        return X0 < x1 < X1 and max(min(y1, y2), Y0) < min(max(y1, y2), Y1)
    if y1 == y2:
        return Y0 < y1 < Y1 and max(min(x1, x2), X0) < min(max(x1, x2), X1)
    return True


def _roce(s, caja, holgura=G - 1):
    """Largo de un tramo que corre pegado a un cuerpo (a menos de un paso de grilla)."""
    (x1, y1), (x2, y2) = s
    X0, Y0, X1, Y1 = caja[0] - holgura, caja[1] - holgura, caja[2] + holgura, caja[3] + holgura
    if x1 == x2:
        if not (X0 < x1 < X1):
            return 0
        return max(0, min(max(y1, y2), Y1) - max(min(y1, y2), Y0))
    if not (Y0 < y1 < Y1):
        return 0
    return max(0, min(max(x1, x2), X1) - max(min(x1, x2), X0))


def _simplificar(pts):
    out = []
    for p in pts:
        if out and out[-1] == p:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            if (a[0] == b[0] == p[0]) or (a[1] == b[1] == p[1]):
                out[-1] = p
                continue
        out.append(p)
    return out


# ---------------------------------------------------------------- trazado

DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1))
DOBLEZ = 3.0           # costo de cada esquina, en pasos de grilla
ROTULO = 6.0           # paso sobre el texto de un rotulo (se evita si hay otro camino)
ROCE = 2.0             # paso junto a un cuerpo (a un paso de grilla)
MARGEN = 10            # pasos de grilla alrededor de la red donde se busca


def _a_grilla(v, hacia):
    """Coordenada en unidades -> paso de grilla, avanzando en el sentido `hacia` si no cae justo."""
    q = v / float(G)
    if abs(q - round(q)) < 1e-6:
        return int(round(q))
    import math
    return int(math.ceil(q)) if hacia > 0 else int(math.floor(q)) if hacia < 0 else int(round(q))


class Ocupacion(object):
    """Lo que ya hay en la grilla: tramos de cable, puntos de cable, nodos y cuerpos."""

    def __init__(self):
        self.h = {}        # (X, Y) -> red: tramo horizontal de (X,Y) a (X+1,Y)
        self.v = {}        # (X, Y) -> red: tramo vertical de (X,Y) a (X,Y+1)
        self.pts = {}      # (X, Y) -> (red, 'h'|'v') puntos interiores de cable
        self.nodos = {}    # (X, Y) -> red: esquinas, puntas, uniones y pines

    def agregar_poli(self, poli_g, red):
        for (x1, y1), (x2, y2) in zip(poli_g, poli_g[1:]):
            if y1 == y2:
                for x in range(min(x1, x2), max(x1, x2)):
                    self.h[(x, y1)] = red
                for x in range(min(x1, x2) + 1, max(x1, x2)):
                    self.pts[(x, y1)] = (red, "h")
            else:
                for y in range(min(y1, y2), max(y1, y2)):
                    self.v[(x1, y)] = red
                for y in range(min(y1, y2) + 1, max(y1, y2)):
                    self.pts[(x1, y)] = (red, "v")
        for p in poli_g:
            self.nodos[p] = red
            self.pts.pop(p, None)


class Trazador(object):
    """Traza las redes en la grilla con A* (costo = largo + esquinas + cruces + roces).

    Regla de cableado: en cada red el cable principal va del primer al ultimo elemento de la
    serie y cada elemento intermedio se une a ese cable -o a una rama ya unida a el- con una
    union; un pin recibe un solo cable; ningun cable pisa un cuerpo, un pin ajeno, la esquina
    de otro cable ni se superpone con otro.
    """

    def __init__(self, prog):
        self.prog = prog
        self.cajas = [c.caja for c in prog.comps.values()]
        self.redes_hechas = {}            # red -> (cables, uniones)
        pin_red = {}
        for r in prog.redes:
            for ref, pin in r.pines:
                pin_red[prog.comps[ref].pines[pin][:2]] = r.clave
        self.pines = {}                   # punto en unidades -> red
        for c in prog.comps.values():
            for x, y, d in c.pines.values():
                self.pines[(x, y)] = pin_red.get((x, y))
        self.uniones = {}
        self.ocupado = []
        self._rehacer()

    # ------------------------------------------------ ocupacion
    def _rehacer(self):
        self.base = Ocupacion()
        self.cuerpo = set()
        self.cerca = set()
        for caja in self.cajas:
            X0, Y0 = int(caja[0] // G), int(caja[1] // G)
            X1, Y1 = int(-(-caja[2] // G)), int(-(-caja[3] // G))
            for X in range(X0 - 1, X1 + 2):
                for Y in range(Y0 - 1, Y1 + 2):
                    x, y = X * G, Y * G
                    # el borde del cuerpo tambien: ahi nacen las patitas de los pines
                    if caja[0] <= x <= caja[2] and caja[1] <= y <= caja[3]:
                        self.cuerpo.add((X, Y))
                    elif caja[0] - G < x < caja[2] + G and caja[1] - G < y < caja[3] + G:
                        self.cerca.add((X, Y))
        self.rotulos = set()
        for c in self.prog.comps.values():
            for (rx0, ry0, rx1, ry1) in cajas_rotulos(c):
                for X in range(int(rx0 // G), int(-(-rx1 // G)) + 1):
                    for Y in range(int(ry0 // G), int(-(-ry1 // G)) + 1):
                        if rx0 <= X * G <= rx1 and ry0 <= Y * G <= ry1:
                            self.rotulos.add((X, Y))
        for (x, y), red in self.pines.items():
            g = self._pin_grilla((x, y, (0, 0)))[0]
            self.base.nodos[g] = red if red is not None else "__libre__"
        # las patitas de los pines (del extremo hacia el cuerpo) tambien son cuerpo: algunos
        # simbolos (operacionales) las tienen de dos pasos de grilla
        for c in self.prog.comps.values():
            x0, y0, x1, y1 = c.caja
            for x, y, (dx, dy) in c.pines.values():
                if (dx, dy) == (0, 0):
                    continue
                X, Y = _a_grilla(x, dx), _a_grilla(y, dy)
                for k in range(1, 6):
                    px, py = (X - dx * k) * G, (Y - dy * k) * G
                    if x0 <= px <= x1 and y0 <= py <= y1:
                        break
                    self.cuerpo.add((X - dx * k, Y - dy * k))
        self.ocupado = []
        self.uniones = {}
        for red, (cables, uniones) in self.redes_hechas.items():
            self._ocupar_base(red, cables, uniones)

    def _ocupar_base(self, red, cables, uniones):
        for ea, eb, poli in cables:
            self.base.agregar_poli(self._poli_grilla(poli), red)
            for sg in _segs(poli):
                self.ocupado.append((sg, red))
        for u in uniones:
            self.base.nodos[(u[0] // G, u[1] // G)] = red
            self.uniones[u] = red

    def ocupar(self, red, cables, uniones):
        self.redes_hechas[red] = (list(cables), list(uniones))
        self._ocupar_base(red, cables, uniones)

    def quitar(self, red):
        if red in self.redes_hechas:
            del self.redes_hechas[red]
            self._rehacer()

    def agregar_pin(self, pt, red):
        self.pines[pt] = red
        self.base.nodos[self._pin_grilla((pt[0], pt[1], (0, 0)))[0]] = red

    def agregar_caja(self, caja):
        self.cajas.append(caja)
        self._rehacer()

    @staticmethod
    def _pin_grilla(pin):
        """(punto de grilla de salida, tramo previo en unidades) para un pin quizas fuera de grilla."""
        x, y, (dx, dy) = pin
        X, Y = _a_grilla(x, dx), _a_grilla(y, dy)
        previo = [] if (X * G, Y * G) == (x, y) else [(x, y)]
        return (X, Y), previo

    @staticmethod
    def _poli_grilla(poli):
        out = []
        for x, y in poli:
            p = (int(round(x / float(G))), int(round(y / float(G))))
            if not out or out[-1] != p:
                out.append(p)
        return out

    # ------------------------------------------------ A*
    def buscar(self, red, origen, metas, capa, limites):
        """A* desde el pin `origen` hasta algun punto de `metas`.

        metas: {(X, Y): {indice_dir_llegada: castigo}}; capa: Ocupacion de la red en curso.
        Devuelve (puntos de grilla, costo) o (None, inf).
        """
        import heapq
        (X0, Y0), previo = self._pin_grilla(origen)
        d0 = origen[2]
        xs = [m[0] for m in metas] + [X0]
        ys = [m[1] for m in metas] + [Y0]
        mx0, mx1, my0, my1 = min(xs), max(xs), min(ys), max(ys)
        bx0, by0, bx1, by1 = limites

        def h(X, Y):
            return max(0, mx0 - X, X - mx1) + max(0, my0 - Y, Y - my1)

        base, cuerpo, cerca, rotulos = self.base, self.cuerpo, self.cerca, self.rotulos
        abiertos = [(h(X0, Y0), 0.0, X0, Y0, -1)]
        mejor = {(X0, Y0, -1): 0.0}
        padre = {}
        fin = None
        while abiertos:
            f, g, X, Y, d = heapq.heappop(abiertos)
            if g > mejor.get((X, Y, d), 1e18):
                continue
            if d >= 0 and (X, Y) in metas and d in metas[(X, Y)] and (X, Y) != (X0, Y0):
                fin = (X, Y, d)
                g_fin = g + metas[(X, Y)][d]
                break
            for nd, (dx, dy) in enumerate(DIRS):
                if d >= 0 and nd == (d + 2) % 4:
                    continue
                paso = 1.0
                if d < 0:   # primer tramo: en la direccion del pin
                    if (dx, dy) == d0:
                        pass
                    elif (dx, dy) == (-d0[0], -d0[1]):
                        continue
                    else:
                        paso += SALIDA_LATERAL
                elif nd != d:
                    # doblar sobre un cable ajeno o propio = tocarlo
                    if (X, Y) in base.pts or (X, Y) in capa.pts:
                        continue
                    paso += DOBLEZ
                X2, Y2 = X + dx, Y + dy
                if not (bx0 <= X2 <= bx1 and by0 <= Y2 <= by1):
                    continue
                if (X2, Y2) in cuerpo:
                    continue
                if dy == 0:
                    k = (min(X, X2), Y)
                    if k in base.h or k in capa.h:
                        continue
                else:
                    k = (X, min(Y, Y2))
                    if k in base.v or k in capa.v:
                        continue
                es_meta = (X2, Y2) in metas
                if not es_meta:
                    if (X2, Y2) in base.nodos or (X2, Y2) in capa.nodos:
                        continue
                    p = base.pts.get((X2, Y2))
                    if p is not None:
                        paso += CRUCE if p[0] != red else 300
                    elif (X2, Y2) in capa.pts:
                        continue          # cruzar la propia red en construccion sin union
                    if (X2, Y2) in cerca:
                        paso += ROCE
                    if (X2, Y2) in rotulos:
                        paso += ROTULO
                g2 = g + paso
                clave = (X2, Y2, nd)
                if g2 < mejor.get(clave, 1e18):
                    mejor[clave] = g2
                    padre[clave] = (X, Y, d)
                    heapq.heappush(abiertos, (g2 + h(X2, Y2), g2, X2, Y2, nd))
        if fin is None:
            return None, float("inf")
        camino = [fin[:2]]
        k = fin
        while k in padre:
            k = padre[k]
            camino.append(k[:2])
        camino.reverse()
        return camino, g_fin

    def _limites(self, pts_unidades, extra=MARGEN):
        xs = [p[0] / float(G) for p in pts_unidades]
        ys = [p[1] / float(G) for p in pts_unidades]
        return (int(min(xs)) - extra, int(min(ys)) - extra, int(max(xs)) + extra + 1, int(max(ys)) + extra + 1)

    def _a_unidades(self, origen, camino, destino=None):
        """Camino de grilla -> polilinea en unidades, con los tramos previos de pines fuera de grilla."""
        _, previo = self._pin_grilla(origen)
        pts = list(previo) + [(X * G, Y * G) for X, Y in camino]
        if destino is not None:
            _, prev2 = self._pin_grilla(destino)
            pts += prev2[::-1]
        return _simplificar(pts)

    def ruta_pin_pin(self, red, a, b, capa):
        (Xb, Yb), _ = self._pin_grilla(b)
        d = b[2]
        metas = {}
        llegada = DIRS.index((-d[0], -d[1])) if (-d[0], -d[1]) in DIRS else None
        castigos = {}
        for i, dd in enumerate(DIRS):
            if i == llegada:
                castigos[i] = 0.0
            elif dd == d:
                continue
            else:
                castigos[i] = SALIDA_LATERAL
        metas[(Xb, Yb)] = castigos
        lim = self._limites([a[:2], b[:2]])
        camino, c = self.buscar(red, a, metas, capa, lim)
        if camino is None:
            lim = self._limites([a[:2], b[:2]], 40)
            camino, c = self.buscar(red, a, metas, capa, lim)
        if camino is None:
            return None, float("inf")
        return self._a_unidades(a, camino, b), c

    def ruta_toma(self, red, p, capa, cables):
        """Une el pin p a un punto interior de los cables de la red (llegada perpendicular)."""
        metas = {}
        pts_red = []
        for ea, eb, poli in cables:
            for (x1, y1), (x2, y2) in _segs(poli):
                g1 = (int(round(x1 / float(G))), int(round(y1 / float(G))))
                g2 = (int(round(x2 / float(G))), int(round(y2 / float(G))))
                pts_red += [(x1, y1), (x2, y2)]
                if g1[1] == g2[1]:
                    for X in range(min(g1[0], g2[0]) + 1, max(g1[0], g2[0])):
                        if (X, g1[1]) not in capa.nodos and (X, g1[1]) not in self.base.nodos:
                            metas[(X, g1[1])] = {1: 2.0, 3: 2.0}
                else:
                    for Y in range(min(g1[1], g2[1]) + 1, max(g1[1], g2[1])):
                        if (g1[0], Y) not in capa.nodos and (g1[0], Y) not in self.base.nodos:
                            metas[(g1[0], Y)] = {0: 2.0, 2: 2.0}
        # una union de tres cables admite un cuarto por su lado libre (cruz con punto): evita
        # dos uniones a un paso de distancia cuando dos pines se enfrentan sobre el cable
        for ea, eb, poli in cables:
            for e in (ea, eb):
                if e[0] != "union":
                    continue
                P = (int(round(e[1][0] / float(G))), int(round(e[1][1] / float(G))))
                libres = {}
                for i, (dx, dy) in enumerate(DIRS):
                    k = (min(P[0], P[0] + dx), P[1]) if dy == 0 else (P[0], min(P[1], P[1] + dy))
                    ocupado = (k in capa.h or k in self.base.h) if dy == 0 else (k in capa.v or k in self.base.v)
                    if not ocupado:
                        libres[(i + 2) % 4] = 6.0      # llegar viniendo de ese lado, con castigo leve
                if len(libres) == 1:
                    metas.setdefault(P, {}).update(libres)
        if not metas:
            return None, None, float("inf")
        lim = self._limites(pts_red + [p[:2]])
        camino, c = self.buscar(red, p, metas, capa, lim)
        if camino is None:
            camino, c = self.buscar(red, p, metas, capa, self._limites(pts_red + [p[:2]], 40))
        if camino is None:
            return None, None, float("inf")
        P = (camino[-1][0] * G, camino[-1][1] * G)
        return self._a_unidades(p, camino), P, c

    @staticmethod
    def partir_en(cables, P):
        """Parte el cable que pasa por P (punto interior de un tramo)."""
        for ic, (ea, eb, poli) in enumerate(cables):
            for js, sg in enumerate(_segs(poli)):
                if _en_seg(P, sg) and P != sg[0] and P != sg[1]:
                    a = poli[:js + 1] + [P]
                    b = [P] + poli[js + 1:]
                    cables[ic] = (ea, ("union", P), _simplificar(a))
                    cables.insert(ic + 1, (("union", P), eb, _simplificar(b)))
                    return True
        return False

    def _con_tomas(self, red, primero, ultimo, resto, orden, tope):
        capa = Ocupacion()
        for q in [primero, ultimo] + list(resto):
            capa.nodos[self._pin_grilla(q)[0]] = red
        poli, c = self.ruta_pin_pin(red, primero, ultimo, capa)
        if poli is None or (tope is not None and c >= tope):
            return None
        cables = [(("pin", primero), ("pin", ultimo), poli)]
        capa.agregar_poli(self._poli_grilla(poli), red)
        uniones, total = [], c
        if not orden:
            resto = sorted(resto, key=lambda p: min(abs(p[0] - q[0]) + abs(p[1] - q[1]) for q in poli))
        for p in resto:
            del capa.nodos[self._pin_grilla(p)[0]]
            tpoli, P, ct = self.ruta_toma(red, p, capa, cables)
            if tpoli is None:
                return None
            total += ct
            if tope is not None and total >= tope:
                return None
            self.partir_en(cables, P)
            cables.append((("pin", p), ("union", P), tpoli))
            capa.agregar_poli(self._poli_grilla(tpoli), red)
            capa.nodos[self._pin_grilla(p)[0]] = red
            if P not in uniones:
                uniones.append(P)
        return cables, uniones, total

    def trazar_red(self, red, pines, orden=False):
        """Cable principal entre los extremos de la serie y tomas para los intermedios."""
        if len(pines) == 2:
            capa = Ocupacion()
            poli, c = self.ruta_pin_pin(red, pines[0], pines[1], capa)
            if poli is None:
                raise ErrorUhin(None, "la red %s no tiene camino libre entre sus pines" % red)
            return [(("pin", pines[0]), ("pin", pines[1]), poli)], [], c
        if orden:
            pares = [(pines[0], pines[-1])]
        else:
            pares = [(pines[i], pines[j]) for i in range(len(pines)) for j in range(i + 1, len(pines))]
            pares.sort(key=lambda ab: -(abs(ab[0][0] - ab[1][0]) + abs(ab[0][1] - ab[1][1])))
            pares = pares[:8]
        mejor = None
        for primero, ultimo in pares:
            resto = [p for p in pines if p is not primero and p is not ultimo]
            r = self._con_tomas(red, primero, ultimo, resto, orden, mejor[2] if mejor else None)
            if r is not None and (mejor is None or r[2] < mejor[2]):
                mejor = r
        if mejor is None:
            raise ErrorUhin(None, "la red %s no tiene camino libre (mueve algun componente)" % red)
        return mejor

    # ------------------------------------------------ tronco forzado (por x=N / por y=N)
    def costo(self, poli, red, extremos=(), propios=()):
        """Costo de una polilinea con las mismas reglas que A* (para tramos dados de antemano)."""
        c = 0.0
        segs = _segs(poli)
        c += sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in segs) / float(G) + DOBLEZ * max(0, len(poli) - 2)
        for sg in segs:
            for caja in self.cajas:
                if _atraviesa(sg, caja):
                    c += 1000
            for t, r in self.ocupado:
                if _solape(sg, t) > 0:
                    c += 1000
                elif _cruce(sg, t):
                    c += CRUCE if r != red else 300
            for t in propios:
                if _solape(sg, t) > 0:
                    c += 300
            for pt in list(self.pines) + list(self.uniones):
                if pt not in extremos and _en_seg(pt, sg):
                    c += 1000
        return c

    def trazar_tronco(self, red, pines, eje, T):
        """Tronco recto en y=T (eje 'y') o x=T (eje 'x'), del primer al ultimo brazo."""
        brazos = []
        for pin in pines:
            x, y, (dx, dy) = pin
            if eje == "y":
                if y == T:
                    b = [(x, y)]
                elif dx == 0:
                    b = [(x, y), (x, T)]
                else:
                    b = [(x, y), (x + dx * G, y), (x + dx * G, T)]
            else:
                if x == T:
                    b = [(x, y)]
                elif dy == 0:
                    b = [(x, y), (T, y)]
                else:
                    b = [(x, y), (x, y + dy * G), (T, y + dy * G)]
            brazos.append((pin, _simplificar(b)))
        idx = 0 if eje == "y" else 1
        brazos.sort(key=lambda pb: (pb[1][-1][idx], pb[1][-1][1 - idx]))
        pts = [pb[1][-1] for pb in brazos]
        if len(brazos) == 2:
            poli = _simplificar(brazos[0][1] + brazos[1][1][::-1])
            return [(("pin", brazos[0][0]), ("pin", brazos[1][0]), poli)], [], self.costo(poli, red, {p[:2] for p in pines})
        emp = pts[1:-1]
        cables = [(("pin", brazos[0][0]), ("union", emp[0]), _simplificar(brazos[0][1] + [emp[0]]))]
        for i in range(len(emp) - 1):
            if emp[i] != emp[i + 1]:
                cables.append((("union", emp[i]), ("union", emp[i + 1]), [emp[i], emp[i + 1]]))
        cables.append((("union", emp[-1]), ("pin", brazos[-1][0]), _simplificar([emp[-1]] + brazos[-1][1][::-1])))
        castigo = 0
        for pin, b in brazos[1:-1]:
            if len(b) == 1:
                castigo += 400
                continue
            cables.append((("pin", pin), ("union", b[-1]), b))
        total = castigo
        for ea, eb, poli in cables:
            ext = {e[1][:2] if e[0] == "pin" else e[1] for e in (ea, eb)}
            total += self.costo(poli, red, ext)
        return cables, sorted(set(emp)), total


def _masa_auto(prog, red, t):
    """Cuelga un simbolo de masa del tramo horizontal mas bajo de una red 0/GND ya trazada."""
    if any(prog.comps[ref].tipo == "gnd" for ref, _ in red.pines):
        return
    plantillas = cargar_plantillas()
    k = 1
    while ("GND%d" % k) in prog.comps:
        k += 1
    c = Comp("GND%d" % k, "gnd", plantillas["gnd"], red.linea)
    c.auto, c.ancla = True, "1"
    segs = []
    for ea, eb, poli in red.cables:
        for sg in _segs(poli):
            if sg[0][1] == sg[1][1]:
                segs.append((sg[0][1], sg))
    segs.sort(key=lambda x: -x[0])
    mejor = None
    for y, sg in segs[:4]:
        x0, x1 = sorted((sg[0][0], sg[1][0]))
        medio = (x0 + x1) / 2.0
        for xg in sorted(range((x0 // G + 1) * G, x1, G), key=lambda v: abs(v - medio)):
            if (xg, y) in t.uniones or (xg, y) in t.pines:
                continue
            if (xg // G, y // G) in t.base.nodos:
                continue
            for baja in (2, 3):
                c.x, c.y = xg / float(G), (y + baja * G) / float(G)
                c.colocar()
                pin = c.pines["1"]
                poli = [pin[:2], (xg, y)]
                costo = t.costo(poli, red.clave, {pin[:2], (xg, y)}) + abs(xg - medio) / G * 0.2 + baja
                if any(_atraviesa(q, c.caja, 0) for q, r in t.ocupado):
                    costo += 1000
                if any(_cajas_se_tocan(c.caja, o) for o in t.cajas):
                    costo += 1000
                if mejor is None or costo < mejor[0]:
                    mejor = (costo, xg, y, baja)
            if mejor and mejor[0] < 8:
                break
        if mejor and mejor[0] < 8:
            break
    if mejor is None or mejor[0] >= 1000:
        pines = [prog.comps[ref].pines[pin] for ref, pin in red.pines]
        c.x = round(sum(p[0] for p in pines) / len(pines) / G)
        c.y = round(max(p[1] for p in pines) / G) + 3
        c.colocar()
        prog.comps[c.ref] = c
        prog.orden.append(c.ref)
        prog.avisos.append("la masa de la red %s no encontro un riel horizontal libre: agrega un gnd a mano" % red.nombre)
        return
    costo, xg, y, baja = mejor
    c.x, c.y = xg / float(G), (y + baja * G) / float(G)
    c.colocar()
    prog.comps[c.ref] = c
    prog.orden.append(c.ref)
    red.pines.append((c.ref, "1"))
    cables = list(red.cables)
    t.partir_en(cables, (xg, y))
    cables.append((("pin", (c.ref, "1")), ("union", (xg, y)), [c.pines["1"][:2], (xg, y)]))
    red.cables = cables
    red.uniones.append((xg, y))
    t.pines[c.pines["1"][:2]] = red.clave
    t.cajas.append(c.caja)
    t.redes_hechas[red.clave] = (list(red.cables), list(red.uniones))
    t._rehacer()


def _cajas_se_tocan(a, b, margen=2):
    return not (a[2] + margen <= b[0] or b[2] + margen <= a[0] or a[3] + margen <= b[1] or b[3] + margen <= a[1])


def _trazar_una(prog, t, r):
    if getattr(r, "fijo", None):
        r.cables = [(("pin", r.pines[0]), ("pin", r.pines[1]), list(r.fijo))]
        r.uniones = []
        t.ocupar(r.clave, r.cables, [])
        return
    # pines en el mismo punto (una pieza apoyada en otra): Multisim los une con un cable de largo
    # cero y el resto de la red se traza como si fueran uno solo
    pines, refpin, pegados = [], {}, []
    for ref, pin in r.pines:
        p = prog.comps[ref].pines[pin]
        if p[:2] in refpin:
            pegados.append((("pin", refpin[p[:2]]), ("pin", (ref, pin)), [tuple(p[:2]), tuple(p[:2])]))
            continue
        refpin[p[:2]] = (ref, pin)
        pines.append(p)
    if pegados and len(pines) == 1:
        r.cables, r.uniones, r.costo = pegados, [], 0.0
        t.ocupar(r.clave, r.cables, [])
        return
    if len(pines) < 2:
        prog.avisos.append("linea %d: la red %s tiene un solo pin" % (r.linea, r.nombre))
        r.cables, r.uniones = [], []
        return
    try:
        if r.por:
            eje, v = r.por
            cables, uniones, c = t.trazar_tronco(r.clave, pines, eje, int(round(v * G)))
        else:
            cables, uniones, c = t.trazar_red(r.clave, pines, orden=r.orden)
    except ErrorUhin as e:
        prog.avisos.append("linea %s: %s; la red quedo sin cable" % (r.linea, e))
        r.cables, r.uniones = [], []
        return
    r.cables = []
    for ea, eb, poli in cables:
        ea = ("pin", refpin[ea[1][:2]]) if ea[0] == "pin" else ea
        eb = ("pin", refpin[eb[1][:2]]) if eb[0] == "pin" else eb
        r.cables.append((ea, eb, poli))
    r.cables += pegados
    r.uniones = uniones
    r.costo = c
    t.ocupar(r.clave, r.cables, uniones)
    if r.nombre.upper() in MASAS:
        _masa_auto(prog, r, t)


def _quitar_masa_auto(prog, r, t):
    for ref, pin in list(r.pines):
        c = prog.comps[ref]
        if c.auto:
            r.pines.remove((ref, pin))
            del prog.comps[ref]
            prog.orden.remove(ref)
            if c.caja in t.cajas:
                t.cajas.remove(c.caja)
            t.pines.pop(c.pines["1"][:2], None)


def _puntaje(prog):
    av = revisar(prog)
    malas = {}
    for k, peso in (("cruces", 1), ("solapes", 5), ("toques", 5)):
        for x in av[k]:
            for red in (x[:2] if k != "toques" else x[:1]):
                malas[red] = malas.get(red, 0) + peso
    for red, ref, sg in av["atraviesa"]:
        malas[red] = malas.get(red, 0) + 5
    largo = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for r in prog.redes for _, _, poli in r.cables
                for a, b in _segs(poli)) / float(G)
    return sum(malas.values()) * 1000 + largo, malas


def trazar(prog, vueltas=3):
    t = Trazador(prog)
    # primero las redes de mas pines: fijan los cables principales
    for r in sorted(prog.redes, key=lambda r: (not getattr(r, "fijo", None), -len(r.pines))):
        _trazar_una(prog, t, r)
    # arrancar y volver a trazar las redes con cruces o choques, con todas las demas puestas
    puntaje, malas = _puntaje(prog)
    for _ in range(vueltas):
        if not malas:
            break
        mejoro = False
        for nombre in sorted(malas, key=lambda n: -malas[n]):
            r = [x for x in prog.redes if x.clave == nombre][0]
            if getattr(r, "fijo", None):
                continue
            copia = (list(r.cables), list(r.uniones), list(r.pines),
                     {k: v for k, v in prog.comps.items() if v.auto}, list(prog.orden), list(t.cajas), dict(t.pines))
            t.quitar(nombre)
            _quitar_masa_auto(prog, r, t)
            t._rehacer()
            try:
                _trazar_una(prog, t, r)
                nuevo, nmalas = _puntaje(prog)
            except ErrorUhin:
                nuevo = float("inf")
            if nuevo < puntaje - 1e-6:
                puntaje, malas, mejoro = nuevo, nmalas, True
            else:
                for k in [k for k, v in prog.comps.items() if v.auto]:
                    del prog.comps[k]
                r.cables, r.uniones, r.pines = copia[0], copia[1], copia[2]
                prog.comps.update(copia[3])
                prog.orden[:] = copia[4]
                t.cajas[:] = copia[5]
                t.pines.clear()
                t.pines.update(copia[6])
                t.redes_hechas[nombre] = (list(r.cables), list(r.uniones))
                t._rehacer()
        if not mejoro:
            break
    return t


# ---------------------------------------------------------------- revision

def revisar(prog):
    """Avisos del trazado: solapes, cruces, cables sobre cuerpos, toques a pines ajenos."""
    out = {"solapes": [], "cruces": [], "atraviesa": [], "toques": [], "uniones": [], "rotulos": []}
    segs = []
    for r in prog.redes:
        for ea, eb, poli in r.cables:
            for s in _segs(poli):
                segs.append((s, r.clave))
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            (s, a), (t, b) = segs[i], segs[j]
            if _solape(s, t) > 0:
                out["solapes"].append((a, b, s, t))
            elif a != b and _cruce(s, t):
                out["cruces"].append((a, b, s, t))
    for s, r in segs:
        for c in prog.comps.values():
            if _atraviesa(s, c.caja):
                out["atraviesa"].append((r, c.ref, s))
            for caja in cajas_rotulos(c):
                if _atraviesa(s, caja, 0):
                    out["rotulos"].append((r, c.ref, s))
                    break
    pin_red = {}
    for r in prog.redes:
        for ref, pin in r.pines:
            pin_red[prog.comps[ref].pines[pin][:2]] = r.clave
    for c in prog.comps.values():
        for nombre, (x, y, d) in c.pines.items():
            pata = ((x, y), (x - d[0] * G, y - d[1] * G))   # del pin hacia el cuerpo
            for s, r in segs:
                if _en_seg((x, y), s) and pin_red.get((x, y)) != r:
                    out["toques"].append((r, "%s.%s" % (c.ref, nombre), s))
                elif d != (0, 0) and (_cruce(s, pata) or (_en_seg(pata[1], s) and not _en_seg((x, y), s))):
                    out["toques"].append((r, "patita de %s.%s" % (c.ref, nombre), s))
    for r in prog.redes:
        for u in r.uniones:
            n = sum(1 for ea, eb, poli in r.cables for e in (ea, eb) if e[0] == "union" and tuple(e[1]) == tuple(u))
            if n < 3:
                out["uniones"].append((r.clave, u, n))
    return out


# ---------------------------------------------------------------- hoja y emision

def _caja_total(prog):
    xs, ys = [], []
    for c in prog.comps.values():
        xs += [c.caja[0], c.caja[2]]
        ys += [c.caja[1], c.caja[3]]
    for r in prog.redes:
        for ea, eb, poli in r.cables:
            xs += [p[0] for p in poli]
            ys += [p[1] for p in poli]
    return min(xs), min(ys), max(xs), max(ys)


def ajustar_hoja(prog):
    x0, y0, x1, y1 = _caja_total(prog)
    margen = 30   # rotulos a la derecha y arriba
    ancho, alto = (x1 - x0) + 2 * margen, (y1 - y0) + 2 * margen
    hoja = None
    for nombre, w, h in HOJAS:
        if prog.hoja and nombre != prog.hoja:
            continue
        if ancho <= w * UNIDADES_PULGADA - 20 and alto <= h * UNIDADES_PULGADA - 20:
            hoja = (nombre, w, h)
            break
    if hoja is None:
        hoja = HOJAS[-1] if not prog.hoja else [h for h in HOJAS if h[0] == prog.hoja][0]
        prog.avisos.append("el circuito no cabe holgado en la hoja %s" % hoja[0])
    dx = dy = 0
    if prog.centrar:
        W, H = hoja[1] * UNIDADES_PULGADA, hoja[2] * UNIDADES_PULGADA
        dx = int(round(((W - (x1 - x0)) / 2.0 - x0) / G)) * G
        dy = int(round(((H - (y1 - y0)) / 2.0 - y0) / G)) * G
    return hoja, dx, dy


def emitir(prog, ruta, nodos=True, nombres_red=False):
    hoja, dx, dy = ajustar_hoja(prog)
    g = md.Generador()
    g.tamano_hoja(hoja[1], hoja[2])
    # teclas de las piezas interactivas: la de cada una si esta libre, si no la siguiente letra libre (dos
    # piezas con la misma tecla se moverian juntas en Multisim)
    teclas, usadas = {}, set()
    for ref in prog.orden:
        c = prog.comps[ref]
        if c.tecla:
            teclas[ref] = c.tecla
            usadas.add(c.tecla.upper())
    # primero los interruptores: conservan su tecla (S1 = A en las dos versiones de un circuito)
    for ref in sorted(prog.orden, key=lambda r: 0 if prog.comps[r].tipo in ("spst", "spdt", "pulsador") else 1):
        c = prog.comps[ref]
        if ref in teclas:
            continue
        propia = md.tecla_de(c.p) if c.tipo in INTERACTIVOS + ("spst", "spdt", "pulsador") else None
        if not propia:
            continue
        if propia.upper() in usadas:
            propia = next(l for l in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if l not in usadas)
        teclas[ref] = propia
        usadas.add(propia.upper())
    for ref in prog.orden:
        c = prog.comps[ref]
        if c.tipo == "gnd":
            refdes = "0"
        elif c.tipo in GLOBALES:
            refdes = c.global_ or c.tipo.upper()
        else:
            refdes = ref
        valores = dict(c.valores)
        ax, ay, _ = c.pines[c.ancla]
        g.agregar(c.p, refdes, ax + dx, ay + dy, c.orient, valores=valores or None, ancla=c.ancla, clave_ref=ref,
                  red_global=(c.global_ or c.tipo.upper()) if c.tipo in GLOBALES else None,
                  posicion=c.pos, tecla=teclas.get(ref) if teclas.get(ref) != md.tecla_de(c.p) else None)
        if c.osc:
            g.ajustar_osciloscopio(refdes, c.p.get("clave", c.tipo), c.osc)
    # simulacion interactiva (boton Run) y transitorio con el paso de la linea 'sim tran'; con 'empujon'
    # (oscilador) arranca desde cero, como al encender la fuente
    trans = [s for s in prog.sims if s["tipo"] == "tran"]
    if trans:
        s = trans[0]
        g.simulacion(s["tran"], s["paso"] or s["tran"] / 50000.0, bool(s["empujon"]))
    plantillas = cargar_plantillas()
    numero = 0
    usados_red = set()
    for r in prog.redes:
        if not r.cables:
            continue
        masa = r.nombre.upper() in MASAS or any(prog.comps[ref].tipo == "gnd" for ref, _ in r.pines)
        globales_red = [prog.comps[ref] for ref, _ in r.pines if prog.comps[ref].tipo in GLOBALES]
        if masa:
            nombre = "0"
        elif globales_red:
            # una red con simbolo VCC/VDD/VEE se llama como el (Multisim la renombra al abrir)
            nombre = globales_red[0].global_ or globales_red[0].tipo.upper()
        elif nombres_red and re.match(r"^[A-Za-z][A-Za-z0-9_]*$", r.nombre) and r.nombre not in usados_red:
            nombre = r.nombre          # la red se llama igual en Multisim y en la simulacion: V(C)
            usados_red.add(nombre)
        else:
            numero += 1
            while str(numero) in usados_red:
                numero += 1
            nombre = numero
        r.numero = nombre
        clave_nodo = "__nodo0__" if masa else "__nodo__"
        nid = (g.nodo(nombre, r.pines, plantillas[clave_nodo]["atributos"])
               if nodos and clave_nodo in plantillas else None)
        for ea, eb, poli in r.cables:
            pts = [(x + dx, y + dy) for x, y in poli]
            a = ("pin",) + tuple(ea[1]) if ea[0] == "pin" else ("union", ea[1][0] + dx, ea[1][1] + dy)
            b = ("pin",) + tuple(eb[1]) if eb[0] == "pin" else ("union", eb[1][0] + dx, eb[1][1] + dy)
            g.cable(a, b, pts, nodo=nid, color=r.color)
    g.guardar(ruta)
    return hoja, (dx, dy)


# ---------------------------------------------------------------- verificacion en Multisim

def _es_global(c):
    return c.tipo == "gnd" or c.tipo in GLOBALES


def _nombre_global(c):
    return "0" if c.tipo == "gnd" else (c.global_ or c.tipo.upper())


def redes_esperadas(prog):
    """[(es_masa, frozenset((ref, pin)))]: las redes que debe listar el reporte de Multisim.

    Las masas y los simbolos de alimentacion global unen todas las redes que los tocan (en
    Multisim son una sola red por nombre) y no salen como pines; los instrumentos tampoco.
    """
    grupos = []
    for r in prog.redes:
        g = set((ref, pin) for ref, pin in r.pines
                if not _es_global(prog.comps[ref]) and prog.comps[ref].p.get("grupo") != "Instruments")
        globales = set(_nombre_global(prog.comps[ref]) for ref, _ in r.pines if _es_global(prog.comps[ref]))
        if r.nombre.upper() in MASAS:
            globales.add("0")
        grupos.append([g, globales, len(r.pines)])
    # unir por nombre global
    fusion = True
    while fusion:
        fusion = False
        for i in range(len(grupos)):
            for j in range(i + 1, len(grupos)):
                if grupos[i][1] & grupos[j][1]:
                    grupos[i][0] |= grupos[j][0]
                    grupos[i][1] |= grupos[j][1]
                    grupos[i][2] += grupos[j][2]
                    del grupos[j]
                    fusion = True
                    break
            if fusion:
                break
    out = []
    for g, globales, n in grupos:
        masa = "0" in globales
        # una red que une un pin solo con instrumentos sale en el reporte con ese unico pin
        if len(g) >= 2 or (g and (globales or n >= 2)):
            out.append((masa, frozenset(g)))
    return out


# piezas cosechadas con las que la API de 32 bits se cae al abrir el archivo que genera UHIN pero
# abre bien el que Multisim ya guardo una vez: antes de verificar, Multisim lo vuelve a guardar
NORMALIZAR_ANTES = {"AD633"}


def verificar(prog, ruta, imagen=None):
    import multisim_com
    netlist = os.path.splitext(ruta)[0] + "_netlist.txt"
    if any(c.tipo in NORMALIZAR_ANTES for c in prog.comps.values()):
        for _ in range(2):
            try:
                multisim_com.normalizar(ruta)
                break
            except RuntimeError:
                continue
    r = multisim_com.revisar(ruta, imagen=imagen, netlist=netlist)
    if not r.get("ok"):
        return False, ["Multisim no abrio el archivo: %s %s" % (r.get("error"), r.get("error_multisim") or "")], r
    nombres_globales = {"Ground"} | {_nombre_global(c) for c in prog.comps.values() if _es_global(c)}
    refs = set(prog.comps)

    def _seccion(a):
        # las piezas de varias secciones (CD40106: 6 compuertas) salen como U1A, U1B...
        return a[:-1] if a not in refs and a[:-1] in refs and a[-1:].isalpha() else a

    def _oculto(a, b):
        # pines de alimentacion ocultos de los CMOS (VDD, VSS): no estan en el simbolo
        c = prog.comps.get(a)
        return (c is not None and b in ("VDD", "VSS", "VCC", "GND")
                and b not in [q["nombre"] for q in c.p.get("pines", [])])
    obtenidas = []
    for nombre, miembros in (r.get("red") or {}).items():
        miembros = [(_seccion(a), b) for a, b in miembros]
        g = frozenset((a, b) for a, b in miembros if a not in nombres_globales and not _oculto(a, b))
        if g:
            obtenidas.append((nombre == "0" or any(a == "Ground" for a, _ in miembros), g))
    problemas = []
    esperadas = redes_esperadas(prog)
    for masa, g in esperadas:
        if (masa, g) not in obtenidas and not (masa and any(m and g <= o for m, o in obtenidas)):
            problemas.append("red esperada no aparece: %s%s" % ("(masa) " if masa else "", " ".join("%s.%s" % x for x in sorted(g))))
    for masa, g in obtenidas:
        if (masa, g) not in esperadas and not masa:
            problemas.append("Multisim tiene una red no pedida: %s" % " ".join("%s.%s" % x for x in sorted(g)))
    faltan = [c.ref for c in prog.comps.values() if not _es_global(c) and c.p.get("grupo") != "Instruments"
              and c.ref not in (r.get("componentes") or [])]
    if faltan:
        problemas.append("Multisim no lista: %s" % ", ".join(faltan))
    for ref, c in prog.comps.items():
        if "valor" in c.valores and ref in (r.get("rlc") or {}):
            try:
                esperado = md.numero(c.valores["valor"])
            except ValueError:
                continue          # valor dado como parametro del circuito
            leido = r["rlc"][ref]
            if abs(leido - esperado) > 1e-9 * max(1.0, abs(esperado)) and abs(leido - esperado) / abs(esperado) > 1e-6:
                problemas.append("%s vale %g en Multisim, se pidio %g" % (ref, leido, esperado))
    return not problemas, problemas, r


# ---------------------------------------------------------------- pruebas de comportamiento

def _nodo(prog, mapa, ref, linea):
    """Nodo SPICE de una red (por nombre) o de un pin REF.PIN; '0' para masa."""
    if ref.upper() in MASAS:
        return "0"
    if "." in ref:
        r_, p_ = ref.split(".", 1)
        if r_ not in prog.comps:
            raise ErrorUhin(linea, "el test usa %s, que no esta declarado" % r_)
        p_ = prog.comps[r_].pin(p_, linea)
        for r in prog.redes:
            if (r_, p_) in r.pines:
                return "0" if r.nombre.upper() in MASAS else mapa.get(r.nombre)
        raise ErrorUhin(linea, "%s no esta en ninguna red" % ref)
    if ref not in mapa:
        raise ErrorUhin(linea, "el test usa la red '%s', que no existe (redes: %s)" % (ref, ", ".join(sorted(mapa))))
    return mapa[ref]


def _juzgar(d, medido):
    if medido is None:
        return False, "sin medida"
    lim = abs(d["valor"]) * d["tol"] if d["relativa"] else d["tol"]
    dif = medido - d["valor"]
    if d["tipo"] == "fase":
        dif = (dif + 180.0) % 360.0 - 180.0      # 180 y -180 grados son el mismo angulo
    ok = abs(dif) <= lim + 1e-15
    return ok, None


def _fmt(v, tipo):
    if v is None:
        return "--"
    if tipo == "ganancia":
        return "%.2f dB" % v
    if tipo == "fase":
        return "%.1f grados" % v
    if tipo == "thd":
        return "%.2f %%" % v
    if tipo == "q":
        return "Q = %.4g" % v
    if tipo == "polo":
        tipo = "f0"
    u = "Hz" if tipo == "f0" else "V"
    for f, pre in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u")):
        if abs(v) >= f or f == 1e-6:
            return ("%.7g %s%s" if tipo == "f0" else "%.4g %s%s") % (v / f, pre, u)
    return "%g %s" % (v, u)


def _arreglar_interactivos(prog, net):
    """Potenciometros y capacitores variables son interactivos: Multisim fija su valor
    mientras simula en la interfaz (R1 = setting% * R entre los pines 1-2 y R2 el resto;
    C = setting% * C) y en el netlist quedan valores de relleno (1 mohm, 50 pF). Para
    simular por codigo se reescriben con el valor y la posicion del programa."""
    import re as _re
    for ref, c in prog.comps.items():
        if c.tipo not in INTERACTIVOS:
            continue
        total = md.numero(md.sin_unidad(str(c.valores.get("valor", md.valor_parametro_actual(c.p, "valor") or "10k"))))
        pos = (50.0 if c.pos is None else c.pos) / 100.0
        if c.tipo == "pot":
            def cambio(m, total=total, pos=pos):
                cuerpo = _re.sub(r"(?m)^(R1\s+1\s+2\s+)\S+", lambda x: x.group(1) + "%g" % max(1e-3, total * pos), m.group(2))
                cuerpo = _re.sub(r"(?m)^(R2\s+2\s+3\s+)\S+", lambda x: x.group(1) + "%g" % max(1e-3, total * (1 - pos)), cuerpo)
                return m.group(1) + cuerpo
            net = _re.sub(r"(?is)(\.subckt\s+Potentiometer%s\s+1\s+2\s+3\s*\n)(.*?)(?=\.ends)" % _re.escape(ref), cambio, net)
        else:
            def cambio(m, total=total, pos=pos):
                return m.group(1) + _re.sub(r"(?m)^(C1\s+1\s+2\s+)\S+", lambda x: x.group(1) + "%g" % max(1e-15, total * pos), m.group(2))
            net = _re.sub(r"(?is)(\.subckt\s+VariableCapacitor%s\s+1\s+2\s*\n)(.*?)(?=\.ends)" % _re.escape(ref), cambio, net)
    return net


def nombres_redes(prog):
    """{(refdes en el .ms14, pin): nombre de red UHIN} para que el netlist propio use esos nombres."""
    out = {}
    for r in prog.redes:
        for ref, pin in r.pines:
            c = prog.comps[ref]
            if c.tipo == "gnd" or c.tipo in GLOBALES:
                continue
            out[(ref, pin)] = r.nombre
    return out


def conexiones(prog):
    """{(refdes, pin): nodo} desde las redes del programa (masa '0', alimentaciones por su nombre)."""
    out = {}
    for r in prog.redes:
        comps = [prog.comps[ref] for ref, _ in r.pines]
        if r.nombre.upper() in MASAS or any(c.tipo == "gnd" for c in comps):
            nodo = "0"
        else:
            g = [c for c in comps if c.tipo in GLOBALES]
            nodo = (g[0].global_ or g[0].tipo.upper()) if g else r.nombre
        for ref, pin in r.pines:
            c = prog.comps[ref]
            if c.tipo == "gnd" or c.tipo in GLOBALES:
                continue
            out[(ref, pin)] = nodo
    return out


def netlist_directo(prog, ruta=None):
    """Netlist SPICE del programa sin trazar cables (para evaluar variantes rapido) -> netlista.Netlista."""
    import tempfile
    import netlista
    ruta = ruta or os.path.join(tempfile.mkdtemp(prefix="uhin_nl_"), "circuito.ms14")
    for r in prog.redes:
        r.cables, r.uniones = [], []
    emitir(prog, ruta, nodos=False)
    return netlista.netlista(ruta, conexiones=conexiones(prog))


def _conmutar(net, refs):
    """Netlist con los interruptores animados de `refs` en su otra posicion (V2 del subcircuito = 2)."""
    for ref in refs:
        net = re.sub(r"(?is)(\.subckt\s+Switch%s\b.*?^\s*V2\s+5\s+0\s+DC\s+)\S+" % re.escape(ref),
                     lambda m: m.group(1) + "2", net, flags=re.M | re.S | re.I)
    return net


class _MotorMultisim(object):
    """Los analisis por la API de Multisim (simular.py)."""
    nombre = "Multisim"

    def __init__(self, prog, ruta, con=()):
        import simular
        self.simular = simular
        net, reporte = simular.netlist(ruta)
        self.net = _conmutar(_arreglar_interactivos(prog, net), con)
        self.mapa = simular.nodos_de_uhin(prog, reporte)

    def op(self, nodos):
        return {k.lower(): x for k, x in (self.simular.op(self.net, nodos) if nodos else {}).items()}

    def tran(self, tstop, paso, nodos, emp, desde=0.0):
        return {k.lower(): x for k, x in self.simular.tran(self.net, tstop, paso, nodos, emp, desde=desde).items()}

    def ac(self, f, nodos):
        datos = {k.lower(): x for k, x in self.simular.correr(self.net, "ac lin 1 %g %g" % (f, f), nodos).items()}
        return {k: complex(*v[0]) for k, v in datos.items() if k.startswith("v(")}


class _MotorPropio(object):
    """Los mismos analisis con el simulador propio (netlista.py + motor.py), sin Multisim."""
    nombre = "motor propio"

    def __init__(self, prog, ruta, con=()):
        import motor
        import netlista
        self.motor = motor
        self.nl = netlista.netlista(ruta, nombres_redes(prog), estados={r: True for r in con})
        self.net = self.nl.texto
        self.mapa = {}
        for r in prog.redes:
            for ref, pin in r.pines:
                if (ref, pin) in self.nl.nodos:
                    self.mapa[r.nombre] = self.nl.nodos[(ref, pin)]
                    break
        self._op = None

    def op(self, nodos):
        if self._op is None:
            self._op = self.motor.op(self.net)
        return {"v(%s)" % n.lower(): float(self._op.v(n)[0]) for n in nodos}

    def tran(self, tstop, paso, nodos, emp, desde=0.0):
        import simular
        net = simular._empujon(self.net, emp)[0] if emp else self.net
        r = self.motor.tran(net, tstop, paso, empezar=desde)
        out = {"time": r.eje}
        for n in nodos:
            out["v(%s)" % n.lower()] = r.v(n)
        return out

    def ac(self, f, nodos):
        r = self.motor.ac(self.net, f, f, escala="lin")
        return {"v(%s)" % n.lower(): complex(r.v(n)[0]) for n in nodos}


def probar(prog, ruta, motor="multisim"):
    """Simula el .ms14 y evalua cada `test` -> [(test, ok, medido, nota)].

    motor: "multisim" (por la API) o "propio" (netlista.py + motor.py). Los test
    con 'con S1' se simulan aparte, con ese interruptor en su otra posicion."""
    grupos = {}
    for d in prog.tests:
        grupos.setdefault(tuple(sorted(d.get("con", []))), []).append(d)
    out = []
    for con, tests in grupos.items():
        for ref in con:
            if ref not in prog.comps:
                out += [(d, False, None, "'con %s': no hay un componente %s" % (ref, ref)) for d in tests]
                break
        else:
            out += _probar_grupo(prog, ruta, motor, tests, con)
    out.sort(key=lambda x: x[0]["linea"])
    return out


def _probar_grupo(prog, ruta, motor, tests, con):
    """Simula el .ms14 y evalua cada `test` -> [(test, ok, medido, nota)].

    motor: "multisim" (por la API) o "propio" (netlista.py + motor.py)."""
    import math
    import simular
    out = []
    if not tests:
        return out
    try:
        m_ = _MotorPropio(prog, ruta, con) if motor == "propio" else _MotorMultisim(prog, ruta, con)
        mapa = m_.mapa
    except Exception as e:
        quien = "el motor propio" if motor == "propio" else "Multisim"
        return [(d, False, None, "%s no simulo: %s" % (quien, e)) for d in tests]
    pend = []
    for d in tests:
        try:
            partes = d["objetivo"].split("/")
            d["_nodos"] = [_nodo(prog, mapa, x, d["linea"]) for x in partes]
            if any(n is None for n in d["_nodos"]):
                raise ErrorUhin(d["linea"], "no encontre el nodo de %s en el netlist" % d["objetivo"])
            pend.append(d)
        except ErrorUhin as e:
            out.append((d, False, None, str(e)))
    # punto de operacion: una corrida para todos
    ops = [d for d in pend if d["tipo"] == "op"]
    if ops:
        nodos = sorted({n for d in ops for n in d["_nodos"] if n != "0"})
        try:
            v = m_.op(nodos)
            for d in ops:
                n = d["_nodos"][0]
                m = 0.0 if n == "0" else v.get("v(%s)" % n.lower())   # SPICE pasa los nombres a minusculas
                ok, nota = _juzgar(d, m)
                out.append((d, ok, m, nota))
        except Exception as e:
            out += [(d, False, None, "op: %s" % e) for d in ops]
    # transitorios: una corrida por configuracion
    grupos = {}
    for d in pend:
        if d["tipo"] in ("f0", "vpp", "vmax", "vmin", "media", "thd"):
            grupos.setdefault((d["tran"], d["paso"], d["empujon"]), []).append(d)
    for (tstop, paso, emp), ds in grupos.items():
        nodos = sorted({n for d in ds for n in d["_nodos"] if n != "0"})
        paso = paso or tstop / 50000.0
        # se guarda desde el primer 'desde' del grupo (en una simulacion larga no se guarda el arranque)
        desde_g = 0.999 * min((d["desde"] or 0.7 * tstop) for d in ds)
        try:
            datos = m_.tran(tstop, paso, nodos, emp, desde_g)
            for d in ds:
                n = d["_nodos"][0]
                a = simular.analizar(datos["time"], datos["v(%s)" % n.lower()], d["desde"] or 0.7 * tstop)
                thd = a.get("thd")
                m = {"f0": a.get("f0"), "vpp": a["vpp"], "vmax": a["vmax"], "vmin": a["vmin"], "media": a["media"],
                     "thd": None if thd is None else 100.0 * thd}[d["tipo"]]
                ok, nota = _juzgar(d, m)
                if d["tipo"] in ("f0", "thd") and not a.get("oscila"):
                    nota = "no oscila (prueba 'empujon C...' o un 'tran' mas largo)"
                out.append((d, ok, m, nota))
        except Exception as e:
            out += [(d, False, None, "tran: %s" % e) for d in ds]
    # ganancias AC: una corrida por frecuencia
    porf = {}
    for d in pend:
        if d["tipo"] in ("ganancia", "fase"):
            porf.setdefault(d["f"], []).append(d)
    for f, ds in porf.items():
        nodos = sorted({n for d in ds for n in d["_nodos"] if n != "0"})
        try:
            datos = m_.ac(f, nodos)
            for d in ds:
                a, b = d["_nodos"]
                za = datos["v(%s)" % a.lower()] if a != "0" else 0j
                zb = datos["v(%s)" % b.lower()] if b != "0" else 0j
                if d["tipo"] == "ganancia":
                    m = 20 * math.log10(abs(za) / abs(zb)) if abs(za) > 0 and abs(zb) > 0 else None
                else:
                    m = math.degrees(math.atan2((za / zb).imag, (za / zb).real)) if abs(zb) > 0 else None
                ok, nota = _juzgar(d, m)
                out.append((d, ok, m, nota))
        except Exception as e:
            out += [(d, False, None, "ac: %s" % e) for d in ds]
    # polos (motor propio siempre: Multisim no da los polos): frecuencia y Q del par dominante
    pol = [d for d in pend if d["tipo"] in ("polo", "q")]
    if pol:
        try:
            import ecuacion
            net = m_.net if motor == "propio" else _MotorPropio(prog, ruta, con).net
            for d in pol:
                par = _par_dominante(ecuacion, net, d, prog)
                if par is None:
                    out.append((d, False, None, "no hay polos" if d["tipo"] == "polo" else "no hay un par de polos complejos (Q no se define)"))
                    continue
                f0, q, sigma = par
                m = f0 if d["tipo"] == "polo" else q
                ok, nota = _juzgar(d, m)
                if sigma > 0:
                    nota = "el par crece (sigma = %+.4g 1/s): el circuito oscila" % sigma
                out.append((d, ok, m, nota))
        except Exception as e:
            out += [(d, False, None, "polos: %s" % e) for d in pol]
    out.sort(key=lambda x: x[0]["linea"])
    return out


def _par_dominante(ecuacion, net, d, prog):
    """(f0, Q, sigma) del par complejo menos amortiguado: de H(SAL/ENT) si el objetivo tiene '/',
    si no, de todos los modos del circuito (lo que sirve para un oscilador)."""
    import math
    import motor
    if "/" in d["objetivo"]:
        a, b = d["objetivo"].split("/")
        t = ecuacion.transferencia(net, a, None if b.upper() in MASAS else b)
        polos = list(t.polos)
    else:
        sim, x, G, C = motor.linealizar(net)
        N = sim.N
        polos = ecuacion.sin_fugas(ecuacion.polos_de(G[:N, :N], C[:N, :N]))
    comp = [p for p in polos if p.imag > 0]
    if not comp:
        # sin par complejo: el polo real dominante (el mas cercano al eje; Q no se define)
        reales = [p for p in polos if abs(p) > 1e-9]
        if not reales or d["tipo"] == "q":
            return None
        p = max(reales, key=lambda z: z.real)
        return abs(p) / (2 * math.pi), None, p.real
    p = max(comp, key=lambda z: z.real / abs(z))
    if d["tipo"] == "polo" and d.get("valor"):
        # varios osciladores en un circuito (p. ej. dos compuertas de un CD4069UB): el par mas cercano a la
        # frecuencia que se espera, entre los que crecen o casi (un cristal crece con sigma de miles)
        cerca = [z for z in comp if abs(z.imag / (2 * math.pi) - d["valor"]) <= 0.2 * abs(d["valor"])]
        if cerca:
            p = max(cerca, key=lambda z: z.real / abs(z))
    w0 = abs(p)
    zeta = -p.real / w0
    q = 1 / (2 * zeta) if zeta else float("inf")
    # la frecuencia de un par que crece (oscilador) es su parte imaginaria; la de un tanque, su f0 natural
    f = (p.imag if p.real > 0 else w0) / (2 * math.pi)
    return f, q, p.real


# ---------------------------------------------------------------- principal

def _avisar_colgantes(prog):
    """Aviso por cada pieza de dos o mas pines que tiene a lo sumo uno conectado: no hace nada."""
    conectados = {}
    for r in prog.redes:
        if len(r.pines) < 2:
            continue
        for ref, pin in r.pines:
            conectados.setdefault(ref, set()).add(pin)
    for ref, c in prog.comps.items():
        if c.tipo == "gnd" or c.tipo in GLOBALES or c.p.get("instrumento"):
            continue
        pines = [p["nombre"] for p in c.p["pines"]]
        n = len(conectados.get(ref, ()))
        if len(pines) >= 2 and n <= 1:
            sueltos = [p for p in pines if p not in conectados.get(ref, ())]
            prog.avisos.append("linea %d: %s queda colgando (%s sin conectar): no hace nada" % (
                c.linea, ref, ", ".join("pin " + p for p in sueltos)))


def compilar(fuente, salida=None, verificar_ms=False, imagen=None, texto_fuente=None, silencioso=False,
             probar_tests=None, motor=None):
    """Compila; con verificar_ms abre el resultado en Multisim y, si hay `test`, los simula.

    motor: "propio" o "multisim" para los `test` (por defecto, Multisim si se verifica en
    Multisim y el motor propio si no). probar_tests=True corre los test sin abrir Multisim."""
    if texto_fuente is None:
        with open(fuente, encoding="utf-8") as fh:
            texto_fuente = fh.read()
    prog = leer(texto_fuente)
    if not prog.comps:
        raise ErrorUhin(None, "el programa no declara componentes")
    _avisar_colgantes(prog)
    trazar(prog)
    av = revisar(prog)
    salida = salida or os.path.splitext(fuente)[0] + ".ms14"
    hoja, desplaz = emitir(prog, salida)
    informe = {
        "salida": salida, "hoja": hoja[0], "componentes": len([c for c in prog.comps.values()]),
        "redes": len(prog.redes), "cables": sum(len(r.cables) for r in prog.redes),
        "uniones": sum(len(r.uniones) for r in prog.redes),
        "solapes": len(av["solapes"]), "cruces": len(av["cruces"]), "atraviesa": len(av["atraviesa"]),
        "toques": len(av["toques"]), "uniones_malas": len(av["uniones"]), "sobre_rotulos": len(av["rotulos"]),
        "avisos": prog.avisos, "detalle": av, "desplazamiento": desplaz,
    }
    if verificar_ms:
        ok, problemas, r = verificar(prog, salida, imagen=imagen)
        informe["multisim_ok"] = ok
        informe["multisim_problemas"] = problemas
        informe["multisim_segundos"] = r.get("segundos")
    informe["tests"] = []
    if prog.tests and (probar_tests if probar_tests is not None else verificar_ms):
        informe["tests"] = [{"linea": d["linea"], "texto": d["texto"], "ok": ok,
                             "medido": _fmt(m, d["tipo"]), "valor": m, "nota": nota}
                            for d, ok, m, nota in probar(prog, salida, motor or ("multisim" if verificar_ms
                                                                                 else "propio"))]
        informe["motor_tests"] = motor or ("multisim" if verificar_ms else "propio")
    informe["tests_declarados"] = len(prog.tests)
    if not silencioso:
        imprimir(informe)
    return prog, informe


def imprimir(inf):
    print("OK %s  (hoja %s; %d componentes, %d redes, %d cables, %d uniones)" % (
        inf["salida"], inf["hoja"], inf["componentes"], inf["redes"], inf["cables"], inf["uniones"]))
    print("avisos %d, solapes %d, cruces %d, sobre cuerpos %d, toques %d, uniones malas %d, sobre rotulos %d" % (
        len(inf["avisos"]), inf["solapes"], inf["cruces"], inf["atraviesa"], inf["toques"], inf["uniones_malas"],
        inf.get("sobre_rotulos", 0)))
    for a in inf["avisos"]:
        print("  aviso:", a)
    det = inf["detalle"]
    for k in ("solapes", "cruces", "atraviesa", "toques", "uniones"):
        for x in det[k][:8]:
            print("  %s: %s" % (k, x))
    if "multisim_ok" in inf:
        if inf["multisim_ok"]:
            print("Multisim: netlist identico al pedido, valores correctos (%.1f s)" % (inf["multisim_segundos"] or 0))
        else:
            print("Multisim: DIFERENCIAS")
            for p in inf["multisim_problemas"]:
                print("  -", p)
    for t in inf.get("tests", []):
        print("test linea %d: %s  ->  %s  %s%s" % (t["linea"], t["texto"][5:], t["medido"],
                                                   "OK" if t["ok"] else "FALLA",
                                                   ("  (" + t["nota"] + ")") if t["nota"] else ""))
    if inf.get("tests_declarados") and not inf.get("tests"):
        print("%d test sin correr (--simular los corre con el motor propio; --verificar, en Multisim)" % inf["tests_declarados"])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(1)
    fuente = args[0]
    salida = args[1] if len(args) > 1 else None
    imagen = os.path.splitext(salida or fuente)[0] + ".png" if "--verificar" in sys.argv else None
    try:
        prog, inf = compilar(fuente, salida, verificar_ms="--verificar" in sys.argv, imagen=imagen,
                             probar_tests=True if "--simular" in sys.argv else None,
                             motor="propio" if "--simular" in sys.argv and "--verificar" not in sys.argv else None)
        if "--normalizar" in sys.argv:
            import multisim_com
            print("normalizado por Multisim:", multisim_com.normalizar(inf["salida"]))
    except ErrorUhin as e:
        print("ERROR", e)
        sys.exit(2)
