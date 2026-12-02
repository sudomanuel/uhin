# -*- coding: utf-8 -*-
"""
analisis.py - Simular un circuito de UHIN con el motor propio y ver sus senales.

    python analisis.py circuito.uhin                       # los 'sim' del programa (o el punto de operacion)
    python analisis.py circuito.uhin op
    python analisis.py circuito.uhin tran 100u 2n --empujon C1 [--desde 50u] --png ondas.png
    python analisis.py circuito.uhin ac 1k 10M --png bode.png
    ... [--ver C,B,I(Q1.C),P(R4)] [--csv datos.csv] [--con S1]   (--con: interruptor en su otra posicion)
    ... [--titulo "Modo 1 - Colpitts LC"]                       (titulo de la grafica)

Usa netlista.py (netlist del .ms14 sin Multisim, con los nodos nombrados como las redes del
programa) y motor.py. Por cada componente entrega:

    V(RED)            tension de una red respecto de masa
    V(R1)             tension entre los pines de una pieza de dos pines (pin 1 - pin 2)
    I(R1)  I(Q1.C)    corriente que entra por el pin (en piezas de dos pines, por el pin 1)
    P(R1)             potencia que absorbe la pieza (negativa si entrega: fuentes)
    Q(C1)  E(C1)      carga y energia de un capacitor (en un inductor, flujo y energia)

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import math
import os
import re
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import numpy as np  # noqa: E402

import motor  # noqa: E402
import netlista  # noqa: E402

UNIDAD = {"V": "V", "I": "A", "P": "W", "Q": "C", "E": "J", "F": "Wb"}


def _si(v, u=""):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "--"
    a = abs(v)
    for f, pre in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")):
        if a >= f * 0.9995:
            return "%.4g %s%s" % (v / f, pre, u)
    return "%.3g %s" % (v, u) if a else "0 %s" % u


def spice(v):
    """Numero en notacion SPICE para un campo editable: 91.88e6 -> '91.88meg' (en SPICE 'M' es mili)."""
    if v is None:
        return ""
    a = abs(v)
    for f, pre in ((1e12, "t"), (1e9, "g"), (1e6, "meg"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"),
                   (1e-9, "n"), (1e-12, "p"), (1e-15, "f")):
        if a >= f * 0.9995:
            return ("%.4g" % (v / f)) + pre
    return "0" if a == 0 else "%.4g" % v


class Sesion(object):
    """Un circuito listo para simular: su netlist propio y la traduccion a nombres de UHIN."""

    def __init__(self, ms14, prog=None, estados=None):
        nombres = None
        if prog is not None:
            import uhin
            nombres = uhin.nombres_redes(prog)
        self.prog = prog
        self.nl = netlista.netlista(ms14, nombres, estados)
        self.nl_ruta = ms14
        self.texto = self.nl.texto
        self.redes = {}                     # nodo SPICE (minusculas) -> nombre de red para mostrar
        for (ref, pin), nodo in self.nl.nodos.items():
            self.redes.setdefault(nodo.lower(), nodo)
        # pines de cada componente: refdes -> [(pin, nodo)]
        self.pines = {}
        for (ref, pin), nodo in sorted(self.nl.nodos.items()):
            self.pines.setdefault(ref, []).append((pin, nodo))
        self.elemento = {ref: el.lower() for ref, el in self.nl.elementos.items()}
        self.tipo = {}
        if prog is not None:
            for ref, c in prog.comps.items():
                self.tipo[ref] = c.tipo

    # ---- analisis
    def op(self):
        return motor.op(self.texto)

    def tran(self, tstop, paso, empujon=None, desde=0.0):
        texto = self.texto
        if empujon:
            import simular
            texto = simular._empujon(texto, empujon)[0]
        return motor.tran(texto, tstop, paso, empezar=desde)

    def ac(self, f0, f1, puntos=20):
        return motor.ac(self.texto, f0, f1, puntos)

    # ---- senales
    def componentes(self):
        return [r for r in self.elemento if r in self.pines]

    def nodos(self):
        return sorted({n for n in self.redes.values() if n != "0"}, key=lambda n: (n[0].isdigit(), n))

    def senales_componente(self, res, ref):
        """[(nombre, unidad, datos)] de un componente en un resultado (op, tran o ac)."""
        el = self.elemento.get(ref)
        if el is None:
            return []
        try:
            term = res.terminales(el)
        except motor.ErrorMotor:
            return []
        pines = self.pines.get(ref, [])
        por_nodo = {}
        for pin, nodo in pines:
            por_nodo.setdefault(nodo.lower(), []).append(pin)
        out = []
        dos = len(pines) == 2 and len(term) == 2
        if dos:
            (p1, n1), (p2, n2) = pines
            i1 = dict((n.lower(), i) for n, i in term).get(n1.lower())
            if i1 is None:
                i1 = term[0][1]
            v = res.v(n1) - res.v(n2) if n1 != "0" or n2 != "0" else res.v(n1)
            out.append(("V(%s)" % ref, "V", v))
            out.append(("I(%s)" % ref, "A", i1))
        else:
            for nodo, i in term:
                nombre_pin = "/".join(por_nodo.get(nodo.lower(), [nodo]))
                out.append(("I(%s.%s)" % (ref, nombre_pin), "A", i))
        if res.tipo != "ac":
            p = np.zeros(len(res.eje))
            for nodo, i in term:
                p = p + res.v(nodo) * i
            out.append(("P(%s)" % ref, "W", p))
            disp = res.sim.disp.get(el)
            if isinstance(disp, motor.Capacitor) and dos:
                q = disp.c * v
                out.append(("Q(%s)" % ref, "C", q))
                out.append(("E(%s)" % ref, "J", 0.5 * disp.c * v * v))
            elif isinstance(disp, motor.Inductor) and dos:
                out.append(("F(%s)" % ref, "Wb", disp.l * i1))
                out.append(("E(%s)" % ref, "J", 0.5 * disp.l * i1 * i1))
        return out

    def senales(self, res):
        """Todas las senales: tensiones de red y las de cada componente -> {nombre: (unidad, datos)}."""
        out = {}
        for n in self.nodos():
            out["V(%s)" % n] = ("V", res.v(n))
        for ref in self.componentes():
            for nombre, u, d in self.senales_componente(res, ref):
                out[nombre] = (u, d)
        return out

    def tabla_op(self, res):
        """Filas para mostrar el punto de operacion: (que, valor con unidad)."""
        filas = [("V(%s)" % n, _si(float(res.v(n)[0]), "V")) for n in self.nodos()]
        for ref in self.componentes():
            for nombre, u, d in self.senales_componente(res, ref):
                if nombre.startswith(("I(", "P(")):
                    filas.append((nombre, _si(float(np.real(d[0])), u)))
        return filas


def graficar(res, senales, elegidas, salida=None, titulo=None, figura=None):
    """Dibuja las senales elegidas: un panel por unidad (V, A, W...). En AC, modulo y fase."""
    import matplotlib
    if figura is None and salida:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig = figura or plt.figure(figsize=(9, 6), dpi=110)
    fig.clear()
    elegidas = [e for e in elegidas if e in senales]
    if not elegidas:
        ax = fig.add_subplot(111)
        ax.text(0.5, 0.5, "Elige senales para ver", ha="center", va="center", transform=ax.transAxes)
        ax.set_axis_off()
        return fig
    x = res.eje
    if res.tipo == "ac":
        ax1 = fig.add_subplot(211)
        ax2 = fig.add_subplot(212, sharex=ax1)
        for e in elegidas:
            u, d = senales[e]
            d = np.asarray(d)
            mag = np.abs(d)
            ax1.semilogx(x, 20 * np.log10(np.maximum(mag, 1e-30)) if u == "V" else mag, label=e)
            ax2.semilogx(x, np.degrees(np.angle(d)), label=e)
        ax1.tick_params(labelbottom=False)
        ax1.set_ylabel("magnitud (dB si es tension)")
        ax2.set_ylabel("fase (grados)")
        ax2.set_xlabel("frecuencia (Hz)")
        for ax in (ax1, ax2):
            ax.grid(True, which="both", alpha=0.3)
        ax1.legend(fontsize=8, loc="best")
    else:
        unidades = []
        for e in elegidas:
            u = senales[e][0]
            if u not in unidades:
                unidades.append(u)
        escala_t, nombre_t = 1.0, "s"
        if len(x) and x[-1] > 0:
            for f, n in ((1e-9, "ns"), (1e-6, "us"), (1e-3, "ms"), (1.0, "s")):
                if x[-1] < 2000 * f:
                    escala_t, nombre_t = f, n
                    break
        ejes = {}
        for k, u in enumerate(unidades):
            ax = fig.add_subplot(len(unidades), 1, k + 1, sharex=ejes[unidades[0]] if k else None)
            ejes[u] = ax
            ax.set_ylabel({"V": "tension (V)", "A": "corriente (A)", "W": "potencia (W)", "C": "carga (C)",
                           "J": "energia (J)", "Wb": "flujo (Wb)"}.get(u, u))
            ax.grid(True, alpha=0.3)
        for e in elegidas:
            u, d = senales[e]
            ejes[u].plot(np.asarray(x) / escala_t, np.real(d), label=e, linewidth=1)
        for ax in ejes.values():
            ax.legend(fontsize=8, loc="upper right")
        for u in unidades[:-1]:
            ejes[u].tick_params(labelbottom=False)
        ejes[unidades[-1]].set_xlabel("tiempo (%s)" % nombre_t)
    if titulo:
        fig.suptitle(titulo, fontsize=10)
    if fig.get_layout_engine() is None:
        fig.tight_layout()
    if salida:
        _guardar_figura(fig, salida)
    return fig


def _guardar_figura(fig, salida, intentos=20):
    """Guarda en un temporal y lo pone en su lugar: si el visor de fotos tiene abierta la imagen
    anterior, Windows niega abrirla para escribir (Errno 22) por un momento; se reintenta."""
    import time
    base, ext = os.path.splitext(salida)
    tmp = "%s.tmp%s" % (base, ext or ".png")
    fig.savefig(tmp)
    for _ in range(intentos):
        try:
            os.replace(tmp, salida)
            return
        except OSError:
            time.sleep(0.5)
    os.remove(tmp)
    raise OSError("no se pudo escribir %s (esta abierta en otro programa?)" % salida)


def guardar_csv(res, senales, elegidas, ruta):
    cols = [e for e in elegidas if e in senales]
    with open(ruta, "w", encoding="utf-8") as fh:
        if res.tipo == "ac":
            fh.write("f," + ",".join("|%s|,fase(%s)" % (c, c) for c in cols) + "\n")
            for k, f in enumerate(res.eje):
                fh.write("%g," % f + ",".join("%g,%g" % (abs(senales[c][1][k]), math.degrees(np.angle(senales[c][1][k])))
                                              for c in cols) + "\n")
        else:
            fh.write("t," + ",".join(cols) + "\n")
            for k, t in enumerate(res.eje):
                fh.write("%g," % t + ",".join("%g" % float(np.real(senales[c][1][k])) for c in cols) + "\n")


def sesion_de_uhin(ruta_uhin, salida=None):
    """Compila el .uhin (sin Multisim) y devuelve (programa, sesion)."""
    import uhin
    prog, inf = uhin.compilar(ruta_uhin, salida, silencioso=True, probar_tests=False)
    return prog, Sesion(inf["salida"], prog)


SIMPLES = {"spst": ("abierto", "cerrado"), "pulsador": ("sin pulsar", "pulsado")}


def posiciones(prog, estados=None):
    """Como queda cada interruptor, dicho por lo que conecta: ['S1 en L1'] (spdt: el comun 2 va al 1
    en su posicion inicial y al 3 en la otra) o ['S2 cerrado']. estados = {refdes: True} si esta en la otra."""
    if prog is None:
        return ["%s en la otra posicion" % r for r in sorted(estados or {})]
    estados = estados or {}
    out = []
    for ref in sorted(r for r, c in prog.comps.items() if c.tipo in ("spst", "spdt", "pulsador")):
        otra = bool(estados.get(ref))
        tipo = prog.comps[ref].tipo
        if tipo in SIMPLES:
            out.append("%s %s" % (ref, SIMPLES[tipo][otra]))
            continue
        pin = "3" if otra else "1"
        red = next((r for r in prog.redes if (ref, pin) in [(a, str(b)) for a, b in r.pines]), None)
        otros = [a for a, _ in red.pines if a != ref] if red else []
        out.append("%s en %s" % (ref, "/".join(otros) if otros else "su pin %s" % pin))
    return out


def rotulo(ruta, prog=None, estados=None, tipo=None):
    """(titulo, nombre de archivo) de una grafica: el circuito, el analisis y la posicion de los interruptores."""
    base = os.path.splitext(os.path.basename(ruta))[0]
    pos = posiciones(prog, estados)
    analisis_ = {"tran": "transitorio", "ac": "barrido AC"}.get(tipo)
    titulo = base + (" - %s" % analisis_ if analisis_ else "") + (" (%s)" % ", ".join(pos) if pos else "")
    archivo = "_".join([base] + ([tipo] if tipo else []) + [re.sub(r"[^\w-]+", "-", p).strip("-") for p in pos])
    return titulo, archivo + ".png"


def _arg(nombre, defecto=None):
    if nombre in sys.argv:
        return sys.argv[sys.argv.index(nombre) + 1]
    return defecto


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:]]
    if not args:
        print(__doc__)
        return 1
    import time
    ruta = args[0]
    prog, ses = sesion_de_uhin(ruta) if ruta.lower().endswith(".uhin") else (None, Sesion(ruta))
    pedido = []
    resto = [a for a in args[1:]]
    if resto and resto[0] in ("op", "tran", "ac"):
        tipo = resto[0]
        if tipo == "op":
            pedido.append({"tipo": "op"})
        elif tipo == "tran":
            pedido.append({"tipo": "tran", "tran": motor.valor(resto[1]), "paso": motor.valor(resto[2]) if len(resto) > 2
                           and not resto[2].startswith("--") else None, "empujon": _arg("--empujon"),
                           "desde": motor.valor(_arg("--desde")) if _arg("--desde") else None})
        else:
            pedido.append({"tipo": "ac", "f0": motor.valor(resto[1]), "f1": motor.valor(resto[2]),
                           "puntos": int(_arg("--puntos", 20))})
    elif prog is not None and prog.sims:
        pedido = prog.sims
    else:
        pedido.append({"tipo": "op"})
    ver = _arg("--ver")
    con_cli = [x for x in (_arg("--con") or "").split(",") if x]
    sesiones = {}
    for k, d in enumerate(pedido):
        t0 = time.time()
        con = tuple(sorted(con_cli or d.get("con", [])))
        if con not in sesiones:
            sesiones[con] = ses if not con else Sesion(ses.nl_ruta, prog, {r: True for r in con})
        ses_d = sesiones[con]
        if con:
            print("== (%s)" % ", ".join(posiciones(prog, {x: True for x in con})))
        if d["tipo"] == "op":
            r = ses_d.op()
            print("== punto de operacion (%.2f s)" % (time.time() - t0))
            for que, val in ses_d.tabla_op(r):
                print("  %-22s %s" % (que, val))
            continue
        if d["tipo"] == "tran":
            paso = d.get("paso") or d["tran"] / 2000.0
            r = ses_d.tran(d["tran"], paso, d.get("empujon"), d.get("desde") or 0.0)
            print("== transitorio %s, paso %s (%.2f s, %d puntos)" % (_si(d["tran"], "s"), _si(paso, "s"),
                                                                     time.time() - t0, len(r.eje)))
        else:
            r = ses_d.ac(d["f0"], d["f1"], d.get("puntos", 20))
            print("== barrido AC %s a %s (%.2f s)" % (_si(d["f0"], "Hz"), _si(d["f1"], "Hz"), time.time() - t0))
        sen = ses_d.senales(r)
        elegidas = ver.split(",") if ver else ["V(%s)" % n for n in ses_d.nodos()][:4]
        elegidas = [e if "(" in e else "V(%s)" % e for e in elegidas]
        for e in elegidas:
            if e not in sen:
                print("  (no hay %s; hay: %s)" % (e, ", ".join(sorted(sen)[:30])))
                continue
            u, dat = sen[e]
            dat = np.asarray(dat)
            if r.tipo == "ac":
                m = np.abs(dat)
                i = int(np.argmax(m))
                print("  %-16s max %s a %s" % (e, _si(float(m[i]), u), _si(float(r.eje[i]), "Hz")))
            else:
                print("  %-16s min %s  max %s  final %s" % (e, _si(float(dat.min()), u), _si(float(dat.max()), u),
                                                           _si(float(dat[-1]), u)))
        png = _arg("--png")
        if png:
            base, ext = os.path.splitext(png)
            salida = png if len(pedido) == 1 else "%s_%d%s" % (base, k + 1, ext or ".png")
            titulo = _arg("--titulo") or rotulo(ruta, prog, {r: True for r in con}, r.tipo)[0]
            graficar(r, sen, elegidas, salida, titulo=titulo)
            print("  grafica:", salida)
        csv = _arg("--csv")
        if csv:
            base, ext = os.path.splitext(csv)
            salida = csv if len(pedido) == 1 else "%s_%d%s" % (base, k + 1, ext or ".csv")
            guardar_csv(r, sen, elegidas, salida)
            print("  datos:", salida)
    return 0


if __name__ == "__main__":
    sys.exit(main())
