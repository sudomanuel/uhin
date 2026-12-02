# -*- coding: utf-8 -*-
"""
simplificar.py - Un circuito de UHIN mas simple que hace lo mismo.

    python simplificar.py circuito.uhin                    # los dos modos
    python simplificar.py circuito.uhin --menos            # solo menos componentes
    python simplificar.py circuito.uhin --facil            # solo menos dificultad
    ... [--tol-op 2%] [--tol-db 0.5] [--salida nuevo.uhin]

Dos modos:

- MENOS COMPONENTES: junta piezas en serie o en paralelo (R+R, L+L, C en paralelo...), quita
  las que no hacen nada (una pata suelta, las dos patas en la misma red) y prueba abrir o
  puentear cada pieza pasiva (una resistencia enorme en paralelo, un capacitor diminuto...).
- MENOS DIFICULTAD: valores comerciales (E12, si no E24), piezas faciles de conseguir en vez
  de las raras (transistores, operacionales, diodos de uso general) y menos valores distintos
  (dos resistencias de 4,7k y 5,6k pasan a ser iguales si el circuito lo admite).

Cada cambio se acepta solo si el circuito sigue haciendo lo mismo, medido con el motor propio
(sin Multisim) sobre una huella del comportamiento:

- el punto de operacion de cada red (dentro de --tol-op, 2 % o 20 mV);
- la respuesta H(jw) de cada par SALIDA/ENTRADA de los test (ganancia, fase, polo, q) en su
  banda de trabajo (dentro de --tol-db, 0,5 dB, y 5 grados);
- en un oscilador, el par de polos que arranca (frecuencia dentro de 0,5 %, y que siga creciendo).

Al final el circuito simplificado se compila de verdad (con sus cables) y se corren todos sus
`test`. Sale CIRCUITO_simple.uhin, con un comentario por cada cambio y su efecto.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import math
import os
import re
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import numpy as np  # noqa: E402

import motor  # noqa: E402
import uhin  # noqa: E402

PASIVOS = {"res": "R", "cap": "C", "cape": "C", "ind": "L"}
E12 = (1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2)
E24 = (1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2,
       6.8, 7.5, 8.2, 9.1)
# piezas faciles de conseguir, en orden de preferencia, por familia de reemplazo
COMUNES = {
    "npn": ("2N2222A", "2N3904", "2N2222"),
    "pnp": ("2N3906",),
    "opamp": ("741", "TL071ID", "UA741CD"),
    "diodo": ("1N4148", "1N914", "1N4001"),
    "jfet": ("2N3819", "J310"),
}
FAMILIA = {"2N2222A": "npn", "2N2222": "npn", "2N3904": "npn", "BF517": "npn", "MRF927T1": "npn",
           "2N3906": "pnp", "741": "opamp", "UA741CD": "opamp", "TL071ID": "opamp", "LF356BN": "opamp",
           "1N4148": "diodo", "1N914": "diodo", "1N4001": "diodo", "diodo": "diodo",
           "J310": "jfet", "2N3819": "jfet"}


def _si(v, u=""):
    import analisis
    return analisis._si(v, u)


def _num(tok):
    return uhin.md.numero(uhin.md.sin_unidad(tok.replace(",", ".")))


def _fmt_valor(v):
    import analisis
    return analisis.spice(v).replace("meg", "M")      # en UHIN 'M' es mega (como en la notacion habitual)


def comercial(v, serie=E12):
    """El valor de la serie mas cercano (en escala logaritmica)."""
    if v <= 0:
        return v
    d = 10 ** math.floor(math.log10(v))
    cands = [m * d * k for m in serie for k in (0.1, 1, 10)]
    return min(cands, key=lambda c: abs(math.log(c / v)))


# ---------------------------------------------------------------- el texto del programa, editable

class Fuente(object):
    """Lineas de un programa UHIN con operaciones de edicion que conservan comentarios y posiciones."""

    def __init__(self, texto):
        self.lineas = texto.replace("\r\n", "\n").split("\n")
        # redes que desaparecieron y adonde fueron: {red: otra red, "0" (masa) o None (nodo interno
        # de dos piezas juntadas en serie, que puede desaparecer)}
        self.alias = {}

    def copia(self):
        f = Fuente("")
        f.lineas = list(self.lineas)
        f.alias = dict(self.alias)
        return f

    def texto(self):
        return "\n".join(l for l in self.lineas if l is not None)

    @staticmethod
    def _partes(l):
        k = l.find("#")
        return (l, "") if k < 0 else (l[:k], l[k:])

    def comps(self):
        out = {}
        for i, l in enumerate(self.lineas):
            if l is None:
                continue
            cod, _ = self._partes(l)
            t = cod.split()
            if len(t) >= 2 and t[0].lower() not in ("red", "masa", "cable", "test", "sim", "titulo", "hoja",
                                                    "sin_centrar"):
                out[t[0]] = (i, t)
        return out

    def redes(self):
        """[(i, nombre, [pines], extras)] de las lineas 'red'."""
        out = []
        for i, l in enumerate(self.lineas):
            if l is None:
                continue
            cod, _ = self._partes(l)
            m = re.match(r"^\s*red\s+([^:\s]+)\s*:\s*(.*)$", cod, re.I)
            if m:
                pines, extras = [], []
                toks = m.group(2).split()
                k = 0
                while k < len(toks):
                    if toks[k].lower() == "por" and k + 1 < len(toks):
                        extras += toks[k:k + 2]
                        k += 2
                    elif toks[k].lower() == "orden":
                        extras.append(toks[k])
                        k += 1
                    else:
                        pines.append(toks[k])
                        k += 1
                out.append((i, m.group(1), pines, extras))
        return out

    def masas(self):
        out = []
        for i, l in enumerate(self.lineas):
            if l is None:
                continue
            cod, _ = self._partes(l)
            t = cod.split()
            if t and t[0].lower() == "masa":
                out.append((i, t[1:]))
        return out

    def referencias(self, ref):
        """Lineas test/sim/cable que citan al componente (impiden quitarlo)."""
        out = []
        for i, l in enumerate(self.lineas):
            if l is None:
                continue
            cod, _ = self._partes(l)
            t = cod.split()
            if t and t[0].lower() in ("test", "sim", "cable") and re.search(r"(?<![\w.])%s(\.|\b)" % re.escape(ref), cod):
                out.append(i)
        return out

    def nombres_usados(self):
        """Redes citadas por test y sim (no se renombran)."""
        out = set()
        for l in self.lineas:
            if l is None:
                continue
            cod, _ = self._partes(l)
            t = cod.split()
            if t and t[0].lower() in ("test", "sim") and len(t) > 2:
                for x in t[2].split("/"):
                    out.add(x)
        return out

    def red_de(self, pin):
        """Nombre de la red de 'REF.PIN' ('0' si va a masa), o None."""
        for i, pines in self.masas():
            if pin in pines:
                return "0"
        for i, nombre, pines, extras in self.redes():
            if pin in pines:
                return "0" if nombre.upper() in uhin.MASAS else nombre
        return None

    def pines_de(self, red):
        if red == "0":
            out = []
            for i, pines in self.masas():
                out += pines
            for i, nombre, pines, extras in self.redes():
                if nombre.upper() in uhin.MASAS:
                    out += pines
            return out
        for i, nombre, pines, extras in self.redes():
            if nombre == red:
                return list(pines)
        return []

    def _poner_red(self, i, nombre, pines, extras):
        _, com = self._partes(self.lineas[i])
        if len(pines) < 2:
            self.lineas[i] = None
            return
        self.lineas[i] = ("red %s: %s%s" % (nombre, " ".join(pines), (" " + " ".join(extras)) if extras else "")
                          + ("  " + com if com else ""))

    def _sacar_pines(self, ref):
        for i, nombre, pines, extras in self.redes():
            nuevos = [p for p in pines if p.split(".")[0] != ref]
            if nuevos != pines:
                self._poner_red(i, nombre, nuevos, extras)
        for i, pines in self.masas():
            nuevos = [p for p in pines if p.split(".")[0] != ref]
            if nuevos != pines:
                _, com = self._partes(self.lineas[i])
                self.lineas[i] = ("masa " + " ".join(nuevos) + ("  " + com if com else "")) if nuevos else None

    def quitar(self, ref):
        """Abre el componente: lo borra y saca sus pines de las redes."""
        cs = self.comps()
        if ref not in cs:
            return False
        self.lineas[cs[ref][0]] = None
        self._sacar_pines(ref)
        return True

    def puentear(self, ref, pines_comp):
        """Reemplaza un componente de dos pines por un cable: une sus dos redes."""
        a, b = ["%s.%s" % (ref, p) for p in pines_comp]
        ra, rb = self.red_de(a), self.red_de(b)
        if ra is None or rb is None:
            return False
        # los pines de las dos redes se leen antes de quitar la pieza (una red de dos pines desaparece)
        antes = {r: [p for p in self.pines_de(r) if p.split(".")[0] != ref] for r in (ra, rb)}
        linea_de = {nombre: i for i, nombre, pines, extras in self.redes()}
        self.quitar(ref)
        if ra == rb:
            return True
        if "0" in (ra, rb):
            otra = rb if ra == "0" else ra
            pines_otra = antes[otra]
            self.alias[otra] = "0"
            for i, nombre, pines, extras in self.redes():
                if nombre == otra:
                    self.lineas[i] = None
            ms = self.masas()
            if ms:
                i, pines = ms[0]
                _, com = self._partes(self.lineas[i])
                self.lineas[i] = "masa " + " ".join(pines + pines_otra) + ("  " + com if com else "")
            else:
                self.lineas.append("masa " + " ".join(pines_otra))
            return True
        usados = self.nombres_usados()
        queda, sale = (rb, ra) if (ra not in usados and rb in usados) else (ra, rb)
        if sale in usados:
            return False                   # las dos redes las citan test: no se pueden unir sin cambiar los test
        pines_sale = antes[sale]
        self.alias[sale] = queda
        lugar = None
        for i, nombre, pines, extras in self.redes():
            if nombre == sale:
                self.lineas[i] = None
                lugar = i
        hecho = False
        for i, nombre, pines, extras in self.redes():
            if nombre == queda:
                self._poner_red(i, nombre, pines + [p for p in pines_sale if p not in pines], extras)
                hecho = True
        if not hecho:                       # la red que queda tenia solo la pieza y otro pin: se rehace
            juntos = antes[queda] + [p for p in pines_sale if p not in antes[queda]]
            if len(juntos) >= 2:
                nueva = "red %s: %s" % (queda, " ".join(juntos))
                lugar = linea_de.get(queda, lugar)
                if lugar is not None:
                    self.lineas[lugar] = nueva      # en el lugar donde estaba la red
                else:
                    self.lineas.append(nueva)
        return True

    def valor(self, ref):
        cs = self.comps()
        if ref not in cs:
            return None
        t = cs[ref][1]
        if len(t) > 2 and t[2].lower() != "en":
            try:
                return _num(t[2])
            except ValueError:
                return None
        return None

    def poner_token(self, ref, k, nuevo, nota=None):
        """Cambia el token k de la linea del componente (1 = tipo, 2 = valor) y anota el cambio."""
        i, t = self.comps()[ref]
        cod, com = self._partes(self.lineas[i])
        partes = re.split(r"(\s+)", cod)
        idx = [j for j, x in enumerate(partes) if x and not x.isspace()]
        partes[idx[k]] = nuevo
        cod2 = "".join(partes).rstrip()
        if nota:
            com = (com.rstrip() + "; " + nota) if com else "# " + nota
        self.lineas[i] = cod2 + ("  " + com if com else "")

    def conectados(self):
        """{ref: pines conectados a una red de 2 o mas pines (o a masa)}."""
        cuenta = {}
        for i, pines in self.masas():
            for p in pines:
                cuenta[p.split(".")[0]] = cuenta.get(p.split(".")[0], 0) + 1
        for i, nombre, pines, extras in self.redes():
            if len(pines) >= 2 or nombre.upper() in uhin.MASAS:
                for p in pines:
                    cuenta[p.split(".")[0]] = cuenta.get(p.split(".")[0], 0) + 1
        return cuenta

    def tipo(self, ref):
        cs = self.comps()
        return cs[ref][1][1] if ref in cs else None


# ---------------------------------------------------------------- huella del comportamiento

class Huella(object):
    def __init__(self):
        self.op = {}
        self.h = {}
        self.osc = None
        self.componentes = 0


def _pares_y_bandas(prog):
    pares = {}
    for d in prog.tests:
        if d["tipo"] in ("ganancia", "fase", "polo", "q") and "/" in d["objetivo"]:
            pares.setdefault(tuple(d["objetivo"].split("/")), []).append(d.get("f"))
    out = {}
    sims = [s for s in prog.sims if s["tipo"] == "ac"]
    for par, fs in pares.items():
        fs = [f for f in fs if f]
        if sims:
            lo, hi = sims[0]["f0"], sims[0]["f1"]
        elif fs:
            lo, hi = min(fs) / 10.0, max(fs) * 10.0
        else:
            lo, hi = 100.0, 1e6
        out[par] = np.logspace(math.log10(lo), math.log10(hi), 41)
    if not out:
        # sin test de frecuencia: la respuesta de cada red a la fuente AC en una banda ancha (mas estricto)
        fuentes = [c for c in prog.comps.values() if c.tipo in ("vac", "vacp")]
        if fuentes:
            ent = next((r.nombre for r in prog.redes if (fuentes[0].ref, "1") in r.pines), None)
            lo, hi = (sims[0]["f0"], sims[0]["f1"]) if sims else (10.0, 10e6)
            for r in prog.redes:
                comps = [prog.comps[x] for x, _ in r.pines]
                if r.nombre == ent or r.nombre.upper() in uhin.MASAS or any(
                        c.tipo in ("gnd",) + uhin.GLOBALES for c in comps):
                    continue
                if ent:
                    out[(r.nombre, ent)] = np.logspace(math.log10(lo), math.log10(hi), 41)
    return out


def huella(texto, pares=None, con_osc=False):
    """Mide lo que hace el circuito (sin trazar cables) -> Huella."""
    import ecuacion
    prog = uhin.leer(texto)
    nl = uhin.netlist_directo(prog)
    sim = motor.preparar(nl.texto)
    x = motor.punto_operacion(sim)
    hu = Huella()
    hu.componentes = len([c for c in prog.comps.values() if c.tipo != "gnd"])
    for r in prog.redes:
        n = sim.nodo(r.nombre, crear=False)
        if n is not None and n >= 0:
            hu.op[r.nombre] = float(x[n])
    pares = pares if pares is not None else _pares_y_bandas(prog)
    if pares or con_osc:
        sim_, x_, G, C = motor.linealizar(sim, x)
        N = sim.N
        G, C = G[:N, :N], C[:N, :N]
        u = np.zeros(N + 1, dtype=complex)
        for d in sim.fuentes:
            d.ac(u)
        b = u[:N]
        for (sal, ent), fs in pares.items():
            io = sim.nodo(sal, crear=False)
            ii = sim.nodo(ent, crear=False) if ent.upper() not in uhin.MASAS else None
            if io is None:
                continue
            hs = []
            for f in fs:
                X = np.linalg.solve(G + 2j * math.pi * f * C, b)
                hs.append(X[io] / X[ii] if ii is not None and abs(X[ii]) > 0 else X[io])
            hu.h[(sal, ent)] = (fs, np.array(hs))
        if con_osc:
            comp = [p for p in ecuacion.polos_de(G, C) if p.imag > 0]
            if comp:
                p = max(comp, key=lambda z: z.real / abs(z))
                hu.osc = (p.imag / (2 * math.pi), p.real)
    return hu


def comparar(ref, nueva, tol_op=0.02, tol_op_abs=0.02, tol_db=0.5, tol_fase=5.0, tol_osc=0.005, alias=None):
    """(ok, texto del peor desvio) entre dos huellas.

    Una red del original que ya no esta solo se acepta si se unio a otra (puentear: su tension tiene
    que seguir igual en la red que la recibe) o si era el nodo interno de dos piezas en serie."""
    alias = alias or {}
    peor = []
    nueva_op = dict(nueva.op)
    for red, destino in alias.items():
        if red not in nueva_op and destino is not None:
            nueva_op[red] = 0.0 if destino == "0" else nueva.op.get(destino)
    for red, v in ref.op.items():
        if red not in nueva_op:
            if red in alias and alias[red] is None:
                continue
            return False, "la red %s desaparece (lo que estaba conectado ahi queda suelto)" % red
        if nueva_op[red] is None:
            return False, "la red %s se une a una red que ya no existe" % red
        d = abs(nueva_op[red] - v)
        lim = max(tol_op * abs(v), tol_op_abs)
        if d > lim:
            return False, "V(%s) cambia %s (de %s a %s)" % (red, _si(d, "V"), _si(v, "V"), _si(nueva_op[red], "V"))
        peor.append((d / lim, "V(%s) %+.3g V" % (red, nueva_op[red] - v)))
    for par, (fs, h) in ref.h.items():
        if par not in nueva.h:
            return False, "ya no se puede medir %s/%s" % par
        h2 = nueva.h[par][1]
        mag = np.abs(h)
        util = mag > mag.max() * 10 ** (-40 / 20.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            ddb = np.abs(20 * np.log10(np.abs(h2[util]) / mag[util]))
            dfa = np.abs((np.degrees(np.angle(h2[util] / h[util])) + 180) % 360 - 180)
        if not np.all(np.isfinite(ddb)) or ddb.max() > tol_db or dfa.max() > tol_fase:
            k = int(np.nanargmax(ddb)) if np.any(np.isfinite(ddb)) else 0
            return False, "%s/%s cambia %.2f dB / %.1f grados" % (par[0], par[1], float(np.nanmax(ddb)),
                                                                   float(np.nanmax(dfa)))
        peor.append((ddb.max() / tol_db, "%s/%s %.2f dB" % (par[0], par[1], ddb.max())))
    if ref.osc is not None:
        if nueva.osc is None or (ref.osc[1] > 0) != (nueva.osc[1] > 0):
            return False, "el oscilador deja de arrancar"
        d = abs(nueva.osc[0] / ref.osc[0] - 1)
        if d > tol_osc:
            return False, "la frecuencia de arranque cambia %.3f %%" % (100 * d)
        peor.append((d / tol_osc, "f de arranque %+.3f %%" % (100 * (nueva.osc[0] / ref.osc[0] - 1))))
    peor.sort(reverse=True)
    return True, peor[0][1] if peor else "igual"


# ---------------------------------------------------------------- candidatos

def _pines_comp(prog, ref):
    c = prog.comps[ref]
    return [p["nombre"] for p in c.p["pines"]]


def candidatos_menos(fuente):
    """[(descripcion, Fuente nueva, exacto)] que quitan al menos un componente."""
    out = []
    prog = uhin.leer(fuente.texto())
    usados_test = set()
    for l in fuente.lineas:
        if l and re.match(r"^\s*(test|sim|cable)\b", l):
            usados_test.add(l)
    pasivos = {r: c for r, c in prog.comps.items() if c.tipo in PASIVOS}
    redes_de = {}
    for ref, c in pasivos.items():
        pins = _pines_comp(prog, ref)
        redes_de[ref] = [fuente.red_de("%s.%s" % (ref, p)) for p in pins]
    # 1) sin efecto: pata suelta o las dos patas en la misma red
    for ref, rr in redes_de.items():
        if fuente.referencias(ref):
            continue
        sueltas = [r for r in rr if r is None or (r != "0" and len(fuente.pines_de(r)) < 2)]
        if sueltas or (rr[0] is not None and rr[0] == rr[1]):
            f = fuente.copia()
            if f.quitar(ref):
                out.append(("quitar %s (no conduce: %s)" % (ref, "pata suelta" if sueltas else "sus dos patas en la misma red"),
                            f, True))
    # 1b) cualquier otra pieza que ya este colgando (a lo sumo un pin conectado): no conduce nada
    con = fuente.conectados()
    for ref, c in sorted(prog.comps.items()):
        if ref in pasivos or c.tipo == "gnd" or c.tipo in uhin.GLOBALES or c.p.get("instrumento"):
            continue
        if len(c.p["pines"]) >= 2 and con.get(ref, 0) <= 1 and not fuente.referencias(ref):
            f = fuente.copia()
            if f.quitar(ref):
                out.append(("quitar %s (colgando: %d pin conectado)" % (ref, con.get(ref, 0)), f, True))
    # 2) serie y paralelo de la misma clase
    lista = sorted(pasivos)
    for i, a in enumerate(lista):
        for b in lista[i + 1:]:
            ka, kb = PASIVOS[pasivos[a].tipo], PASIVOS[pasivos[b].tipo]
            if ka != kb or fuente.referencias(b):
                continue
            ra, rb = redes_de[a], redes_de[b]
            if None in ra or None in rb:
                continue
            va, vb = fuente.valor(a), fuente.valor(b)
            if not va or not vb:
                continue
            if set(ra) == set(rb) and ra[0] != ra[1]:
                v = {"R": va * vb / (va + vb), "L": va * vb / (va + vb), "C": va + vb}[ka]
                f = fuente.copia()
                f.quitar(b)
                f.poner_token(a, 2, _fmt_valor(v), "era %s en paralelo con %s" % (a, b))
                out.append(("%s || %s -> %s = %s" % (a, b, a, _fmt_valor(v)), f, True))
                continue
            comun = set(ra) & set(rb)
            if len(comun) == 1:
                n = comun.pop()
                if n == "0" or len(fuente.pines_de(n)) != 2 or n in fuente.nombres_usados():
                    continue
                v = {"R": va + vb, "L": va + vb, "C": va * vb / (va + vb)}[ka]
                pa = _pines_comp(prog, a)[ra.index(n)]
                pb_otro = _pines_comp(prog, b)[1 - rb.index(n)]
                f = fuente.copia()
                red_b = rb[1 - rb.index(n)]
                # a pasa a ocupar el lugar de b en su otra red
                for k, nombre, pines, extras in f.redes():
                    if nombre == n:
                        f.lineas[k] = None
                f.quitar(b)
                if red_b == "0":
                    ms = f.masas()
                    if ms:
                        k, pines = ms[0]
                        f.lineas[k] = "masa " + " ".join(pines + ["%s.%s" % (a, pa)])
                    else:
                        f.lineas.append("masa %s.%s" % (a, pa))
                else:
                    for k, nombre, pines, extras in f.redes():
                        if nombre == red_b:
                            f._poner_red(k, nombre, pines + ["%s.%s" % (a, pa)], extras)
                f.poner_token(a, 2, _fmt_valor(v), "era %s en serie con %s" % (a, b))
                f.alias[n] = None
                out.append(("%s + %s en serie -> %s = %s" % (a, b, a, _fmt_valor(v)), f, True))
    # 3) abrir o puentear cada pasivo (aproximado: lo decide la huella)
    for ref, c in sorted(pasivos.items()):
        if fuente.referencias(ref):
            continue
        f = fuente.copia()
        if f.quitar(ref):
            out.append(("abrir %s (%s %s)" % (ref, c.tipo, _fmt_valor(fuente.valor(ref) or 0)), f, False))
        f = fuente.copia()
        if f.puentear(ref, _pines_comp(prog, ref)):
            out.append(("puentear %s (%s %s)" % (ref, c.tipo, _fmt_valor(fuente.valor(ref) or 0)), f, False))
    return out


def candidatos_facil(fuente, plantillas):
    """[(descripcion, Fuente nueva)] que dejan el circuito mas facil de armar."""
    out = []
    prog = uhin.leer(fuente.texto())
    # 1) valores comerciales
    for ref, c in sorted(prog.comps.items()):
        if c.tipo not in PASIVOS:
            continue
        v = fuente.valor(ref)
        if not v:
            continue
        # primero E12; si el circuito no lo admite (el candidato se rechaza), el E24 mas cercano
        for serie, nombre in ((E12, "E12"), (E24, "E24")):
            n = comercial(v, serie)
            if abs(n / v - 1) < 1e-3:
                break                     # ya es comercial en esta serie
            f = fuente.copia()
            f.poner_token(ref, 2, _fmt_valor(n), "antes %s" % _fmt_valor(v))
            out.append(("%s: %s -> %s (%s)" % (ref, _fmt_valor(v), _fmt_valor(n), nombre), f))
    # 2) piezas faciles de conseguir
    for ref, c in sorted(prog.comps.items()):
        fam = FAMILIA.get(c.tipo)
        if fam is None or c.tipo in COMUNES[fam][:1]:
            continue
        pines = set(p["nombre"] for p in c.p["pines"])
        conectados = {p for p in pines if fuente.red_de("%s.%s" % (ref, p)) is not None}
        for nuevo in COMUNES[fam]:
            if nuevo == c.tipo or nuevo not in plantillas:
                continue
            pn = set(p["nombre"] for p in plantillas[nuevo]["pines"])
            if not conectados <= pn:
                continue
            # los pines de alimentacion del nuevo tienen que estar conectados
            if fam == "opamp" and not {"VS+", "VS-"} <= conectados and {"VS+", "VS-"} <= pn and "VS+" in str(
                    plantillas[nuevo].get("logico", "")):
                continue
            f = fuente.copia()
            f.poner_token(ref, 1, nuevo, "antes %s" % c.tipo)
            out.append(("%s: %s -> %s (mas facil de conseguir)" % (ref, c.tipo, nuevo), f))
            break
    # 3) menos valores distintos: igualar piezas de la misma clase con valores a menos de 25 %
    grupos = {}
    for ref, c in prog.comps.items():
        if c.tipo in PASIVOS and fuente.valor(ref):
            grupos.setdefault(PASIVOS[c.tipo], []).append((fuente.valor(ref), ref))
    for clase, items in grupos.items():
        items.sort()
        for (v1, r1), (v2, r2) in zip(items, items[1:]):
            if v1 != v2 and v2 / v1 < 1.25:
                for (va, ra), (vb, rb) in (((v1, r1), (v2, r2)), ((v2, r2), (v1, r1))):
                    f = fuente.copia()
                    f.poner_token(rb, 2, _fmt_valor(va), "antes %s; igual que %s" % (_fmt_valor(vb), ra))
                    out.append(("%s: %s -> %s (igual que %s: un valor menos)" % (rb, _fmt_valor(vb), _fmt_valor(va), ra),
                                f))
    return out


def _tests_que_pasan(texto):
    """Lineas de los `test` que pasan con el motor propio (compilando de verdad, con cables)."""
    import tempfile
    ruta = os.path.join(tempfile.mkdtemp(prefix="simplificar_t_"), "t.uhin")
    with open(ruta, "w", encoding="utf-8") as fh:
        fh.write(texto)
    prog, inf = uhin.compilar(ruta, silencioso=True, probar_tests=True, motor="propio")
    return {t["linea"] for t in inf.get("tests", []) if t["ok"]}


# ---------------------------------------------------------------- principal

def simplificar(texto, menos=True, facil=True, tol=None, registro=print, prohibidos=()):
    """Devuelve (texto simplificado, cambios aceptados [(modo, descripcion, desvio)], huella final)."""
    tol = tol or {}
    plantillas = uhin.cargar_plantillas()
    prog0 = uhin.leer(texto)
    pares = _pares_y_bandas(prog0)
    con_osc = any(d["tipo"] in ("f0", "polo") and "/" not in d["objetivo"] for d in prog0.tests)
    # la frecuencia de un oscilador se compara con la mitad de la tolerancia mas estricta de sus test
    # (un cristal pide 0,02 %: el 0,5 % general dejaria pasar cambios que el test rechaza)
    tol = dict(tol or {})
    fr = [d["tol"] for d in prog0.tests if d["tipo"] in ("f0", "polo") and d["relativa"]]
    if fr and "tol_osc" not in tol:
        tol["tol_osc"] = min(0.005, min(fr) / 2.0)
    ref = huella(texto, pares, con_osc)
    registro("huella del original: %d redes, %d respuestas en frecuencia%s" % (
        len(ref.op), len(ref.h), (", oscila a %s" % _si(ref.osc[0], "Hz")) if ref.osc and ref.osc[1] > 0 else ""))
    # sin respuesta en frecuencia ni oscilador que comparar, el punto de operacion no ve los
    # capacitores ni los inductores: solo se admiten los cambios exactos y los de resistencias
    solo_dc = not ref.h and ref.osc is None
    if solo_dc:
        registro("  (no hay test de ganancia/fase/polo ni fuente vac: solo cambios exactos y resistencias)")
    actual = Fuente(texto)
    cambios = []
    pasos = []
    probados = 0
    pasan_orig = None
    for modo in (["menos"] if menos else []) + (["facil"] if facil else []):
        rechazados = set(prohibidos)
        while True:
            cands = candidatos_menos(actual) if modo == "menos" else [
                (d, f, False) for d, f in candidatos_facil(actual, plantillas)]
            if modo == "menos":
                cands.sort(key=lambda c: not c[2])     # primero los exactos
                if solo_dc:
                    cands = [c for c in cands if c[2]]
            elif solo_dc:
                progx = uhin.leer(actual.texto())
                cands = [c for c in cands if re.match(r"^(\S+):", c[0]) and
                         progx.comps.get(re.match(r"^(\S+):", c[0]).group(1)) is not None and
                         progx.comps[re.match(r"^(\S+):", c[0]).group(1)].tipo == "res"]
            hecho = False
            for desc, f, exacto in cands:
                if desc in rechazados:
                    continue
                probados += 1
                try:
                    antes_c, despues_c = actual.conectados(), f.conectados()
                    colgada = next((r for r, n in antes_c.items() if r in despues_c and despues_c[r] < n
                                    and r in f.comps()), None)
                    if colgada is None:
                        colgada = next((r for r in antes_c if r not in despues_c and r in f.comps()), None)
                    if colgada is not None:
                        rechazados.add(desc)
                        continue                    # dejaria a otra pieza con pines sueltos
                    h = huella(f.texto(), pares, con_osc)
                    t2 = dict(tol)
                    if "facil de conseguir" in desc:
                        # cambiar de pieza siempre corre algo la polarizacion: margen mas ancho, y los
                        # test del programa (la red de seguridad del final) deciden si sigue cumpliendo
                        t2 = {"tol_op": 0.10, "tol_op_abs": 0.05, "tol_db": 1.5, "tol_fase": 15.0,
                              "tol_osc": min(0.02, 4 * tol.get("tol_osc", 0.005))}
                    ok, desvio = comparar(ref, h, alias=f.alias, **t2)
                    if not ok and "facil de conseguir" in desc and prog0.tests:
                        # con test: vale si cumple todos los que el original cumplia
                        if pasan_orig is None:
                            pasan_orig = _tests_que_pasan(texto)
                        nuevos = _tests_que_pasan(f.texto())
                        if pasan_orig <= nuevos:
                            ok = True
                            desvio = "cumple %d/%d test (antes %d); %s" % (len(nuevos), len(prog0.tests),
                                                                           len(pasan_orig), desvio)
                except Exception as e:
                    ok, desvio = False, "no se pudo simular: %s" % e
                if ok:
                    actual = f
                    cambios.append((modo, desc, desvio))
                    pasos.append(f.texto())
                    registro("  acepto: %-55s (%s)" % (desc, desvio))
                    hecho = True
                    break
                rechazados.add(desc)
            if not hecho:
                break
    return actual.texto(), cambios, probados, pasos


def simplificar_texto(texto, nombre="circuito.uhin", menos=True, facil=True, tol=None, registro=print):
    """Simplifica con la red de seguridad de los test -> (texto final con cabecera, cambios, n0, n1, probados).

    Si con los cambios aceptados algun `test` falla, se busca el cambio que lo rompe, se prohibe y se
    vuelve a simplificar sin el (hasta 5 veces)."""
    import tempfile
    t0 = time.time()
    n0 = len([c for c in uhin.leer(texto).comps.values() if c.tipo != "gnd"])
    registro("== simplificar %s (%d componentes)" % (nombre, n0))
    tmp = tempfile.mkdtemp(prefix="simplificar_")
    n_tests = len(uhin.leer(texto).tests)
    prohibidos = set()

    def pasan(t):
        prueba = os.path.join(tmp, "prueba.uhin")
        with open(prueba, "w", encoding="utf-8") as fh:
            fh.write(t)
        prog_, inf_ = uhin.compilar(prueba, silencioso=True, probar_tests=True, motor="propio")
        return [x for x in inf_.get("tests", []) if not x["ok"]]
    probados = 0
    for vuelta in range(6):
        nuevo, cambios, prob, pasos = simplificar(texto, menos, facil, tol, prohibidos=prohibidos,
                                                  registro=registro if vuelta == 0 else (lambda *a: None))
        probados += prob
        if not cambios or not n_tests:
            break
        malos = pasan(nuevo)
        if not malos:
            break
        culpable = cambios[-1][1]
        for k in range(len(pasos) - 1, -1, -1):
            previo = pasos[k - 1] if k else texto
            if not pasan(previo):
                culpable = cambios[k][1]
                break
        prohibidos.add(culpable)
        registro("  no sirve: %-53s (rompe el test de la linea %d); vuelvo a simplificar sin el" % (
            culpable, malos[0]["linea"]))
    else:
        nuevo, cambios = texto, []
    if prohibidos and cambios:
        for modo, desc, desvio in cambios:
            registro("  acepto: %-55s (%s)" % (desc, desvio))
    n1 = len([c for c in uhin.leer(nuevo).comps.values() if c.tipo != "gnd"])
    cab = ["# simplificado por simplificar.py de %s: %d -> %d componentes, %d cambios" % (
        nombre, n0, n1, len(cambios))]
    for modo, desc, desvio in cambios:
        cab.append("#   [%s] %s  (efecto: %s)" % ("menos piezas" if modo == "menos" else "mas facil", desc, desvio))
    cab.append("# (c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.")
    registro("== %d variantes probadas en %.1f s; %d -> %d componentes" % (probados, time.time() - t0, n0, n1))
    return "\n".join(cab) + "\n" + nuevo, cambios, n0, n1, probados


def verificar(ruta, registro=print):
    """Compila de verdad (con cables) y corre todos los test -> (tests ok, total)."""
    prog, inf = uhin.compilar(ruta, silencioso=True, probar_tests=True, motor="propio")
    tests = inf.get("tests", [])
    registro("== %s: trazado %s; tests %d/%d con el motor propio" % (
        os.path.basename(ruta),
        "limpio" if not any(inf[k] for k in ("solapes", "cruces", "atraviesa", "toques")) else
        "con %d cruces" % inf["cruces"], sum(1 for t in tests if t["ok"]), len(tests)))
    for t in tests:
        if not t["ok"]:
            registro("   FALLA linea %d: %s -> %s %s" % (t["linea"], t["texto"][5:], t["medido"], t["nota"] or ""))
    return sum(1 for t in tests if t["ok"]), len(tests)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 1
    ruta = args[0]
    texto = open(ruta, encoding="utf-8").read()
    menos = "--facil" not in sys.argv or "--menos" in sys.argv
    facil = "--menos" not in sys.argv or "--facil" in sys.argv
    tol = {}
    if "--tol-op" in sys.argv:
        tol["tol_op"] = float(sys.argv[sys.argv.index("--tol-op") + 1].rstrip("%")) / 100.0
    if "--tol-db" in sys.argv:
        tol["tol_db"] = float(sys.argv[sys.argv.index("--tol-db") + 1])
    salida = sys.argv[sys.argv.index("--salida") + 1] if "--salida" in sys.argv else \
        os.path.splitext(ruta)[0] + "_simple.uhin"
    final, cambios, n0, n1, probados = simplificar_texto(texto, os.path.basename(ruta), menos, facil, tol)
    with open(salida, "w", encoding="utf-8") as fh:
        fh.write(final)
    verificar(salida)
    print("   escrito:", salida)
    return 0


if __name__ == "__main__":
    sys.exit(main())
