# -*- coding: utf-8 -*-
"""
motor.py - Simulador de circuitos propio de UHIN (sin Multisim).

    python motor.py circuito.cir op
    python motor.py circuito.cir tran 100u 2n [--nodos SAL,B]
    python motor.py circuito.cir ac 1k 100M [--puntos 20]

Lee un netlist SPICE (el de `netlista.py`, o el `listing` de Multisim) y lo resuelve con el
metodo de SPICE: analisis nodal modificado y Newton-Raphson con limitacion de juntura; el
transitorio integra con la regla trapezoidal (Euler hacia atras en el primer paso y tras
cada quiebre de una fuente de pulsos) y el AC se hace linealizando en el punto de operacion.

Formulacion: cada elemento aporta corrientes i(x) y cargas q(x) a i(x) + dq(x)/dt = u(t).
En DC se resuelve i(x) = u; en AC (G + jwC) X = U con G = di/dx y C = dq/dx; en el
transitorio se integra dq/dt. Las mismas G y C sirven para las ecuaciones (ecuacion.py).

Elementos: R C L K V I D Q J M E F G H (lineales, POLY y value={...}) W S X (subcircuitos con
parametros). Modelos: diodo SPICE, BJT de Gummel-Poon con cargas de juntura y de difusion,
JFET de Shichman-Hodges, MOSFET nivel 1, interruptores ISWITCH/VSWITCH (transicion suave) y
CSW/SW (con histeresis). Temperatura 27 C, la nominal de los modelos.

Indices: los nodos van de 0 en adelante, la masa es -1 y las corrientes de rama -2, -3...
(cuentan desde el final); todas las matrices tienen una fila extra al final para la masa,
que no se resuelve.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import itertools
import math
import re
import sys

import numpy as np
from scipy.linalg.lapack import dgesv as _dgesv

VT = 1.380649e-23 * 300.15 / 1.602176634e-19      # tension termica a 27 C
GMIN = 1e-12
GSHUNT = 1e-12      # conductancia de cada nodo a masa en el transitorio (rshunt = 1e12)
DV_MAX = 5.0        # salto maximo de un nodo en un paso del transitorio (si no, el paso se achica)
RELTOL, VNTOL, ABSTOL = 1e-3, 1e-6, 1e-12
EPS_OX = 3.9 * 8.854187817e-12
TIERRA = -1


class ErrorMotor(Exception):
    pass


# ---------------------------------------------------------------- numeros y expresiones

_ESCALA = (("meg", 1e6), ("mil", 25.4e-6), ("t", 1e12), ("g", 1e9), ("k", 1e3), ("m", 1e-3), ("u", 1e-6),
           ("µ", 1e-6), ("n", 1e-9), ("p", 1e-12), ("f", 1e-15))
_NUM = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)([a-zA-Zµ]*)\s*$")


def valor(s, params=None):
    """'10Gohm' -> 1e10, '750mV' -> 0.75, '1e-011' -> 1e-11, '{Ron}' -> params['ron']."""
    s = str(s).strip()
    if s.startswith("{") and s.endswith("}"):
        return float(evaluar(s[1:-1], params or {}))
    m = _NUM.match(s)
    if not m:
        if params and s.lower() in params:
            return float(params[s.lower()])
        raise ErrorMotor("no es un numero: %r" % s)
    v = float(m.group(1))
    suf = m.group(2).lower()
    for k, f in _ESCALA:
        if suf.startswith(k):
            return v * f
    return v


_FUNCS = {"abs": abs, "sqrt": math.sqrt, "exp": math.exp, "log": math.log, "ln": math.log, "log10": math.log10,
          "sin": math.sin, "cos": math.cos, "tan": math.tan, "atan": math.atan, "tanh": math.tanh,
          "min": min, "max": max, "pow": pow, "pi": math.pi,
          "limit": lambda x, a, b: min(max(x, min(a, b)), max(a, b))}


def evaluar(expr, params):
    """Expresion de un netlist ({0.146}, {Ron}, value={...}) con los parametros dados."""
    e = expr.replace("^", "**").lower()
    e = re.sub(r"(?<![\w.])(\d+\.?\d*(?:e[+-]?\d+)?)(meg|[tgkmunpf])(?![\w(])", lambda m: repr(valor(m.group(0))), e)
    entorno = dict(_FUNCS)
    entorno.update({k.lower(): v for k, v in params.items()})
    return eval(e, {"__builtins__": {}}, entorno)


# ---------------------------------------------------------------- lectura del netlist

class Modelo(object):
    def __init__(self, nombre, tipo, p):
        self.nombre, self.tipo, self.p = nombre.lower(), tipo.lower(), p


class Subcircuito(object):
    def __init__(self, nombre, nodos, params):
        self.nombre, self.nodos, self.params = nombre.lower(), nodos, params
        self.lineas = []
        self.modelos = {}
        self.subs = {}


def _pares(texto, params=None):
    """'IS=1e-14 BF=100 ...' (con o sin espacios alrededor de =) -> {is: 1e-14, ...}."""
    out = {}
    t = texto.replace(",", " ").replace("(", " ").replace(")", " ")
    for m in re.finditer(r"([A-Za-z_]\w*)\s*=\s*(\{[^}]*\}|[^\s=]+)", t):
        try:
            out[m.group(1).lower()] = valor(m.group(2), params)
        except Exception:
            out[m.group(1).lower()] = m.group(2)
    return out


def _lineas(texto):
    out = []
    for i, l in enumerate(texto.replace("\r\n", "\n").split("\n")):
        if i == 0:
            continue                       # titulo
        s = l.strip()
        if not s or s.startswith("*"):
            continue
        if s.startswith("+"):
            if out:
                out[-1] = out[-1] + " " + s[1:]
            continue
        out.append(s)
    return out


def leer(texto):
    """Texto SPICE -> Subcircuito raiz (con sus .MODEL y .SUBCKT)."""
    raiz = Subcircuito("__raiz__", [], {})
    pila = [raiz]
    for s in _lineas(texto):
        low = s.lower()
        if low.startswith(".subckt"):
            partes = s.split()
            resto = " ".join(partes[2:])
            params = {}
            m = re.search(r"(?i)\bparams?\s*:\s*(.*)$", resto)
            if m:
                params = _pares(m.group(1))
                resto = resto[:m.start()]
            sub = Subcircuito(partes[1], [n.lower() for n in resto.split()], params)
            pila[-1].subs[sub.nombre] = sub
            pila.append(sub)
        elif low.startswith(".ends"):
            if len(pila) > 1:
                pila.pop()
        elif low.startswith(".model"):
            m = re.match(r"(?is)\.model\s+(\S+)\s+([A-Za-z_]+)\s*(.*)$", s)
            if m:
                pila[-1].modelos[m.group(1).lower()] = Modelo(m.group(1), m.group(2), _pares(m.group(3)))
        elif low.startswith(".end"):
            break
        elif low.startswith("."):
            continue
        else:
            pila[-1].lineas.append(s)
    return raiz


# ---------------------------------------------------------------- aplanado

class Elemento(object):
    """Elemento ya aplanado: nombre global, letra, nodos globales, la linea y su contexto."""

    def __init__(self, nombre, letra, nodos, tokens, linea, modelo, params, mapnodo, mapelem):
        self.nombre, self.letra, self.nodos = nombre, letra, nodos
        self.tokens, self.linea = tokens, linea
        self.modelo, self.params = modelo, params
        self.mapnodo, self.mapelem = mapnodo, mapelem


_NNODOS = {"r": 2, "c": 2, "l": 2, "v": 2, "i": 2, "d": 2, "q": 3, "j": 3, "m": 4, "e": 2, "f": 2, "g": 2,
           "h": 2, "w": 2, "s": 4, "k": 0}


def aplanar(raiz):
    """Expande los subcircuitos -> lista de Elemento (modelos ya resueltos con su alcance)."""
    out = []

    def buscar(nombre, alcance, que):
        for sc in reversed(alcance):
            d = sc.modelos if que == "m" else sc.subs
            if nombre in d:
                return d[nombre]
        return None

    def instancia(sc, prefijo, mapa_nodos, params, alcance):
        alcance = alcance + [sc]
        mapelem = {s.split()[0].lower(): prefijo + s.split()[0].lower() for s in sc.lineas}

        def nodo(n):
            n = n.lower()
            if n in ("0", "gnd"):
                return "0"
            return mapa_nodos.get(n, prefijo + n)

        for s in sc.lineas:
            tok = s.split()
            nombre = tok[0].lower()
            letra = nombre[0]
            if letra == "x":
                m = re.search(r"(?i)\bparams?\s*:\s*(.*)$", s)
                partes = (s[:m.start()] if m else s).split()
                sub = buscar(partes[-1].lower(), alcance, "s")
                if sub is None:
                    raise ErrorMotor("no encuentro el subcircuito %s (de %s)" % (partes[-1], tok[0]))
                actuales = [nodo(n) for n in partes[1:-1]]
                if len(actuales) != len(sub.nodos):
                    raise ErrorMotor("%s: %d nodos, el subcircuito %s pide %d" % (
                        tok[0], len(actuales), sub.nombre, len(sub.nodos)))
                p2 = dict(sub.params)
                if m:
                    p2.update(_pares(m.group(1), params))
                instancia(sub, prefijo + nombre + ".", dict(zip(sub.nodos, actuales)), p2, alcance)
                continue
            n = _NNODOS.get(letra)
            if n is None:
                raise ErrorMotor("elemento no soportado: %s" % s)
            if letra in "eg" and not re.search(r"(?i)\bpoly\s*\(|value\s*=", s):
                n = 4
            if letra == "q" and len(tok) > 5 and buscar(tok[4].lower(), alcance, "m") is None \
                    and buscar(tok[5].lower(), alcance, "m") is not None:
                n = 4                     # transistor con nodo de sustrato
            nodos = [nodo(x) for x in tok[1:1 + n]]
            resto = tok[1 + n:]
            modelo = None
            if letra in "dqjmws" and resto:
                k = 1 if letra == "w" else 0
                if len(resto) > k:
                    modelo = buscar(resto[k].lower(), alcance, "m")
            out.append(Elemento(prefijo + nombre, letra, nodos, resto, s, modelo, params, nodo, mapelem))

    instancia(raiz, "", {}, {}, [])
    return out


# ---------------------------------------------------------------- funciones de dispositivos

def _pnjlim(vnew, vold, vt, vcrit):
    if vnew > vcrit and abs(vnew - vold) > 2 * vt:
        if vold > 0:
            arg = 1 + (vnew - vold) / vt
            vnew = vold + vt * math.log(arg) if arg > 0 else vcrit
        else:
            vnew = vt * math.log(vnew / vt) if vnew > 0 else vcrit
        return vnew, True
    return vnew, False


def _fetlim(vnew, vold, vto):
    """Limitacion de los FET: no mas de 0.5 V por iteracion lejos del umbral."""
    d = vnew - vold
    if abs(d) > 0.5 and abs(vnew - vto) > 0.5:
        return vold + (0.5 if d > 0 else -0.5), True
    return vnew, False


def _exp(x):
    return math.exp(min(x, 80.0))


def _diodo(v, isat, n, gmin=GMIN, bv=None, ibv=1e-3):
    """Corriente y conductancia de una juntura (con ruptura si hay BV)."""
    nvt = n * VT
    if v >= -5 * nvt:
        e = _exp(v / nvt)
        i = isat * (e - 1) + gmin * v
        g = isat * e / nvt + gmin
    else:
        i = -isat + gmin * v
        g = gmin
    if bv and bv > 0 and v < -bv + 50 * nvt:
        e = _exp(-(bv + v) / nvt)
        i -= ibv * e
        g += ibv * e / nvt
    return i, g


def _deplecion(v, cj, vj, m, fc):
    """(carga, capacidad) de una juntura con la extension lineal de SPICE sobre FC*VJ."""
    if cj == 0:
        return 0.0, 0.0
    if v < fc * vj:
        a = 1 - v / vj
        if abs(1 - m) < 1e-9:
            return -cj * vj * math.log(a), cj / a
        return cj * vj * (1 - a ** (1 - m)) / (1 - m), cj * a ** (-m)
    f1 = vj * (1 - (1 - fc) ** (1 - m)) / (1 - m) if abs(1 - m) > 1e-9 else -vj * math.log(1 - fc)
    f2 = (1 - fc) ** (1 + m)
    f3 = 1 - fc * (1 + m)
    x0 = fc * vj
    q = cj * f1 + cj / f2 * (f3 * (v - x0) + m / (2 * vj) * (v * v - x0 * x0))
    return q, cj / f2 * (f3 + m * v / vj)


def _r_suave(x, xon, xoff, ron, roff):
    """Resistencia de un interruptor que pasa de roff a ron entre xoff y xon (log-cubica)."""
    ron = min(max(ron, 1e-6), 1e12)
    roff = min(max(roff, 1e-6), 1e12)
    if xon == xoff:
        return ron if x >= xon else roff
    s = (x - xoff) / (xon - xoff)
    if s <= 0:
        return roff
    if s >= 1:
        return ron
    lm = math.log(math.sqrt(ron * roff))
    lr = math.log(ron / roff)
    u = 2 * s - 1
    return math.exp(lm + lr * (0.75 * u - 0.25 * u ** 3))


def _g(M, a, b, g):
    M[a, a] += g
    M[b, b] += g
    M[a, b] -= g
    M[b, a] -= g


def _derivada(y, t):
    if len(t) < 2:
        return np.zeros_like(y)
    return np.gradient(y, t)


# ---------------------------------------------------------------- dispositivos

class Dispositivo(object):
    no_lineal = False

    def __init__(self, el, sim):
        self.el, self.nombre, self.sim = el, el.nombre, sim

    def lineal(self, G, C):
        pass

    def fuente(self, u, t, escala=1.0):
        pass

    def ac(self, u):
        pass

    def quiebres(self, tstop):
        return []

    def corrientes(self, X, t):
        return []


class DosTerminales(Dispositivo):
    def __init__(self, el, sim):
        Dispositivo.__init__(self, el, sim)
        self.a, self.b = sim.nodo(el.nodos[0]), sim.nodo(el.nodos[1])

    def _i(self, X, t):
        raise NotImplementedError

    def corrientes(self, X, t):
        i = self._i(X, t)
        return [(self.a, i), (self.b, -i)]


class Resistencia(DosTerminales):
    def __init__(self, el, sim):
        DosTerminales.__init__(self, el, sim)
        self.r = valor(el.tokens[0], el.params) if el.tokens else 0.0
        if self.r == 0:
            self.r = 1e-9

    def lineal(self, G, C):
        _g(G, self.a, self.b, 1.0 / self.r)

    def _i(self, X, t):
        return (X[:, self.a] - X[:, self.b]) / self.r


class Capacitor(DosTerminales):
    def __init__(self, el, sim):
        DosTerminales.__init__(self, el, sim)
        self.c = valor(el.tokens[0], el.params)

    def lineal(self, G, C):
        _g(C, self.a, self.b, self.c)

    def _i(self, X, t):
        return self.c * _derivada(X[:, self.a] - X[:, self.b], t)


class Inductor(DosTerminales):
    def __init__(self, el, sim):
        DosTerminales.__init__(self, el, sim)
        self.l = valor(el.tokens[0], el.params)
        self.k = sim.rama(el.nombre)

    def lineal(self, G, C):
        a, b, k = self.a, self.b, self.k
        G[a, k] += 1
        G[b, k] -= 1
        G[k, a] += 1
        G[k, b] -= 1
        C[k, k] -= self.l

    def _i(self, X, t):
        return X[:, self.k]


class Acople(Dispositivo):
    def __init__(self, el, sim):
        Dispositivo.__init__(self, el, sim)
        tok = el.linea.split()
        self.l1 = el.mapelem.get(tok[1].lower(), tok[1].lower())
        self.l2 = el.mapelem.get(tok[2].lower(), tok[2].lower())
        self.k = valor(tok[3], el.params)

    def lineal(self, G, C):
        d1, d2 = self.sim.disp[self.l1], self.sim.disp[self.l2]
        m = self.k * math.sqrt(d1.l * d2.l)
        C[d1.k, d2.k] -= m
        C[d2.k, d1.k] -= m


class Onda(object):
    """Forma de onda de una fuente independiente (dc, ac, sin, pulse, exp, pwl)."""

    def __init__(self, tokens, params):
        self.dc, self.acm, self.acf = 0.0, 0.0, 0.0
        self.tipo, self.args = None, []
        texto = re.sub(r"(?i)distof[12]\s+\S+\s+\S+", " ", " ".join(tokens))
        m = re.search(r"(?i)\b(sin|pulse|exp|pwl)\s*\(([^)]*)\)", texto)
        if m:
            self.tipo = m.group(1).lower()
            self.args = [valor(x, params) for x in m.group(2).replace(",", " ").split()]
            texto = texto[:m.start()] + " " + texto[m.end():]
        tk = texto.split()
        dc_dado = False
        i = 0
        while i < len(tk):
            w = tk[i].lower()
            if w == "dc" and i + 1 < len(tk):
                self.dc = valor(tk[i + 1], params)
                dc_dado = True
                i += 2
            elif w == "ac":
                vals = []
                j = i + 1
                while j < len(tk) and len(vals) < 2:
                    try:
                        vals.append(valor(tk[j], params))
                        j += 1
                    except ErrorMotor:
                        break
                self.acm = vals[0] if vals else 1.0
                self.acf = vals[1] if len(vals) > 1 else 0.0
                i = j
            else:
                try:
                    self.dc = valor(tk[i], params)
                    dc_dado = True
                except ErrorMotor:
                    pass
                i += 1
        if self.tipo in ("sin", "pulse", "exp", "pwl") and not dc_dado:
            self.dc = self.args[1] if self.tipo == "pwl" and len(self.args) > 1 else (self.args[0] if self.args else 0.0)

    def __call__(self, t, paso=1e-9):
        if t is None or self.tipo is None:
            return self.dc
        a = self.args + [0.0] * 8
        if self.tipo == "sin":
            vo, va, f, td, th, fase = a[:6]
            if t < td:
                return vo + va * math.sin(math.radians(fase))
            return vo + va * math.exp(-(t - td) * th) * math.sin(2 * math.pi * f * (t - td) + math.radians(fase))
        if self.tipo == "pulse":
            v1, v2, td, tr, tf, pw, per = a[:7]
            tr, tf = tr or paso, tf or paso
            if t < td:
                return v1
            tt = (t - td) % per if per > 0 else t - td
            if tt < tr:
                return v1 + (v2 - v1) * tt / tr
            if tt < tr + pw:
                return v2
            if tt < tr + pw + tf:
                return v2 + (v1 - v2) * (tt - tr - pw) / tf
            return v1
        if self.tipo == "exp":
            v1, v2, td1, tau1, td2, tau2 = a[:6]
            tau1, tau2 = tau1 or paso, tau2 or paso
            if t < td1:
                return v1
            v = v1 + (v2 - v1) * (1 - math.exp(-(t - td1) / tau1))
            if t >= td2:
                v += (v1 - v2) * (1 - math.exp(-(t - td2) / tau2))
            return v
        if self.tipo == "pwl":
            return float(np.interp(t, self.args[0::2], self.args[1::2]))
        return self.dc

    def quiebres(self, tstop, paso):
        if self.tipo == "pwl":
            return [x for x in self.args[0::2] if 0 < x < tstop]
        if self.tipo != "pulse":
            return []
        v1, v2, td, tr, tf, pw, per = (self.args + [0.0] * 8)[:7]
        tr, tf = tr or paso, tf or paso
        per = per if per > 0 else tstop + 1
        out, base = [], td
        while base < tstop and len(out) < 400000:
            out += [base, base + tr, base + tr + pw, base + tr + pw + tf]
            base += per
        return [x for x in out if 0 < x < tstop]


def _fasor(m, f):
    return m * complex(math.cos(math.radians(f)), math.sin(math.radians(f)))


class FuenteV(DosTerminales):
    def __init__(self, el, sim):
        DosTerminales.__init__(self, el, sim)
        self.k = sim.rama(el.nombre)
        self.onda = Onda(el.tokens, el.params)

    def lineal(self, G, C):
        a, b, k = self.a, self.b, self.k
        G[a, k] += 1
        G[b, k] -= 1
        G[k, a] += 1
        G[k, b] -= 1

    def fuente(self, u, t, escala=1.0):
        u[self.k] += escala * self.onda(t, self.sim.paso)

    def ac(self, u):
        u[self.k] += _fasor(self.onda.acm, self.onda.acf)

    def quiebres(self, tstop):
        return self.onda.quiebres(tstop, self.sim.paso)

    def _i(self, X, t):
        return X[:, self.k]


class FuenteI(DosTerminales):
    def __init__(self, el, sim):
        DosTerminales.__init__(self, el, sim)
        self.onda = Onda(el.tokens, el.params)

    def fuente(self, u, t, escala=1.0):
        v = escala * self.onda(t, self.sim.paso)
        u[self.a] -= v
        u[self.b] += v

    def ac(self, u):
        v = _fasor(self.onda.acm, self.onda.acf)
        u[self.a] -= v
        u[self.b] += v

    def quiebres(self, tstop):
        return self.onda.quiebres(tstop, self.sim.paso)

    def _i(self, X, t):
        if len(t) > 1:
            return np.array([self.onda(tt, self.sim.paso) for tt in t])
        return np.full(len(X), self.onda(None))


# ---- controladas

def _poly(coef, xs):
    """Valor y derivadas de un POLY de SPICE (constante, lineales, cuadraticos, ...)."""
    n = len(xs)
    val, der = 0.0, [0.0] * n
    k, grado = 0, 0
    while k < len(coef):
        for comb in itertools.combinations_with_replacement(range(n), grado):
            if k >= len(coef):
                break
            c = coef[k]
            k += 1
            if c == 0:
                continue
            term = c
            for i in comb:
                term *= xs[i]
            val += term
            for j in set(comb):
                d = c * comb.count(j) * xs[j] ** (comb.count(j) - 1)
                for i in comb:
                    if i != j:
                        d *= xs[i]
                der[j] += d
        grado += 1
        if grado > 6:
            break
    return val, der


class Controlada(DosTerminales):
    """E, F, G, H: lineales, POLY o value={...} (V(a,b), V(a), I(Vx))."""

    def __init__(self, el, sim):
        DosTerminales.__init__(self, el, sim)
        self.tipo = el.letra
        self.k = sim.rama(el.nombre) if self.tipo in "eh" else None
        mv = re.search(r"(?i)value\s*=\s*\{(.*)\}", el.linea)
        self.expr = None
        if mv:
            self.expr = mv.group(1)
            self.no_lineal = True
            self._preparar_expr(el)
            return
        t = re.sub(r"[(),]", " ", el.linea).split()[3:]
        if t and t[0].lower() == "poly":
            k = int(float(t[1]))
            t = t[2:]
            if self.tipo in "eg":
                self.ctl = [("v", sim.nodo(el.mapnodo(t[2 * i])), sim.nodo(el.mapnodo(t[2 * i + 1]))) for i in range(k)]
                self.coef = [valor(x, el.params) for x in t[2 * k:]]
            else:
                self.ctl = [("i", sim.rama_de(el.mapelem.get(t[i].lower(), t[i].lower())), None) for i in range(k)]
                self.coef = [valor(x, el.params) for x in t[k:]]
            # lineal si solo tiene terminos de primer grado sin constante
            self.no_lineal = len(self.coef) > 1 + len(self.ctl) or (self.coef and self.coef[0] != 0)
        else:
            if self.tipo in "eg":
                self.ctl = [("v", sim.nodo(el.nodos[2]), sim.nodo(el.nodos[3]))]
                self.coef = [0.0, valor(el.tokens[0], el.params)]
            else:
                self.ctl = [("i", sim.rama_de(el.mapelem.get(t[0].lower(), t[0].lower())), None)]
                self.coef = [0.0, valor(t[1], el.params)]
            self.no_lineal = False

    def _preparar_expr(self, el):
        refs = []

        def rep_v(m):
            args = [x.strip() for x in m.group(1).split(",")]
            a = self.sim.nodo(el.mapnodo(args[0]))
            b = self.sim.nodo(el.mapnodo(args[1])) if len(args) > 1 else TIERRA
            refs.append(("v", a, b))
            return "_x%d" % (len(refs) - 1)

        def rep_i(m):
            n = m.group(1).strip().lower()
            refs.append(("i", self.sim.rama_de(el.mapelem.get(n, n)), None))
            return "_x%d" % (len(refs) - 1)
        e = re.sub(r"(?i)\bv\(([^)]*)\)", rep_v, self.expr)
        e = re.sub(r"(?i)\bi\(([^)]*)\)", rep_i, e)
        self.ctl = refs
        self.expr_py = e
        self.params = el.params

    def _x(self, x):
        return [x[a] - x[b] if kind == "v" else x[a] for kind, a, b in self.ctl]

    def _funcion(self, x):
        xs = self._x(x)
        if self.expr is None:
            f, der = _poly(self.coef, xs)
            return f, der, xs
        env = {"_x%d" % i: v for i, v in enumerate(xs)}
        env.update({k.lower(): v for k, v in self.params.items()})
        f = float(evaluar(self.expr_py, env))
        der = []
        for i in range(len(xs)):
            h = 1e-6 * max(1.0, abs(xs[i]))
            env2 = dict(env)
            env2["_x%d" % i] = xs[i] + h
            der.append((float(evaluar(self.expr_py, env2)) - f) / h)
        return f, der, xs

    def _estampar_ctl(self, M, fila_a, fila_b, coefs):
        """M[fila] += coef * d(control)/dx para cada control."""
        for (kind, p, q), c in zip(self.ctl, coefs):
            if c == 0:
                continue
            for fila, s in ((fila_a, 1.0), (fila_b, -1.0)):
                if fila is None:
                    continue
                M[fila, p] += s * c
                if kind == "v":
                    M[fila, q] -= s * c

    def lineal(self, G, C):
        a, b, k = self.a, self.b, self.k
        if k is not None:
            G[a, k] += 1
            G[b, k] -= 1
            G[k, a] += 1
            G[k, b] -= 1
        if self.no_lineal:
            return
        gains = self.coef[1:1 + len(self.ctl)]
        if k is not None:
            self._estampar_ctl(G, k, None, [-g for g in gains])
        else:
            self._estampar_ctl(G, a, b, gains)

    def cargar(self, x, J, rhs, Cm, qeq, a_int):
        f, der, xs = self._funcion(x)
        eq = f - sum(d * v for d, v in zip(der, xs))
        if self.k is not None:
            self._estampar_ctl(J, self.k, None, [-d for d in der])
            rhs[self.k] += eq
        else:
            self._estampar_ctl(J, self.a, self.b, der)
            rhs[self.a] -= eq
            rhs[self.b] += eq
        return False

    def _i(self, X, t):
        if self.k is not None:
            return X[:, self.k]
        if not self.no_lineal:
            gains = self.coef[1:1 + len(self.ctl)]
            return sum(g * (X[:, p] - X[:, q] if kind == "v" else X[:, p]) for (kind, p, q), g in zip(self.ctl, gains))
        return np.array([self._funcion(xr)[0] for xr in X])


# ---- interruptores

class Interruptor(DosTerminales):
    no_lineal = True

    def __init__(self, el, sim):
        DosTerminales.__init__(self, el, sim)
        m = el.modelo
        if m is None:
            raise ErrorMotor("%s: no encuentro su modelo" % el.nombre)
        p = {k: (valor(v, el.params) if isinstance(v, str) else v) for k, v in m.p.items()}
        self.tipo_m = m.tipo
        if el.letra == "w":
            n = el.tokens[0].lower()
            self.ctl = ("i", sim.rama_de(el.mapelem.get(n, n)), None)
        else:
            self.ctl = ("v", sim.nodo(el.nodos[2]), sim.nodo(el.nodos[3]))
        self.histeresis = None
        if m.tipo == "csw":
            it, ih = p.get("it", 0.0), p.get("ih", 0.0)
            self.histeresis = (it + ih, it - ih)
        elif m.tipo == "sw":
            vt, vh = p.get("vt", 0.0), p.get("vh", 0.0)
            self.histeresis = (vt + vh, vt - vh)
        elif m.tipo == "iswitch":
            self.xon, self.xoff = p.get("ion", 1e-3), p.get("ioff", 0.0)
        else:                              # vswitch
            self.xon, self.xoff = p.get("von", 1.0), p.get("voff", 0.0)
        self.ron, self.roff = p.get("ron", 1.0), p.get("roff", 1e12)
        self.estado = False

    def control(self, x):
        kind, p, q = self.ctl
        return x[p] - x[q] if kind == "v" else x[p]

    def resistencia(self, x):
        if self.histeresis is not None:
            r = self.ron if self.estado else self.roff
            return min(max(r, 1e-6), 1e12), 0.0
        c = self.control(x)
        r = _r_suave(c, self.xon, self.xoff, self.ron, self.roff)
        h = 1e-6 * max(abs(self.xon - self.xoff), 1e-9)
        r2 = _r_suave(c + h, self.xon, self.xoff, self.ron, self.roff)
        return r, (1.0 / r2 - 1.0 / r) / h

    def en_transicion(self, x):
        """Interruptor suave (vswitch/iswitch) a medio camino entre roff y ron: ahi la resistencia
        cambia decadas en milivoltios y la regla trapezoidal oscila (y en un lazo regenerativo,
        como el Schmitt del CD40106, la oscilacion crece): el transitorio usa Euler implicito."""
        if self.histeresis is not None or self.xon == self.xoff:
            return False
        s = (self.control(x) - self.xoff) / (self.xon - self.xoff)
        return 0.0 < s < 1.0

    def aceptar(self, x):
        """Histeresis: actualiza la posicion con un punto ya aceptado; True si cambio."""
        if self.histeresis is None:
            return False
        c = self.control(x)
        alto, bajo = self.histeresis
        antes = self.estado
        if c > alto:
            self.estado = True
        elif c < bajo:
            self.estado = False
        return self.estado != antes

    def cargar(self, x, J, rhs, Cm, qeq, a_int):
        r, dg = self.resistencia(x)
        a, b = self.a, self.b
        _g(J, a, b, 1.0 / r)
        if dg:
            v = x[a] - x[b]
            kind, p, q = self.ctl
            c = self.control(x)
            for nodo, s in ((a, 1.0), (b, -1.0)):
                J[nodo, p] += s * dg * v
                if kind == "v":
                    J[nodo, q] -= s * dg * v
                rhs[nodo] += s * dg * v * c
        return False

    def _i(self, X, t):
        return np.array([(xr[self.a] - xr[self.b]) / self.resistencia(xr)[0] for xr in X])


# ---- semiconductores

class Diodo(Dispositivo):
    no_lineal = True

    def __init__(self, el, sim):
        Dispositivo.__init__(self, el, sim)
        p = el.modelo.p if el.modelo else {}
        area = 1.0
        if len(el.tokens) > 1:
            try:
                area = valor(el.tokens[1], el.params)
            except ErrorMotor:
                area = 1.0
        self.isat = p.get("is", 1e-14) * area
        self.n = p.get("n", 1.0)
        self.rs = p.get("rs", 0.0) / area
        self.cjo = p.get("cjo", p.get("cj0", 0.0)) * area
        self.vj, self.mj, self.fc = p.get("vj", 1.0), p.get("m", 0.5), p.get("fc", 0.5)
        self.tt = p.get("tt", 0.0)
        self.bv, self.ibv = p.get("bv", None), p.get("ibv", 1e-3)
        self.a, self.k = sim.nodo(el.nodos[0]), sim.nodo(el.nodos[1])
        self.ai = sim.nodo(el.nombre + "#a") if self.rs > 0 else self.a
        self.vcrit = self.n * VT * math.log(self.n * VT / (math.sqrt(2) * self.isat))
        self.vold = 0.0

    def lineal(self, G, C):
        if self.rs > 0:
            _g(G, self.a, self.ai, 1.0 / self.rs)

    def evaluar(self, v):
        i, g = _diodo(v, self.isat, self.n, GMIN, self.bv, self.ibv)
        q, c = _deplecion(v, self.cjo, self.vj, self.mj, self.fc)
        return i, g, q + self.tt * i, c + self.tt * g

    def cargar(self, x, J, rhs, Cm, qeq, a_int):
        v = x[self.ai] - x[self.k]
        v, lim = _pnjlim(v, self.vold, self.n * VT, self.vcrit)
        self.vold = v
        i, g, q, c = self.evaluar(v)
        a, k = self.ai, self.k
        _g(J, a, k, g)
        ieq = i - g * v
        rhs[a] -= ieq
        rhs[k] += ieq
        if Cm is not None:
            _g(Cm, a, k, c)
            qe = q - c * v
            qeq[a] += qe
            qeq[k] -= qe
        return lim

    def cargas(self, x):
        q = self.evaluar(x[self.ai] - x[self.k])[2]
        return [(self.ai, q), (self.k, -q)]

    def corrientes(self, X, t):
        r = [self.evaluar(v) for v in X[:, self.ai] - X[:, self.k]]
        i = np.array([z[0] for z in r]) + _derivada(np.array([z[2] for z in r]), t)
        return [(self.a, i), (self.k, -i)]


class BJT(Dispositivo):
    """Gummel-Poon de SPICE (sin efectos de temperatura ni fase en exceso)."""
    no_lineal = True

    def __init__(self, el, sim):
        Dispositivo.__init__(self, el, sim)
        m = el.modelo
        if m is None:
            raise ErrorMotor("%s: no encuentro su modelo" % el.nombre)
        p = m.p
        inf = float("inf")

        def g(k, d, *al):
            for x in (k,) + al:
                if x in p and not isinstance(p[x], str):
                    return p[x]
            return d
        self.pol = -1.0 if m.tipo == "pnp" else 1.0
        self.IS = g("is", 1e-16)
        self.BF, self.NF = g("bf", 100.0), g("nf", 1.0)
        self.VAF, self.IKF = g("vaf", inf, "va"), g("ikf", inf, "ik")
        self.ISE, self.NE = g("ise", 0.0), g("ne", 1.5)
        self.BR, self.NR = g("br", 1.0), g("nr", 1.0)
        self.VAR, self.IKR = g("var", inf, "vb"), g("ikr", inf)
        self.ISC, self.NC = g("isc", 0.0), g("nc", 2.0)
        self.RB = g("rb", 0.0)
        self.RBM, self.IRB = g("rbm", self.RB), g("irb", 0.0)
        self.RE, self.RC = g("re", 0.0), g("rc", 0.0)
        self.CJE, self.VJE, self.MJE = g("cje", 0.0), g("vje", 0.75, "pe"), g("mje", 0.33, "me")
        self.TF, self.XTF, self.VTF, self.ITF = g("tf", 0.0), g("xtf", 0.0), g("vtf", inf), g("itf", 0.0)
        self.CJC, self.VJC, self.MJC = g("cjc", 0.0), g("vjc", 0.75, "pc"), g("mjc", 0.33, "mc")
        self.XCJC, self.TR, self.FC = g("xcjc", 1.0), g("tr", 0.0), g("fc", 0.5)
        for k in ("VAF", "IKF", "VAR", "IKR", "VTF"):
            if getattr(self, k) == 0:
                setattr(self, k, inf)
        self.c, self.b, self.e = (sim.nodo(n) for n in el.nodos[:3])
        self.ci = sim.nodo(el.nombre + "#c") if self.RC > 0 else self.c
        self.bi = sim.nodo(el.nombre + "#b") if self.RB > 0 else self.b
        self.ei = sim.nodo(el.nombre + "#e") if self.RE > 0 else self.e
        self.rb_fija = self.RB > 0 and self.RBM == self.RB and self.IRB == 0
        self.vcrit = self.NF * VT * math.log(self.NF * VT / (math.sqrt(2) * self.IS))
        self.vbe_old = self.vbc_old = 0.0

    def lineal(self, G, C):
        if self.RC > 0:
            _g(G, self.c, self.ci, 1.0 / self.RC)
        if self.RE > 0:
            _g(G, self.e, self.ei, 1.0 / self.RE)
        if self.rb_fija:
            _g(G, self.b, self.bi, 1.0 / self.RB)

    def modelo(self, vbe, vbc):
        """Ic, Ib (sentido NPN), sus derivadas (d/dvbe, d/dvbc) y las cargas qbe, qbc internas."""
        ibe1, gbe1 = _diodo(vbe, self.IS, self.NF, GMIN)
        ibc1, gbc1 = _diodo(vbc, self.IS, self.NR, GMIN)
        ibe2, gbe2 = _diodo(vbe, self.ISE, self.NE, 0.0) if self.ISE > 0 else (0.0, 0.0)
        ibc2, gbc2 = _diodo(vbc, self.ISC, self.NC, 0.0) if self.ISC > 0 else (0.0, 0.0)
        ivaf = 0.0 if math.isinf(self.VAF) else 1.0 / self.VAF
        ivar = 0.0 if math.isinf(self.VAR) else 1.0 / self.VAR
        iikf = 0.0 if math.isinf(self.IKF) else 1.0 / self.IKF
        iikr = 0.0 if math.isinf(self.IKR) else 1.0 / self.IKR
        q1 = 1.0 / max(1 - vbc * ivaf - vbe * ivar, 1e-3)
        dq1e, dq1c = q1 * q1 * ivar, q1 * q1 * ivaf
        q2 = ibe1 * iikf + ibc1 * iikr
        sq = math.sqrt(1 + 4 * q2) if q2 > -0.24 else 0.2
        qb = q1 * (1 + sq) / 2
        dqbe = dq1e * (1 + sq) / 2 + q1 * gbe1 * iikf / sq
        dqbc = dq1c * (1 + sq) / 2 + q1 * gbc1 * iikr / sq
        icc = (ibe1 - ibc1) / qb
        dicce = (gbe1 - icc * dqbe) / qb
        diccc = (-gbc1 - icc * dqbc) / qb
        ic = icc - ibc1 / self.BR - ibc2
        ib = ibe1 / self.BF + ibe2 + ibc1 / self.BR + ibc2
        dic = (dicce, diccc - gbc1 / self.BR - gbc2)
        dib = (gbe1 / self.BF + gbe2, gbc1 / self.BR + gbc2)
        qbe, cbe = _deplecion(vbe, self.CJE, self.VJE, self.MJE, self.FC)
        cbex = 0.0
        if self.TF > 0:
            if vbe > 0:
                argtf = arg2 = arg3 = 0.0
                ovtf = 0.0 if math.isinf(self.VTF) else 1.0 / (1.44 * self.VTF)
                if self.XTF != 0:
                    argtf = self.XTF
                    if ovtf:
                        argtf *= math.exp(vbc * ovtf)
                    arg2 = argtf
                    if self.ITF != 0:
                        tmp = ibe1 / (ibe1 + self.ITF)
                        argtf *= tmp * tmp
                        arg2 = argtf * (3 - tmp - tmp)
                    arg3 = ibe1 * argtf * ovtf
                cbe_d = ibe1 * (1 + argtf) / qb
                gbe_d = (gbe1 * (1 + arg2) - cbe_d * dqbe) / qb
                qbe += self.TF * cbe_d
                cbe += self.TF * gbe_d
                cbex = self.TF * (arg3 - cbe_d * dqbc) / qb
            else:
                qbe += self.TF * ibe1
                cbe += self.TF * gbe1
        qbcd, cbcd = _deplecion(vbc, self.CJC, self.VJC, self.MJC, self.FC)
        qbc = self.XCJC * qbcd + self.TR * ibc1
        cbc = self.XCJC * cbcd + self.TR * gbc1
        return ic, ib, dic, dib, qbe, cbe, cbex, qbc, cbc, qb

    def _qbx(self, vbx):
        if self.XCJC >= 1 or self.CJC == 0:
            return 0.0, 0.0
        q, c = _deplecion(vbx, self.CJC, self.VJC, self.MJC, self.FC)
        return (1 - self.XCJC) * q, (1 - self.XCJC) * c

    def cargar(self, x, J, rhs, Cm, qeq, a_int):
        P = self.pol
        c, b, e = self.ci, self.bi, self.ei
        vbe, l1 = _pnjlim(P * (x[b] - x[e]), self.vbe_old, self.NF * VT, self.vcrit)
        vbc, l2 = _pnjlim(P * (x[b] - x[c]), self.vbc_old, self.NR * VT, self.vcrit)
        self.vbe_old, self.vbc_old = vbe, vbc
        ic, ib, dic, dib, qbe, cbe, cbex, qbc, cbc, qb = self.modelo(vbe, vbc)
        if self.RB > 0 and not self.rb_fija:
            if self.IRB > 0:
                z1 = max(abs(ib) / self.IRB, 1e-9)
                z = (-1 + math.sqrt(1 + 14.59025 * z1)) / 2.4317 / math.sqrt(z1)
                tz = math.tan(z)
                rbb = self.RBM + 3 * (self.RB - self.RBM) * (tz - z) / (z * tz * tz)
            else:
                rbb = self.RBM + (self.RB - self.RBM) / qb
            _g(J, self.b, b, 1.0 / max(rbb, 1e-6))
        # corriente que entra por c y por b (y sale por e); d/dv_b = d/dvbe + d/dvbc,
        # d/dv_e = -d/dvbe, d/dv_c = -d/dvbc (la polaridad P se cancela)
        for nodo, I, d in ((c, ic, dic), (b, ib, dib)):
            for fila, s in ((nodo, 1.0), (e, -1.0)):
                J[fila, b] += s * (d[0] + d[1])
                J[fila, e] -= s * d[0]
                J[fila, c] -= s * d[1]
            ieq = P * (I - d[0] * vbe - d[1] * vbc)
            rhs[nodo] -= ieq
            rhs[e] += ieq
        if Cm is not None:
            # qbe entre b y e (depende de vbe y vbc); qbc entre b y c
            for n1, n2, q, ce, cc in ((b, e, qbe, cbe, cbex), (b, c, qbc, 0.0, cbc)):
                for fila, s in ((n1, 1.0), (n2, -1.0)):
                    Cm[fila, b] += s * (ce + cc)
                    Cm[fila, e] -= s * ce
                    Cm[fila, c] -= s * cc
                qe = P * (q - ce * vbe - cc * vbc)
                qeq[n1] += qe
                qeq[n2] -= qe
            # parte de CJC entre la base externa y el colector interno
            vbx = P * (x[self.b] - x[c])
            qx, cx = self._qbx(vbx)
            if cx:
                _g(Cm, self.b, c, cx)
                qe = P * (qx - cx * vbx)
                qeq[self.b] += qe
                qeq[c] -= qe
        return l1 or l2

    def cargas(self, x):
        P = self.pol
        c, b, e = self.ci, self.bi, self.ei
        r = self.modelo(P * (x[b] - x[e]), P * (x[b] - x[c]))
        qx = self._qbx(P * (x[self.b] - x[c]))[0]
        return [(b, P * r[4]), (e, -P * r[4]), (b, P * r[7]), (c, -P * r[7]), (self.b, P * qx), (c, -P * qx)]

    def corrientes(self, X, t):
        P = self.pol
        n = len(X)
        ic, ib, qb_, qc_ = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n)
        for k, xr in enumerate(X):
            r = self.modelo(P * (xr[self.bi] - xr[self.ei]), P * (xr[self.bi] - xr[self.ci]))
            qx = self._qbx(P * (xr[self.b] - xr[self.ci]))[0]
            ic[k], ib[k] = P * r[0], P * r[1]
            qb_[k] = P * (r[4] + r[7] + qx)
            qc_[k] = -P * (r[7] + qx)
        i_c = ic + _derivada(qc_, t)
        i_b = ib + _derivada(qb_, t)
        return [(self.c, i_c), (self.b, i_b), (self.e, -(i_c + i_b))]


class JFET(Dispositivo):
    no_lineal = True

    def __init__(self, el, sim):
        Dispositivo.__init__(self, el, sim)
        m = el.modelo
        if m is None:
            raise ErrorMotor("%s: no encuentro su modelo" % el.nombre)
        p = m.p
        self.pol = -1.0 if m.tipo == "pjf" else 1.0
        self.VTO, self.BETA, self.LAMBDA = p.get("vto", -2.0), p.get("beta", 1e-4), p.get("lambda", 0.0)
        self.RD, self.RS, self.IS = p.get("rd", 0.0), p.get("rs", 0.0), p.get("is", 1e-14)
        self.CGS, self.CGD = p.get("cgs", 0.0), p.get("cgd", 0.0)
        self.PB, self.FC = p.get("pb", 1.0), p.get("fc", 0.5)
        self.d, self.g, self.s = (sim.nodo(n) for n in el.nodos[:3])
        self.di = sim.nodo(el.nombre + "#d") if self.RD > 0 else self.d
        self.si = sim.nodo(el.nombre + "#s") if self.RS > 0 else self.s
        self.vgs_old = self.vgd_old = 0.0

    def lineal(self, G, C):
        if self.RD > 0:
            _g(G, self.d, self.di, 1.0 / self.RD)
        if self.RS > 0:
            _g(G, self.s, self.si, 1.0 / self.RS)

    def _f(self, vgs, vds):
        """Corriente de drenaje en modo normal (vds >= 0) y sus derivadas (vgs, vds)."""
        vgst = vgs - self.VTO
        if vgst <= 0:
            return 0.0, 0.0, 0.0
        bl = self.BETA * (1 + self.LAMBDA * vds)
        if vgst > vds:
            return (bl * vds * (2 * vgst - vds), bl * 2 * vds,
                    bl * 2 * (vgst - vds) + self.BETA * self.LAMBDA * vds * (2 * vgst - vds))
        return bl * vgst * vgst, bl * 2 * vgst, self.BETA * self.LAMBDA * vgst * vgst

    def modelo(self, vgs, vgd):
        vds = vgs - vgd
        if vds >= 0:
            i, gm, gds = self._f(vgs, vds)
            a1, a2 = gm + gds, -gds
        else:
            i2, gm, gds = self._f(vgd, -vds)
            i, a1, a2 = -i2, gds, -(gm + gds)
        igs, ggs = _diodo(vgs, self.IS, 1.0, GMIN)
        igd, ggd = _diodo(vgd, self.IS, 1.0, GMIN)
        qgs, cgs = _deplecion(vgs, self.CGS, self.PB, 0.5, self.FC)
        qgd, cgd = _deplecion(vgd, self.CGD, self.PB, 0.5, self.FC)
        return i, a1, a2, igs, ggs, igd, ggd, qgs, cgs, qgd, cgd

    def cargar(self, x, J, rhs, Cm, qeq, a_int):
        P = self.pol
        d, g, s = self.di, self.g, self.si
        vgs, l1 = _fetlim(P * (x[g] - x[s]), self.vgs_old, self.VTO)
        vgd, l2 = _fetlim(P * (x[g] - x[d]), self.vgd_old, self.VTO)
        self.vgs_old, self.vgd_old = vgs, vgd
        i, a1, a2, igs, ggs, igd, ggd, qgs, cgs, qgd, cgd = self.modelo(vgs, vgd)
        for fila, sg in ((d, 1.0), (s, -1.0)):
            J[fila, g] += sg * (a1 + a2)
            J[fila, s] -= sg * a1
            J[fila, d] -= sg * a2
        ieq = P * (i - a1 * vgs - a2 * vgd)
        rhs[d] -= ieq
        rhs[s] += ieq
        for n2, ii, gg, vv in ((s, igs, ggs, vgs), (d, igd, ggd, vgd)):
            _g(J, g, n2, gg)
            ie = P * (ii - gg * vv)
            rhs[g] -= ie
            rhs[n2] += ie
        if Cm is not None:
            for n2, q, c, vv in ((s, qgs, cgs, vgs), (d, qgd, cgd, vgd)):
                _g(Cm, g, n2, c)
                qe = P * (q - c * vv)
                qeq[g] += qe
                qeq[n2] -= qe
        return l1 or l2

    def cargas(self, x):
        P = self.pol
        r = self.modelo(P * (x[self.g] - x[self.si]), P * (x[self.g] - x[self.di]))
        return [(self.g, P * r[7]), (self.si, -P * r[7]), (self.g, P * r[9]), (self.di, -P * r[9])]

    def corrientes(self, X, t):
        P = self.pol
        n = len(X)
        idr, ig, qgs, qgd = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n)
        for k, xr in enumerate(X):
            r = self.modelo(P * (xr[self.g] - xr[self.si]), P * (xr[self.g] - xr[self.di]))
            idr[k] = P * (r[0] - r[5])
            ig[k] = P * (r[3] + r[5])
            qgs[k], qgd[k] = P * r[7], P * r[9]
        i_d = idr - _derivada(qgd, t)
        i_g = ig + _derivada(qgs + qgd, t)
        return [(self.d, i_d), (self.g, i_g), (self.s, -(i_d + i_g))]


class MOSFET(Dispositivo):
    """Nivel 1 (Shichman-Hodges) con capacidades de solapamiento y de Meyer simplificadas."""
    no_lineal = True

    def __init__(self, el, sim):
        Dispositivo.__init__(self, el, sim)
        m = el.modelo
        if m is None:
            raise ErrorMotor("%s: no encuentro su modelo" % el.nombre)
        p = {k: v for k, v in m.p.items() if not isinstance(v, str)}
        self.pol = -1.0 if m.tipo == "pmos" else 1.0
        inst = _pares(" ".join(el.tokens[1:]), el.params)
        self.W, self.L = inst.get("w", 100e-6), inst.get("l", 100e-6)
        self.Leff = max(self.L - 2 * p.get("ld", 0.0), 1e-9)
        tox = p.get("tox", 0.0)
        self.cox = EPS_OX / tox if tox else 0.0
        kp = p.get("kp", None)
        if kp is None:
            kp = p.get("u0", 600.0) * 1e-4 * self.cox if self.cox else 2e-5
        self.beta = kp * self.W / self.Leff
        self.VTO = p.get("vto", 0.0) * self.pol
        self.GAMMA, self.PHI, self.LAMBDA = p.get("gamma", 0.0), p.get("phi", 0.6), p.get("lambda", 0.0)
        self.IS = p.get("is", 1e-14)
        self.RD, self.RS = p.get("rd", 0.0), p.get("rs", 0.0)
        self.cgso, self.cgdo = p.get("cgso", 0.0) * self.W, p.get("cgdo", 0.0) * self.W
        self.cgbo = p.get("cgbo", 0.0) * self.Leff
        self.cbd, self.cbs = p.get("cbd", 0.0), p.get("cbs", 0.0)
        self.PB, self.MJ, self.FC = p.get("pb", 0.8), p.get("mj", 0.5), p.get("fc", 0.5)
        self.coxt = self.cox * self.W * self.Leff
        self.d, self.g, self.s, self.b = (sim.nodo(n) for n in el.nodos[:4])
        self.di = sim.nodo(el.nombre + "#d") if self.RD > 0 else self.d
        self.si = sim.nodo(el.nombre + "#s") if self.RS > 0 else self.s
        self.vgs_old = 0.0

    def lineal(self, G, C):
        if self.RD > 0:
            _g(G, self.d, self.di, 1.0 / self.RD)
        if self.RS > 0:
            _g(G, self.s, self.si, 1.0 / self.RS)
        _g(C, self.g, self.s, self.cgso)
        _g(C, self.g, self.d, self.cgdo)
        _g(C, self.g, self.b, self.cgbo)

    def _ids(self, vgs, vds, vbs):
        if self.GAMMA > 0:
            sarg = math.sqrt(max(self.PHI - vbs, 1e-3))
            vth = self.VTO + self.GAMMA * (sarg - math.sqrt(self.PHI))
            dvth = -self.GAMMA / (2 * sarg)
        else:
            vth, dvth = self.VTO, 0.0
        vgst = vgs - vth
        if vgst <= 0:
            return 0.0, 0.0, 0.0, 0.0
        lam = 1 + self.LAMBDA * vds
        if vds < vgst:
            i = self.beta * vds * (vgst - vds / 2) * lam
            gm = self.beta * vds * lam
            gds = self.beta * (vgst - vds) * lam + self.beta * vds * (vgst - vds / 2) * self.LAMBDA
        else:
            i = self.beta / 2 * vgst * vgst * lam
            gm = self.beta * vgst * lam
            gds = self.beta / 2 * vgst * vgst * self.LAMBDA
        return i, gm, gds, -gm * dvth

    def _canal(self, vgs, vds, vbs):
        """Corriente (que entra por d) y derivadas respecto de vg, vd, vs, vb (espacio de polaridad)."""
        if vds >= 0:
            i, gm, gds, gmb = self._ids(vgs, vds, vbs)
            return i, gm, gds, -(gm + gds + gmb), gmb
        i2, gm, gds, gmb = self._ids(vgs - vds, -vds, vbs - vds)
        return -i2, -gm, gm + gds + gmb, -gds, -gmb

    def cargar(self, x, J, rhs, Cm, qeq, a_int):
        P = self.pol
        d, g, s, b = self.di, self.g, self.si, self.b
        vgs, l1 = _fetlim(P * (x[g] - x[s]), self.vgs_old, self.VTO)
        self.vgs_old = vgs
        vds = P * (x[d] - x[s])
        vbs = P * (x[b] - x[s])
        i, dg_, dd_, ds_, db_ = self._canal(vgs, vds, vbs)
        vg_, vd_, vs_, vb_ = vgs, vds, 0.0, vbs          # tensiones relativas a s (su derivada suma 0)
        for fila, sg in ((d, 1.0), (s, -1.0)):
            J[fila, g] += sg * dg_
            J[fila, d] += sg * dd_
            J[fila, s] += sg * ds_
            J[fila, b] += sg * db_
        ieq = P * (i - (dg_ * vg_ + dd_ * vd_ + ds_ * vs_ + db_ * vb_))
        rhs[d] -= ieq
        rhs[s] += ieq
        for n2 in (d, s):
            v = P * (x[b] - x[n2])
            ii, gg = _diodo(v, self.IS, 1.0, GMIN)
            _g(J, b, n2, gg)
            ie = P * (ii - gg * v)
            rhs[b] -= ie
            rhs[n2] += ie
        if Cm is not None:
            vgst = vgs - self.VTO
            if self.coxt:
                if vgst <= 0:
                    cgs, cgd, cgb = 0.0, 0.0, self.coxt
                elif vds >= vgst:
                    cgs, cgd, cgb = 2.0 / 3.0 * self.coxt, 0.0, 0.0
                else:
                    cgs, cgd, cgb = self.coxt / 2, self.coxt / 2, 0.0
                for n2, c in ((s, cgs), (d, cgd), (b, cgb)):
                    if c:
                        _g(Cm, g, n2, c)
            for n2, cj in ((d, self.cbd), (s, self.cbs)):
                if cj:
                    v = P * (x[b] - x[n2])
                    q, c = _deplecion(v, cj, self.PB, self.MJ, self.FC)
                    _g(Cm, b, n2, c)
                    qe = P * (q - c * v)
                    qeq[b] += qe
                    qeq[n2] -= qe
        return l1

    def cargas(self, x):
        return []

    def corrientes(self, X, t):
        P = self.pol
        idr = np.array([P * self._canal(P * (xr[self.g] - xr[self.si]), P * (xr[self.di] - xr[self.si]),
                                        P * (xr[self.b] - xr[self.si]))[0] for xr in X])
        return [(self.d, idr), (self.s, -idr), (self.g, np.zeros(len(X)))]


_CLASES = {"r": Resistencia, "c": Capacitor, "l": Inductor, "k": Acople, "v": FuenteV, "i": FuenteI,
           "e": Controlada, "f": Controlada, "g": Controlada, "h": Controlada, "d": Diodo, "q": BJT,
           "j": JFET, "m": MOSFET, "w": Interruptor, "s": Interruptor}


# ---------------------------------------------------------------- circuito armado

class Simulador(object):
    """Circuito armado (lo construye preparar())."""

    def nodo(self, nombre, crear=True):
        nombre = nombre.lower()
        if nombre in ("0", "gnd"):
            return TIERRA
        if nombre not in self._nodos:
            if not crear:
                return None
            if self._ramas:
                raise ErrorMotor("nodo %s creado despues de las ramas" % nombre)
            self._nodos[nombre] = len(self._orden)
            self._orden.append(nombre)
        return self._nodos[nombre]

    def rama(self, nombre):
        k = len(self._ramas)
        self._ramas[nombre] = -(k + 2)
        return self._ramas[nombre]

    def rama_de(self, nombre):
        nombre = nombre.lower()
        if nombre not in self._ramas:
            raise ErrorMotor("no hay una fuente %s para medir su corriente" % nombre)
        return self._ramas[nombre]

    def nombres_nodos(self):
        return list(self._orden)

    def nombre_nodo(self, i):
        if i == TIERRA or i == self.N:
            return "0"
        return self._orden[i] if 0 <= i < self.nn else "rama%d" % i


def parche_ad633(texto):
    """Macromodelo del AD633 (Analog Devices) apto para el transitorio.

    - La red ENZ-RNZ1-FNZ-RNZ2-ENC-CNZ-VNC (ganancia 1e6 y 1 microohm) solo hace
      V(66) = V(62) - 7,96 ns dV(62)/dt, un cero en 20 MHz: no converge en el transitorio (ni en
      el motor de Multisim, "Timestep too small ... vnc") y se cambia por V(66) = V(62). Por debajo
      de 2 MHz la diferencia es menor que 0,01 %.
    - FSY (POLY(2) VZC1 VZC2) solo modela el consumo de la alimentacion y Multisim no la evalua
      por linea de comandos ("Value out of range ... I(vzc2)"): se quita; no toca la salida W."""
    if "ad633" not in texto.lower():
        return texto
    out = []
    for l in texto.splitlines():
        tok = l.strip().split()
        nombre = tok[0].lower().split(".")[-1] if tok else ""
        if nombre == "enz" and len(tok) >= 6:
            out.append("ENZ 66 100 62 100 1")
            continue
        if nombre in ("rnz1", "fnz", "rnz2", "enc", "cnz", "vnc"):
            continue
        if nombre == "fsy" and "vzc1" in l.lower():
            continue
        out.append(l)
    return "\n".join(out) + "\n"


def preparar(texto):
    """Netlist -> Simulador con las matrices lineales G y C armadas."""
    texto = parche_ad633(texto)
    # dos pasadas: la primera cuenta nodos (incluidos los internos) antes de abrir ramas
    sim = Simulador.__new__(Simulador)
    sim.raiz = leer(texto)
    sim.elementos = aplanar(sim.raiz)
    sim._nodos, sim._orden, sim._ramas, sim.disp = {}, [], {}, {}
    sim.paso = 1e-9
    for el in sim.elementos:
        for n in el.nodos:
            sim.nodo(n)
    # nodos internos de los dispositivos con resistencias serie y nodos citados en V(...)
    for el in sim.elementos:
        if el.letra == "d" and el.modelo and el.modelo.p.get("rs", 0):
            sim.nodo(el.nombre + "#a")
        elif el.letra == "q" and el.modelo:
            for k, suf in (("rc", "#c"), ("rb", "#b"), ("re", "#e")):
                v = el.modelo.p.get(k, 0)
                if not isinstance(v, str) and v > 0:
                    sim.nodo(el.nombre + suf)
        elif el.letra in "jm" and el.modelo:
            for k, suf in (("rd", "#d"), ("rs", "#s")):
                v = el.modelo.p.get(k, 0)
                if not isinstance(v, str) and v > 0:
                    sim.nodo(el.nombre + suf)
        elif el.letra in "eg":
            mv = re.search(r"(?i)value\s*=\s*\{(.*)\}", el.linea)
            if mv:
                for m in re.finditer(r"(?i)\bv\(([^)]*)\)", mv.group(1)):
                    for a in m.group(1).split(","):
                        sim.nodo(el.mapnodo(a.strip()))
            else:
                t = re.sub(r"[(),]", " ", el.linea).split()[3:]
                if t and t[0].lower() == "poly":
                    k = int(float(t[1]))
                    for n in t[2:2 + 2 * k]:
                        sim.nodo(el.mapnodo(n))
    orden = sorted(sim.elementos, key=lambda e: 0 if e.letra in "vleh" else (2 if e.letra == "k" else 1))
    for el in orden:
        sim.disp[el.nombre] = _CLASES[el.letra](el, sim)
    sim.nn = len(sim._orden)
    sim.nr = len(sim._ramas)
    sim.N = sim.nn + sim.nr
    n1 = sim.N + 1
    G = np.zeros((n1, n1))
    C = np.zeros((n1, n1))
    for d in sim.disp.values():
        d.lineal(G, C)
    for i in range(sim.nn):
        G[i, i] += GSHUNT
    sim.G, sim.C = G, C
    sim.nl = [d for d in sim.disp.values() if d.no_lineal]
    sim.fuentes = [d for d in sim.disp.values() if isinstance(d, (FuenteV, FuenteI))]
    sim.switches = [d for d in sim.disp.values() if isinstance(d, Interruptor)]
    sim.es_nodo = np.zeros(n1, dtype=bool)
    sim.es_nodo[:sim.nn] = True
    sim.abstol = np.where(sim.es_nodo, VNTOL, ABSTOL)
    sim.diag_nodos = (np.arange(sim.nn), np.arange(sim.nn))
    sim.trabajo = (np.zeros((n1, n1)), np.zeros(n1), np.zeros((n1, n1)), np.zeros(n1), np.zeros(n1))
    return sim


# ---------------------------------------------------------------- resultados

class Resultado(object):
    """Datos de un analisis: eje (tiempo o frecuencia) e incognitas en cada punto."""

    def __init__(self, sim, eje, X, tipo):
        self.sim, self.eje, self.X, self.tipo = sim, np.asarray(eje), np.asarray(X), tipo

    def v(self, nodo, nodo2=None):
        a = self.sim.nodo(str(nodo), crear=False) if str(nodo) not in ("0", "gnd") else TIERRA
        y = self.X[:, a] if a is not None else np.zeros(len(self.eje))
        if nodo2 is not None:
            y = y - self.v(nodo2)
        return y

    def nodos(self):
        return [n for n in self.sim.nombres_nodos() if "#" not in n and "." not in n]

    def elementos(self):
        """Nombres de nivel superior (elementos sueltos y subcircuitos)."""
        out = []
        for k in self.sim.disp:
            top = k.split(".")[0]
            if top not in out:
                out.append(top)
        return out

    def terminales(self, elemento):
        """[(nodo, corriente que entra por ese terminal)] de un elemento o de un subcircuito."""
        e = elemento.lower()
        sim = self.sim
        if e in sim.disp:
            return [(sim.nombre_nodo(n), i) for n, i in sim.disp[e].corrientes(self.X, self.eje)]
        hijos = [d for k, d in sim.disp.items() if k.startswith(e + ".")]
        if not hijos:
            raise ErrorMotor("no hay un elemento %s" % elemento)
        acum = {}
        for d in hijos:
            for n, i in d.corrientes(self.X, self.eje):
                nombre = sim.nombre_nodo(n)
                if nombre.startswith(e + ".") or "#" in nombre:
                    continue
                acum[nombre] = acum.get(nombre, 0) + i
        return sorted(acum.items())

    def corriente(self, elemento):
        return self.terminales(elemento)[0][1]

    def potencia(self, elemento):
        """Potencia absorbida: suma de v(nodo) * i(que entra por ese nodo)."""
        p = np.zeros(len(self.eje))
        for n, i in self.terminales(elemento):
            p = p + self.v(n) * i
        return p


# ---------------------------------------------------------------- analisis

def _u(sim, t, escala=1.0):
    u = np.zeros(sim.N + 1)
    for d in sim.fuentes:
        d.fuente(u, t, escala)
    return u


def _newton(sim, x, base, ubase, a=0.0, maxit=100, gextra=0.0, amort=None):
    """Resuelve desde x. base = G (+ a*C); ubase = u (+ historia de las cargas).

    amort: paso maximo por iteracion (V) para circuitos regenerativos (Schmitt), donde Newton
    sin limite salta de un lado al otro del punto de equilibrio.

    Las matrices de trabajo se reservan una vez por circuito (sim.trabajo); la solucion
    lineal va directo a LAPACK (dgesv), que en sistemas chicos cuesta la mitad que numpy."""
    N = sim.N
    J, rhs, Cm, qeq, xn = sim.trabajo
    abstol = sim.abstol
    diag = sim.diag_nodos
    for it in range(maxit):
        np.copyto(J, base)
        np.copyto(rhs, ubase)
        if a:
            Cm.fill(0.0)
            qeq.fill(0.0)
        lim = False
        for d in sim.nl:
            if d.cargar(x, J, rhs, Cm if a else None, qeq if a else None, a):
                lim = True
        if a:
            Cm *= a
            J += Cm
            qeq *= a
            rhs -= qeq
        if gextra:
            J[diag] += gextra
        lu, piv, sol, info = _dgesv(J[:N, :N], rhs[:N])
        if info != 0:
            if info > 0:
                raise ErrorMotor("matriz singular (un nodo sin camino a masa o fuentes de tension en lazo)")
            return x, it + 1, False
        if not np.isfinite(sol).all():
            return x, it + 1, False
        xn[:N] = sol if amort is None else x[:N] + np.clip(sol - x[:N], -amort, amort)
        xn[N] = 0.0
        dif = np.abs(xn - x)
        ok = (dif <= RELTOL * np.maximum(np.abs(xn), np.abs(x)) + abstol).all()
        x = xn.copy()
        if ok and not lim and it > 0:
            return x, it + 1, True
    return x, maxit, False


def punto_operacion(sim, x0=None):
    """Punto de operacion DC (con pasos de gmin y de fuentes si hace falta) -> vector x."""
    N = sim.N
    x = np.zeros(N + 1) if x0 is None else x0.copy()
    u = _u(sim, None)
    for vuelta in range(6):
        xr, its, ok = _newton(sim, x, sim.G, u)
        if not ok:
            xg = x.copy()
            okg = True
            for gm in (1e-2, 1e-3, 1e-4, 1e-5, 1e-6, 1e-7, 1e-8, 1e-9, 1e-10, 0.0):
                xg, _, okg = _newton(sim, xg, sim.G, u, gextra=gm, maxit=150)
                if not okg:
                    break
            if okg:
                xr, ok = xg, True
        if not ok:
            xs = np.zeros(N + 1)
            oks = True
            for esc in np.linspace(0.05, 1.0, 20):
                xs, _, oks = _newton(sim, xs, sim.G, _u(sim, None, esc), maxit=150)
                if not oks:
                    break
            if oks:
                xr, ok = xs, True
        if not ok:
            # ultimo recurso: Newton amortiguado (pasos de 0,2 V a 0,5 mV) con pasos de gmin
            xg = x.copy()
            okg = True
            for gm in (1e-2, 1e-3, 1e-4, 1e-5, 1e-6, 1e-7, 1e-8, 1e-9, 1e-10, 0.0):
                for am in (0.2, 0.05, 0.01, 0.002, 0.0005):
                    xn_, _, okg = _newton(sim, xg, sim.G, u, gextra=gm, maxit=3000, amort=am)
                    if okg:
                        xg = xn_
                        break
                if not okg:
                    break
            if okg:
                xr, ok = xg, True
        if not ok:
            raise ErrorMotor("el punto de operacion no converge")
        x = xr
        if not any([s.aceptar(x) for s in sim.switches]):
            return x
    return x


def op(fuente):
    """Punto de operacion -> Resultado de una fila."""
    sim = preparar(fuente) if isinstance(fuente, str) else fuente
    return Resultado(sim, [0.0], [punto_operacion(sim)], "op")


def _cargas(sim, x):
    q = sim.C @ x
    for d in sim.nl:
        if hasattr(d, "cargas"):
            for n, val in d.cargas(x):
                q[n] += val
    q[-1] = 0.0
    return q


def tran(fuente, tstop, paso, empezar=0.0):
    """Transitorio desde el punto de operacion con paso fijo `paso` (se acorta para caer en los
    quiebres de las fuentes de pulsos y si Newton no converge). -> Resultado"""
    sim = preparar(fuente) if isinstance(fuente, str) else fuente
    sim.paso = paso
    N = sim.N
    x = punto_operacion(sim)
    q = _cargas(sim, x)
    qdot = np.zeros(N + 1)
    quiebres = sorted(set(round(b, 15) for d in sim.fuentes for b in d.quiebres(tstop)))
    ts, filas = ([0.0], [x.copy()]) if empezar <= 0 else ([], [])
    t, h, ib = 0.0, paso, 0
    euler = True
    cache = {}
    xprev = None
    while t < tstop * (1 - 1e-12):
        while ib < len(quiebres) and quiebres[ib] <= t + 1e-15:
            ib += 1
        hh = min(h, tstop - t)
        golpe = False
        if ib < len(quiebres) and quiebres[ib] < t + hh * (1 + 1e-9):
            hh = quiebres[ib] - t
            golpe = True
        if hh <= 1e-18:
            ib += 1
            continue
        a = (1.0 if euler else 2.0) / hh
        clave = (round(hh, 18), euler)
        base = cache.get(clave)
        if base is None:
            if len(cache) > 64:
                cache.clear()
            base = cache[clave] = sim.G + a * sim.C
        ubase = _u(sim, t + hh) + a * q + (0 if euler else qdot)
        # prediccion lineal (mejor punto de partida para Newton)
        x0 = x if xprev is None else x + (x - xprev) * min(1.0, hh / max(h, 1e-30))
        # rshunt = 1e12 de cada nodo a masa, como Multisim (set rshunt): sin el, un pin suelto de un
        # macromodelo (solo fuentes de corriente) deja la matriz singular en el transitorio
        xn, its, ok = _newton(sim, x0, base, ubase, a=a, maxit=50, gextra=GSHUNT)
        if not ok:
            if hh > paso / 4096:
                h = hh / 4
                euler = True
                xprev = None
                continue
            raise ErrorMotor("el transitorio no converge en t = %.4g s" % t)
        if hh > paso / 1024 and np.abs(xn[:N] - x[:N]).max() > DV_MAX:
            # un salto grande en un solo paso: en circuitos regenerativos (Schmitt) Newton puede caer
            # en una solucion espuria de la ecuacion discreta; se repite con un paso menor
            h = hh / 4
            euler = True
            xprev = None
            continue
        qn = _cargas(sim, xn)
        qdot = a * (qn - q) - (0 if euler else qdot)
        q, xprev, x, t = qn, x, xn, t + hh
        cambio = any([s.aceptar(x) for s in sim.switches])
        euler = golpe or cambio or any(s.en_transicion(x) for s in sim.switches)
        if cambio:
            xprev = None
        h = min(paso, h * 2)
        if t >= empezar - 1e-15:
            ts.append(t)
            filas.append(x.copy())
    ts, filas = np.asarray(ts), np.asarray(filas)
    if len(ts) > 2 and np.ptp(np.diff(ts)) > 1e-6 * paso:
        # pasos acortados (quiebres, Newton, saltos grandes): se entrega en la grilla uniforme `paso`,
        # la que suponen los analisis por FFT
        tu = np.arange(ts[0], ts[-1] + paso * 1e-6, paso)
        filas = np.column_stack([np.interp(tu, ts, filas[:, k]) for k in range(filas.shape[1])])
        ts = tu
    return Resultado(sim, ts, filas, "tran")


def linealizar(fuente, x=None):
    """(sim, x_op, G, C): el circuito linealizado en su punto de operacion (G = di/dx, C = dq/dx)."""
    sim = preparar(fuente) if isinstance(fuente, str) else fuente
    if x is None:
        x = punto_operacion(sim)
    N = sim.N
    J = sim.G.copy()
    rhs = np.zeros(N + 1)
    Cnl = np.zeros_like(J)
    qeq = np.zeros(N + 1)
    for d in sim.nl:
        d.cargar(x, J, rhs, Cnl, qeq, 1.0)
    return sim, x, J, sim.C + Cnl


def ac(fuente, f0, f1, puntos=20, escala="dec"):
    """Barrido AC linealizado en el punto de operacion. -> Resultado (X complejo)"""
    sim, x, G, C = linealizar(fuente)
    N = sim.N
    if escala == "dec" and f1 > f0:
        n = max(2, int(round(puntos * math.log10(f1 / f0)))) + 1
        fs = np.logspace(math.log10(f0), math.log10(f1), n)
    elif f1 > f0:
        fs = np.linspace(f0, f1, puntos)
    else:
        fs = np.array([f0])
    u = np.zeros(N + 1, dtype=complex)
    for d in sim.fuentes:
        d.ac(u)
    filas = [np.append(np.linalg.solve(G[:N, :N] + 2j * math.pi * f * C[:N, :N], u[:N]), 0) for f in fs]
    r = Resultado(sim, fs, filas, "ac")
    r.x_op, r.G, r.C = x, G, C
    return r


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    import time
    texto = open(sys.argv[1], encoding="utf-8", errors="replace").read()
    an = sys.argv[2]
    nodos = sys.argv[sys.argv.index("--nodos") + 1].split(",") if "--nodos" in sys.argv else None
    t0 = time.time()
    if an == "op":
        r = op(texto)
        for n in r.nodos():
            print("V(%s) = %.6g" % (n, r.v(n)[0]))
    elif an == "tran":
        r = tran(texto, valor(sys.argv[3]), valor(sys.argv[4]))
        for n in (nodos or r.nodos()[:6]):
            y = r.v(n)
            print("V(%s): min %.4g max %.4g final %.4g" % (n, y.min(), y.max(), y[-1]))
        print("%d puntos" % len(r.eje))
    elif an == "ac":
        pts = int(sys.argv[sys.argv.index("--puntos") + 1]) if "--puntos" in sys.argv else 20
        r = ac(texto, valor(sys.argv[3]), valor(sys.argv[4]), pts)
        for n in (nodos or r.nodos()[:4]):
            y = np.abs(r.v(n))
            k = int(np.argmax(y))
            print("|V(%s)|: max %.4g a %.4g Hz" % (n, y[k], r.eje[k]))
    print("%.2f s" % (time.time() - t0))
