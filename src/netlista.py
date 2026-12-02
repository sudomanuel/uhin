# -*- coding: utf-8 -*-
"""
netlista.py - Netlist SPICE de un .ms14 sin abrir Multisim.

    python netlista.py circuito.ms14 [salida.cir]

Cada componente de Multisim guarda su plantilla SPICE (`CiaSpiceTmpltExprt`), sus parametros
(`CiaParamList`) y su modelo (`CiModel`: .MODEL o .SUBCKT). Aqui se expande esa plantilla con
la conectividad del dibujo, igual que hace Multisim antes de simular:

    %p          refdes                      %t<PIN>     nodo del pin (suelto: REF_OPEN_PIN)
    %m          nombre del modelo           #N          parametro N (numero)
    %vN?A%v:B%v;  A si el parametro N no es 0, si no B
    <expr>      aritmetica con #N           %S0         primer texto de parametros

Las piezas interactivas (potenciometro, capacitor variable) quedan con su posicion: el
netlist de Multisim trae marcadores (1 mohm, 50 pF) que fija la interfaz; aqui se ponen los
valores reales. Los interruptores quedan en su posicion inicial (`estados` la cambia). Los
instrumentos no entran (no son parte del circuito).

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import os
import re
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import msdiseno as md  # noqa: E402


class Netlista(object):
    def __init__(self):
        self.texto = ""
        self.nodos = {}           # (refdes, pin) -> nodo
        self.redes = {}           # nodo -> [(refdes, pin)]
        self.omitidos = []        # (refdes, motivo)
        self.avisos = []
        self.elementos = {}       # refdes -> nombre del elemento SPICE (rR1, xU1...)


def _num(v):
    return "%.12g" % v


def _parametros(ci):
    """(numeros por indice, textos) del CiaParamList."""
    pl = next(ci.iter("CiaParamList"), None)
    if pl is None:
        return [], []
    ds = pl.find("doubles")
    ps = pl.find("parameters")
    ss = pl.find("strings")
    dobles = []
    if ds is not None:
        for i in ds:
            try:
                dobles.append(float(i.attrib.get("Value", "0")))
            except ValueError:
                dobles.append(0.0)
    textos_p = [md.texto(i.attrib.get("Value", "")) for i in ps] if ps is not None else []
    numeros = []
    for k in range(max(len(dobles), len(textos_p))):
        v = None
        if k < len(textos_p) and textos_p[k] not in ("",):
            try:
                v = md.numero(md.sin_unidad(textos_p[k]))
            except Exception:
                v = None
        if v is None and k < len(dobles):
            v = dobles[k]
        numeros.append(v if v is not None else 0.0)
    textos = [md.texto(i.attrib.get("Value", "")) for i in ss] if ss is not None else []
    return numeros, textos


def _plantilla(ci):
    e = next(ci.iter("CiaSpiceTmpltExprt"), None)
    return md.texto(e.attrib.get("String", "")) if e is not None else None


def _modelo(dis, ci):
    mid = ci.attrib.get("Model")
    if not mid or mid not in dis.ci:
        return None, None
    mo = dis.ci[mid]
    nombre = md.texto(mo.attrib.get("LocalName", ""))
    cs = next(mo.iter("CiaCString"), None)
    return nombre, (md.texto(cs.attrib.get("String", "")) if cs is not None else None)


def _sin_comentarios(t):
    return "\n".join(l for l in t.replace("\r\n", "\n").split("\n") if not l.lstrip().startswith("*"))


def expandir(tmpl, refdes, nodo_pin, numeros, textos, modelo):
    """Expande la plantilla SPICE de un componente."""
    def par(k):
        k = int(k)
        return numeros[k] if k < len(numeros) else 0.0

    t = tmpl
    # condicionales %vN?A%v:B%v;
    t = re.sub(r"%v(\d+)\?(.*?)%v:(.*?)%v;", lambda m: m.group(2) if par(m.group(1)) != 0 else m.group(3), t,
               flags=re.S)
    t = t.replace("%S0", textos[0] if textos else "")
    t = re.sub(r"%t([^\s()]+)", lambda m: nodo_pin(m.group(1)), t)
    t = t.replace("%p", refdes).replace("%m", modelo or "")
    # aritmetica <...> despues de poner los parametros
    t = re.sub(r"<([^<>]*)>", lambda m: _num(eval(re.sub(r"#(\d+)", lambda n: repr(par(n.group(1))), m.group(1)),
                                                {"__builtins__": {}})), t)
    t = re.sub(r"#(\d+)", lambda m: _num(par(m.group(1))), t)
    return t


def _ajuste_interactivo(t, numeros):
    """Potenciometro y capacitor variable: los valores reales segun 'XX VARIABLE setting'."""
    m = re.search(r"^\*\s*([-\d.]+)\s+VARIABLE\s+setting", t, re.M)
    if not m:
        return t
    pos = float(m.group(1)) / 100.0
    if re.search(r"(?i)\.subckt\s+Potentiometer", t):
        total = numeros[5] if len(numeros) > 5 else 0.0
        f = min(max(pos, 1e-7), 0.9999999)
        t = re.sub(r"(?im)^(R1\s+1\s+2\s+)\S+", lambda x: x.group(1) + _num(f * total), t)
        t = re.sub(r"(?im)^(R2\s+2\s+3\s+)\S+", lambda x: x.group(1) + _num((1 - f) * total), t)
    elif re.search(r"(?i)\.subckt\s+VariableCapacitor", t):
        total = numeros[5] if len(numeros) > 5 else 0.0
        f = min(max(pos, 1e-4), 0.999999)
        t = re.sub(r"(?im)^(C1\s+1\s+2\s+)\S+", lambda x: x.group(1) + _num(f * total), t)
    return t


def _estado_interruptor(t, cerrado):
    """Interruptores animados: V2 fija la posicion (0 = inicial, 2 = la otra)."""
    if cerrado is None:
        return t
    return re.sub(r"(?im)^(V2\s+5\s+0\s+DC\s+)\S+", lambda x: x.group(1) + ("2" if cerrado else "0"), t)


def netlista(ruta, nombres=None, estados=None, titulo=None, conexiones=None):
    """Netlist SPICE del .ms14 -> Netlista.

    nombres     {(refdes, pin): nombre de red} para nombrar los nodos como en UHIN
    estados     {refdes: True/False} posicion de interruptores (True = la que no es la inicial)
    conexiones  {(refdes, pin): nodo}: la conectividad ya resuelta (el .ms14 puede no tener cables;
                lo usa el simplificador para evaluar variantes sin trazar)
    """
    dis = md.Diseno(ruta)
    comps = dis.componentes()
    nombres = nombres or {}
    estados = estados or {}
    out = Netlista()
    usados = {"0"}
    numero = [0]

    def limpio(n):
        n = re.sub(r"[^A-Za-z0-9_]", "_", str(n))
        return n if n and n[0].isalpha() else "N" + n

    grupos_dibujo = dis.redes() if conexiones is None else []
    if conexiones is not None:
        for p_, n_ in conexiones.items():
            nodo = "0" if str(n_).upper() in ("0", "GND") else limpio(n_)
            out.nodos[p_] = nodo
            out.redes.setdefault(nodo, []).append(p_)
    for glob, grupo in grupos_dibujo:
        nombre = None
        if glob is not None:
            nombre = "0" if glob in ("0", "GND") else limpio(glob)
        else:
            candidatos = [nombres[p] for p in sorted(grupo) if p in nombres]
            masa = [x for x in candidatos if str(x).upper() in ("0", "GND", "MASA", "TIERRA")]
            if masa:
                nombre = "0"
            elif candidatos:
                nombre = limpio(candidatos[0])
                if nombre in usados:
                    k = 2
                    while "%s_%d" % (nombre, k) in usados:
                        k += 1
                    nombre = "%s_%d" % (nombre, k)
        if nombre is None:
            numero[0] += 1
            while str(numero[0]) in usados:
                numero[0] += 1
            nombre = str(numero[0])
        usados.add(nombre)
        for p in grupo:
            out.nodos[p] = nombre
        out.redes.setdefault(nombre, []).extend(sorted(grupo))
    # los simbolos globales (VCC...) tambien tienen su pin en la red de su nombre
    for c in comps:
        g = md.red_global(c)
        if g is not None:
            for p in c.pines:
                out.nodos[(c.refdes, p.nombre)] = "0" if g in ("0", "GND") else limpio(g)

    lineas = [titulo or "* %s" % os.path.splitext(os.path.basename(ruta))[0]]
    modelos = []
    vistos_modelo = set()
    fuentes_globales = {}
    for c in comps:
        ci = dis.ci.get(c.ci_id)
        if ci is None:
            continue
        tmpl = _plantilla(ci)
        if tmpl is None or not tmpl.strip():
            if md.red_global(c) is None:
                out.omitidos.append((c.refdes, "sin plantilla SPICE (instrumento)"))
            continue
        grupo, familia, _ = md.tipo_componente(ci)
        if grupo == "Instruments" or c.refdes.upper().startswith("X") and familia.upper() in (
                "SCOPE", "MULTIMETER", "FUNCTION_GENERATOR", "FREQUENCY_COUNTER", "NETWORK_ANALYZER",
                "BODE_PLOTTER"):
            out.omitidos.append((c.refdes, "instrumento"))
            continue
        g = md.red_global(c)
        if g is not None:
            red = "0" if g in ("0", "GND") else limpio(g)
            if red in fuentes_globales:
                out.avisos.append("%s repite la alimentacion %s (se usa la primera)" % (c.refdes, red))
                continue
            fuentes_globales[red] = c.refdes
        numeros, textos = _parametros(ci)
        nombre_mod, texto_mod = _modelo(dis, ci)

        def nodo_pin(pin, c=c):
            if (c.refdes, pin) in out.nodos:
                return out.nodos[(c.refdes, pin)]
            return "%s_OPEN_%s" % (limpio(c.refdes), limpio(pin))

        t = _ajuste_interactivo(tmpl, numeros)
        t = _estado_interruptor(t, estados.get(c.refdes))
        t = expandir(_sin_comentarios(t) if "BEGIN-INTERACT" in t else t, c.refdes, nodo_pin, numeros, textos,
                     nombre_mod)
        t = _sin_comentarios(t).strip("\n")
        if not t.strip():
            continue
        lineas.append(t)
        primero = t.split()[0] if t.split() else ""
        out.elementos[c.refdes] = primero
        if nombre_mod and texto_mod and nombre_mod not in vistos_modelo:
            vistos_modelo.add(nombre_mod)
            modelos.append(_sin_comentarios(texto_mod).strip("\n"))
    out.texto = "\n".join(lineas + modelos + [".end"]) + "\n"
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    n = netlista(sys.argv[1])
    if len(sys.argv) > 2:
        open(sys.argv[2], "w", encoding="utf-8").write(n.texto)
    print(n.texto)
    for r, m in n.omitidos:
        print("* omitido %s: %s" % (r, m))
    for a in n.avisos:
        print("* aviso:", a)
