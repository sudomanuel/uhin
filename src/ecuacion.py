# -*- coding: utf-8 -*-
"""
ecuacion.py - La ecuacion de un circuito de UHIN: H(s), polos, ceros y ecuacion diferencial.

    python ecuacion.py circuito.uhin SAL [ENT]        # H(s) = V(SAL)/V(ENT) (o respecto de la fuente AC)
    python ecuacion.py circuito.uhin                   # salida y entrada de los test 'ganancia SAL/ENT'

Todo circuito de piezas concentradas cumple G x + C dx/dt = u (analisis nodal modificado; las
piezas no lineales entran linealizadas en su punto de operacion). En el dominio de s:
(G + sC) X(s) = U(s), y la relacion entre una salida y una entrada es una funcion racional
H(s) = N(s)/D(s). De ahi salen:

- polos (raices de D) y ceros (raices de N); por cada par de polos complejos, su frecuencia
  natural f0, el amortiguamiento zeta y Q = 1/(2 zeta); un par con parte real positiva es un
  oscilador que arranca (su parte imaginaria es la frecuencia de arranque);
- la ecuacion diferencial: a_n y^(n) + ... + a_0 y = b_m u^(m) + ... + b_0 u;
- con pocas incognitas, H(s) simbolica en los nombres de las piezas (R1, C1, L1...); los
  transistores y los modelos internos entran con sus valores numericos.

Dos circuitos con la misma H(s) (los mismos polos, ceros y ganancia en la banda de interes)
hacen lo mismo: es la base del simplificador (simplificar.py).

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import math
import os
import re
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import numpy as np  # noqa: E402
import scipy.linalg as sl  # noqa: E402

import motor  # noqa: E402

LIMITE_INF = 1e14          # |s| mayor: polo o cero "en el infinito" (sale de una C singular)
FUGA = 1e-2                # polo real con |s| menor (tau > 100 s): un capacitor que se carga por una fuga
                           # (gmin, un interruptor abierto); con G casi singular su signo no es fiable


def _si(v, u=""):
    import analisis
    return analisis._si(v, u)


class Transferencia(object):
    """H(s) = k * prod(s - z) / prod(s - p), con sus derivados."""

    def __init__(self, polos, ceros, k, salida, entrada, sim=None, x_op=None):
        self.polos = np.array(sorted(polos, key=lambda p: (abs(p), p.imag)))
        self.ceros = np.array(sorted(ceros, key=lambda z: (abs(z), z.imag)))
        self.k = k
        self.salida, self.entrada = salida, entrada
        self.sim, self.x_op = sim, x_op
        self.simbolica = None

    def __call__(self, s):
        s = np.asarray(s, dtype=complex)
        num = np.ones_like(s) * self.k
        for z in self.ceros:
            num = num * (s - z)
        for p in self.polos:
            num = num / (s - p)
        return num

    def coeficientes(self):
        """(b, a): numerador y denominador en potencias decrecientes de s, con a[0] = 1."""
        a = np.real_if_close(np.poly(self.polos), tol=1e6) if len(self.polos) else np.array([1.0])
        b = np.real_if_close(self.k * np.poly(self.ceros), tol=1e6) if len(self.ceros) else np.array([self.k])
        return np.real(b), np.real(a)

    def ganancia_dc(self):
        if any(abs(p) < 1e-9 for p in self.polos):
            return float("inf")
        return float(np.real(self(0.0)))

    def pares(self):
        """Polos agrupados: [(tipo, f0, zeta, Q, polo)] con tipo 'real' o 'complejo'."""
        out, vistos = [], []
        for p in self.polos:
            if any(abs(p - np.conj(v)) < 1e-6 * max(1.0, abs(p)) for v in vistos):
                continue
            vistos.append(p)
            w0 = abs(p)
            if abs(p.imag) < 1e-9 * max(1.0, w0):
                out.append(("real", w0 / (2 * math.pi), None, None, p))
            else:
                zeta = -p.real / w0 if w0 else 0.0
                q = 1 / (2 * zeta) if zeta else float("inf")
                out.append(("complejo", w0 / (2 * math.pi), zeta, q, p))
        return out

    def oscila(self):
        """El par complejo con mayor parte real si es positiva (el oscilador arranca): (f, sigma) o None."""
        comp = [p for p in self.polos if p.imag > 0]
        if not comp:
            return None
        p = max(comp, key=lambda z: z.real)
        return (p.imag / (2 * math.pi), p.real) if p.real > 0 else None

    def reducida(self, f_max, f_min=0.0, tol_cancel=0.02, margen=30.0):
        """H(s) aproximada en la banda [f_min, f_max]: los polos y ceros con |s| > margen*2pi*f_max se
        quitan (su efecto en la banda es una constante), los de |s| < 2pi*f_min/margen pasan al origen
        (en la banda se comportan como s) y se cancelan los pares polo-cero cercanos. La ganancia se
        ajusta para que coincida con H exacta a mitad de banda."""
        w_hi = 2 * math.pi * f_max * margen
        w_lo = 2 * math.pi * f_min / margen if f_min else 0.0
        p = [x for x in self.polos if abs(x) <= w_hi]
        z = [x for x in self.ceros if abs(x) <= w_hi]
        p = [0j if abs(x) < w_lo else x for x in p]
        z = [0j if abs(x) < w_lo else x for x in z]
        for zz in list(z):
            cerca = [pp for pp in p if abs(pp - zz) <= tol_cancel * max(abs(zz), 1.0)]
            if cerca:
                p.remove(cerca[0])
                z.remove(zz)
        fm = math.sqrt(max(f_min, f_max / 1e4) * f_max)
        s0 = 2j * math.pi * fm
        r = Transferencia(p, z, 1.0, self.salida, self.entrada)
        h0, r0 = self(s0), r(s0)
        r.k = h0 / r0 if abs(r0) > 0 else self.k
        if abs(np.imag(r.k)) < 1e-3 * abs(r.k):
            r.k = float(np.real(r.k))
        r.banda = (f_min, f_max)
        # error de la aproximacion en la banda (dB, peor caso)
        fs = np.logspace(math.log10(max(f_min, f_max / 1e4)), math.log10(f_max), 60)
        he, hr = self(2j * math.pi * fs), r(2j * math.pi * fs)
        with np.errstate(divide="ignore", invalid="ignore"):
            err = np.abs(20 * np.log10(np.abs(hr) / np.abs(he)))
        r.error_db = float(np.nanmax(err)) if len(err) else 0.0
        return r

    def ecuacion_diferencial(self, y="y", u="u", digitos=5):
        """Texto: a_n y^(n) + ... + a_0 y = b_m u^(m) + ... + b_0 u (normalizada para a_0 = 1 si se puede)."""
        b, a = self.coeficientes()
        n, m = len(a) - 1, len(b) - 1
        # forma monica: la derivada mayor de y con coeficiente 1 (los mismos numeros que en H(s))
        esc = a[0]
        a = a / esc
        b = b / esc

        def lado(coef, var, grado):
            partes = []
            for i, c in enumerate(coef):
                orden = grado - i
                if abs(c) < 1e-300:
                    continue
                d = var if orden == 0 else ("d%s/dt" % var if orden == 1 else "d^%d%s/dt^%d" % (orden, var, orden))
                partes.append("%s %s" % (("%.*g" % (digitos, c)), d))
            return " + ".join(partes).replace("+ -", "- ") or "0"
        return "%s = %s" % (lado(a, y, n), lado(b, u, m))

    def texto_h(self, digitos=5):
        b, a = self.coeficientes()

        def poli(c):
            g = len(c) - 1
            partes = []
            for i, x in enumerate(c):
                o = g - i
                if abs(x) < 1e-300:
                    continue
                sx = "s" if o == 1 else ("s^%d" % o if o else "")
                partes.append(("%.*g" % (digitos, x)) + (" " + sx if sx else ""))
            return " + ".join(partes).replace("+ -", "- ") or "0"
        return "(%s) / (%s)" % (poli(b), poli(a))

    def resumen(self):
        """Lineas de texto para mostrar."""
        L = []
        L.append("H(s) = V(%s) / %s" % (self.salida, ("V(%s)" % self.entrada) if self.entrada else "fuente AC"))
        L.append("      = " + self.texto_h())
        if self.simbolica is not None:
            L.append("simbolica: H(s) = %s" % self.simbolica)
        gdc = self.ganancia_dc()
        L.append("ganancia en DC: %s" % ("infinita (polo en el origen)" if math.isinf(gdc) else
                                         "%.5g (%.2f dB)" % (gdc, 20 * math.log10(abs(gdc))) if gdc else "0"))
        L.append("ecuacion diferencial (y = v(%s), u = %s):" % (self.salida,
                                                                ("v(%s)" % self.entrada) if self.entrada else "fuente"))
        L.append("   " + self.ecuacion_diferencial())
        L.append("polos (%d):" % len(self.polos))
        for tipo, f0, zeta, q, p in self.pares():
            if tipo == "real":
                L.append("   real      s = %-14s  f = %s%s" % ("%.5g" % p.real, _si(f0, "Hz"),
                                                              "   (inestable)" if p.real > 0 else ""))
            else:
                L.append("   complejo  s = %.5g +/- j%.5g   f0 = %s  zeta = %.4g  Q = %.4g%s" % (
                    p.real, abs(p.imag), _si(f0, "Hz"), zeta, q,
                    "   ARRANCA: oscila a %s" % _si(abs(p.imag) / 2 / math.pi, "Hz") if p.real > 0 else ""))
        if len(self.ceros):
            L.append("ceros (%d):" % len(self.ceros))
            for z in self.ceros:
                L.append("   s = %.5g %s j%.5g   (|s|/2pi = %s)" % (z.real, "+" if z.imag >= 0 else "-", abs(z.imag),
                                                                 _si(abs(z) / 2 / math.pi, "Hz")))
        return L

    def resumen_banda(self, f_min, f_max):
        """La forma reducida en la banda, en pocas lineas."""
        r = self.reducida(f_max, f_min)
        L = ["en la banda %s - %s (error de la aproximacion %.2f dB):" % (_si(f_min, "Hz"), _si(f_max, "Hz"), r.error_db)]
        L.append("   H(s) ~ " + r.texto_h())
        L.append("   ecuacion: " + r.ecuacion_diferencial())
        for tipo, f0, zeta, q, p in r.pares():
            if tipo == "real":
                L.append("   polo real en %s" % _si(f0, "Hz"))
            else:
                L.append("   par de polos: f0 = %s, Q = %.4g%s" % (_si(f0, "Hz"), q, "  (oscila)" if p.real > 0 else ""))
        nz = sum(1 for z in r.ceros if abs(z) == 0)
        if nz:
            L.append("   %d cero(s) en el origen (pasa-altos / derivador en la banda)" % nz)
        fm = math.sqrt(max(f_min, f_max / 1e4) * f_max)
        hm = r(2j * math.pi * fm)
        L.append("   |H| a %s: %.4g (%.2f dB)" % (_si(fm, "Hz"), abs(hm), 20 * math.log10(abs(hm)) if abs(hm) else -999))
        return L


def _vector_salida(sim, nodo):
    N = sim.N
    e = np.zeros(N)
    i = sim.nodo(nodo, crear=False) if nodo not in ("0", "gnd") else None
    if i is None or i < 0:
        raise motor.ErrorMotor("no hay un nodo %s" % nodo)
    e[i] = 1.0
    return e


def polos_de(G, C):
    """Raices de det(G + sC) = 0 por autovalores generalizados. Un par casi sobre el eje jw (un cristal:
    sigma de cientos frente a omega de 3e7) sale de ahi con un error de cientos en sigma, que decide
    si el oscilador arranca: esos se rehacen con desplazamiento e inversion (_refinar)."""
    w = sl.eig(G, -C, right=False)
    polos = [p for p in w if np.isfinite(p) and abs(p) < LIMITE_INF]
    out = []
    for p in polos:
        q = _refinar(G, C, p) if p.imag != 0 and abs(p.real) < 0.01 * abs(p) else p
        # dos polos vecinos que caen en el mismo: el segundo se queda como estaba
        out.append(p if any(abs(q - o) <= 1e-9 * abs(q) for o in out) else q)
    return out


def _refinar(G, C, p, vueltas=4):
    """El polo mas cercano a p: los autovalores de (G + p C)^-1 C son -1/(s - p), asi que el polo
    vecino sale como el mayor y con la precision de resolver el sistema. Si se va lejos, queda p."""
    s = p
    for _ in range(vueltas):
        try:
            mu = np.linalg.eigvals(np.linalg.solve(G + s * C, C))
        except np.linalg.LinAlgError:
            break
        k = int(np.argmax(np.abs(mu)))
        if not np.isfinite(mu[k]) or mu[k] == 0:
            break
        s1 = s - 1 / mu[k]
        listo = abs(s1 - s) <= 1e-13 * abs(s)
        s = s1
        if listo:
            break
    return s if abs(s - p) < 0.01 * abs(p) else p


def _polos_ceros(G, C, b, e):
    """Polos y ceros de H(s) = e^T (G + sC)^-1 b, por autovalores generalizados."""
    polos = polos_de(G, C)
    N = G.shape[0]
    A = np.zeros((N + 1, N + 1))
    B = np.zeros((N + 1, N + 1))
    A[:N, :N] = G
    A[:N, N] = b
    A[N, :N] = e
    B[:N, :N] = -C
    wz = sl.eig(A, B, right=False)
    ceros = [z for z in wz if np.isfinite(z) and abs(z) < LIMITE_INF]
    return polos, ceros


def _limpiar_comun(polos, ceros, tol=1e-7):
    """Quita los pares polo-cero identicos (modos que no llegan a la salida)."""
    p, z = list(polos), list(ceros)
    for zz in list(z):
        cerca = [pp for pp in p if abs(pp - zz) <= tol * max(abs(zz), 1.0)]
        if cerca:
            p.remove(cerca[0])
            z.remove(zz)
    return p, z


class SinFuente(motor.ErrorMotor):
    """El circuito no tiene fuente AC y no se dio una red de entrada (un oscilador, por ejemplo)."""


class Modos(object):
    """Los modos naturales de un circuito (los polos de G + sC): lo que hay que mirar en un oscilador."""

    def __init__(self, polos):
        self.t = Transferencia(polos, [], 1.0, None, None)

    def resumen(self):
        L = ["Modos naturales del circuito (sin fuente de senal: los polos de todo el circuito)"]
        L.append("polos (%d):" % len(self.t.polos))
        for tipo, f0, zeta, q, p in self.t.pares():
            if tipo == "real":
                L.append("   real      s = %-14s  tau = %s%s" % ("%.5g" % p.real, _si(1 / abs(p.real), "s") if p.real else "--",
                                                                "   (crece)" if p.real > 0 else ""))
            else:
                L.append("   complejo  s = %.5g +/- j%.5g   f0 = %s  zeta = %.4g  Q = %.4g%s" % (
                    p.real, abs(p.imag), _si(f0, "Hz"), zeta, q,
                    "   ARRANCA: oscila a %s" % _si(abs(p.imag) / 2 / math.pi, "Hz") if p.real > 0 else ""))
        o = self.t.oscila()
        if o:
            L.append("")
            L.append("El circuito oscila: el par de polos crece con sigma = %+.4g 1/s (tiempo de crecimiento %s);"
                     % (o[1], _si(1 / o[1], "s")))
            L.append("arranca a %s. La amplitud final la fija la no linealidad (ver el transitorio)." % _si(o[0], "Hz"))
        else:
            L.append("")
            L.append("Ningun modo crece: el circuito es estable (no oscila por si solo).")
        return L


def modos(fuente):
    """Modos naturales del circuito linealizado -> Modos."""
    sim, x, G, C = motor.linealizar(fuente)
    N = sim.N
    return Modos(sin_fugas(polos_de(G[:N, :N], C[:N, :N])))


def sin_fugas(polos):
    """Los modos sin los polos reales de las fugas (|s| < FUGA): no son del circuito sino de gmin o de un
    interruptor abierto, y con un signo al azar harian creer que algo crece."""
    return [p for p in polos if not (p.imag == 0 and abs(p) < FUGA)]


def transferencia(fuente, salida, entrada=None):
    """H(s) = V(salida)/V(entrada) (o / fuente AC si entrada es None) del circuito linealizado.

    fuente: texto SPICE o un motor.Simulador ya preparado."""
    sim, x, G, C = motor.linealizar(fuente)
    N = sim.N
    G, C = G[:N, :N], C[:N, :N]
    u = np.zeros(N + 1, dtype=complex)
    for d in sim.fuentes:
        d.ac(u)
    b = np.real(u[:N])
    if not np.any(b):
        if not entrada:
            raise SinFuente("el circuito no tiene fuente con 'ac' (vac): elige una red de entrada o mira sus modos")
        # sin fuente AC: se inyecta una corriente de prueba en la red de entrada; V(salida)/V(entrada)
        # no depende de la corriente (es la respuesta del circuito desde ese punto)
        i_ent = sim.nodo(entrada, crear=False)
        if i_ent is None or i_ent < 0:
            raise motor.ErrorMotor("no hay un nodo %s" % entrada)
        b = np.zeros(N)
        b[i_ent] = 1.0
    e_out = _vector_salida(sim, salida)
    polos, ceros = _polos_ceros(G, C, b, e_out)
    polos, ceros = _limpiar_comun(polos, ceros)
    # ganancia: comparar con la respuesta exacta en un punto
    s0 = 1j * 2 * math.pi * 1234.5

    def exacta(e, s):
        return e @ np.linalg.solve(G + s * C, b)
    h_out = exacta(e_out, s0)
    if entrada:
        e_in = _vector_salida(sim, entrada)
        pin, cin = _polos_ceros(G, C, b, e_in)
        pin, cin = _limpiar_comun(pin, cin)
        # H = Hout/Hin: los ceros de Hin pasan a polos y viceversa
        polos2, ceros2 = _limpiar_comun(list(polos) + list(cin), list(ceros) + list(pin), tol=1e-6)
        h = h_out / exacta(e_in, s0)
        polos, ceros = polos2, ceros2
    else:
        h = h_out
    t = Transferencia(polos, ceros, 1.0, salida, entrada, sim, x)
    t.k = h / t(s0) if abs(t(s0)) > 0 else 0.0
    if abs(np.imag(t.k)) < 1e-6 * max(abs(t.k), 1e-300):
        t.k = float(np.real(t.k))
    return t


# ---------------------------------------------------------------- simbolica

def simbolica(texto, salida, entrada=None, max_incognitas=10, segundos=20):
    """H(s) simbolica para circuitos con R, L, C, fuentes y controladas lineales a nivel superior
    (los subcircuitos y los semiconductores entran numericos, linealizados). None si no se puede."""
    import sympy as sp
    sim, x, G, C = motor.linealizar(texto)
    N = sim.N
    if N > max_incognitas:
        return None
    s = sp.Symbol("s")
    Gs = sp.zeros(N, N)
    Cs = sp.zeros(N, N)
    # parte numerica: todo menos los R, L, C de nivel superior (que van con su nombre)
    Gn, Cn = G[:N, :N].copy(), C[:N, :N].copy()
    simbolos = {}

    def nombre(d):
        n = d.nombre
        base = n[1:] if len(n) > 1 else n
        return re.sub(r"[^A-Za-z0-9_]", "_", base.upper())

    def ij(a, b):
        return [(a, a, 1), (b, b, 1), (a, b, -1), (b, a, -1)]
    for d in sim.disp.values():
        if "." in d.nombre:
            continue
        if isinstance(d, motor.Resistencia):
            sym = sp.Symbol(nombre(d), positive=True)
            simbolos[sym] = d.r
            for i, j, sg in ij(d.a, d.b):
                if i >= 0 and j >= 0 and i < N and j < N:
                    Gn[i, j] -= sg / d.r
                    Gs[i, j] += sg / sym
        elif isinstance(d, motor.Capacitor):
            sym = sp.Symbol(nombre(d), positive=True)
            simbolos[sym] = d.c
            for i, j, sg in ij(d.a, d.b):
                if i >= 0 and j >= 0 and i < N and j < N:
                    Cn[i, j] -= sg * d.c
                    Cs[i, j] += sg * sym
        elif isinstance(d, motor.Inductor):
            sym = sp.Symbol(nombre(d), positive=True)
            simbolos[sym] = d.l
            k = d.k % (N + 1)
            Cn[k, k] += d.l
            Cs[k, k] -= sym
    # la conductancia minima que el motor pone en cada nodo no es parte del circuito
    for i in range(sim.nn):
        Gn[i, i] -= motor.GSHUNT
    # la parte numerica restante (redondeada para que sympy no arrastre ruido)
    for i in range(N):
        for j in range(N):
            if abs(Gn[i, j]) > 1e-15:
                Gs[i, j] += sp.Float(float(Gn[i, j]), 8)
            if abs(Cn[i, j]) > 1e-24:
                Cs[i, j] += sp.Float(float(Cn[i, j]), 8)
    u = np.zeros(N + 1, dtype=complex)
    for d in sim.fuentes:
        d.ac(u)
    bvec = sp.Matrix([sp.nsimplify(float(np.real(v))) for v in u[:N]])
    A = Gs + s * Cs
    io = sim.nodo(salida, crear=False)
    ii = sim.nodo(entrada, crear=False) if entrada else None
    import threading
    res = {}

    def calc():
        try:
            Xs = A.LUsolve(bvec)
            h = Xs[io] / Xs[ii] if ii is not None else Xs[io]
            h = sp.simplify(sp.factor(sp.together(h)))
            # 1.0*R1 -> R1
            res["h"] = h.xreplace({f: sp.Integer(int(f)) for f in h.atoms(sp.Float) if float(f) == int(f)})
        except Exception as e:
            res["e"] = e
    th = threading.Thread(target=calc, daemon=True)
    th.start()
    th.join(segundos)
    if "h" not in res:
        return None
    return res["h"], simbolos


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    import analisis
    ruta = sys.argv[1]
    prog, ses = analisis.sesion_de_uhin(ruta) if ruta.lower().endswith(".uhin") else (None, analisis.Sesion(ruta))
    pares = []
    if len(sys.argv) > 2:
        pares.append((sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None))
    elif prog is not None:
        for d in prog.tests:
            if d["tipo"] in ("ganancia", "fase"):
                a, b = d["objetivo"].split("/")
                if (a, b) not in pares:
                    pares.append((a, b))
    if not pares:
        print("di la salida (y la entrada): python ecuacion.py circuito.uhin SAL ENT")
        return 1
    for sal, ent in pares:
        t = transferencia(ses.texto, sal, ent)
        sim_ = simbolica(ses.texto, sal, ent)
        if sim_ is not None:
            t.simbolica = sim_[0]
        for l in t.resumen():
            print(l)
        fs = [d["f"] for d in (prog.tests if prog else []) if d.get("f") and d["objetivo"] == "%s/%s" % (sal, ent)]
        if fs:
            for l in t.resumen_banda(min(fs) / 100.0, max(fs) * 100.0):
                print(l)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
