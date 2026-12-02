# -*- coding: utf-8 -*-
"""
decompilar_ms.py - Lee un diseno de Multisim 14 (.ms14) y lo escribe en UHIN.

    python decompilar_ms.py circuito.ms14 [-o circuito.uhin]

Cada componente sale con su tipo de plantilla, valores, posicion de su pin ancla en la
grilla y su orientacion; cada grupo de cables conectados sale como una `red` (las masas
y alimentaciones globales quedan como componentes propios, igual que en el dibujo). Al
compilar el .uhin, UHIN vuelve a trazar todos los cables con su regla (tronco y tomas,
sin cruces). Los componentes sin plantilla se listan como comentario.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import os
import re
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import msdiseno as md  # noqa: E402
import uhin  # noqa: E402

G = md.GRILLA


def _indice_plantillas(plantillas):
    idx = {}
    for k, p in plantillas.items():
        if k.startswith("__"):
            continue
        idx.setdefault((p["familia"], p["nombre"]), k)
    return idx


def _orientacion_texto(c, p):
    """'h', 'v', 'h-', 'v-' (dos pines) o 'giro N [espejo]'."""
    codigo = c.orientacion
    h = bool(codigo & 0x1000)
    v = bool(codigo & 0x100)
    k = codigo & 3
    espejo = h != v
    k = (k + (2 if v else 0)) % 4
    if len(p["pines"]) == 2:
        a = md.pin_plantilla(p, None)["nombre"]
        b = [q["nombre"] for q in p["pines"] if q["nombre"] != a][0]
        pa, pb = c.pin(a), c.pin(b)
        dx, dy = pb.x - pa.x, pb.y - pa.y
        if abs(dy) < 1e-6:
            hv = "h" if dx > 0 else "h-"
        elif abs(dx) < 1e-6:
            hv = "v" if dy > 0 else "v-"
        else:
            hv = None
        if hv:
            # con espejo la pieza de dos pines se ve igual salvo en simbolos asimetricos
            return hv + (" espejo" if espejo and _es_asimetrico(p) else "")
    partes = []
    if k:
        partes.append("giro %d" % (k * 90))
    if espejo:
        partes.append("espejo")
    return " ".join(partes)


def _es_asimetrico(p):
    return p.get("familia") in ("CAP_ELECTROLIT", "POTENTIOMETER", "VARIABLE_CAPACITOR")


def _num(v):
    v = v / float(G)
    return ("%d" % round(v)) if abs(v - round(v)) < 1e-6 else ("%.2f" % v).rstrip("0").rstrip(".")


def _valores(d, c, p):
    """Valores del componente segun los indices de su plantilla."""
    ci = d.ci.get(c.ci_id)
    if ci is None or not p.get("parametros"):
        return []
    pl = next(ci.iter("CiaParamList"), None)
    if pl is None or pl.find("parameters") is None:
        return []
    ps = [md.texto(i.attrib.get("Value", "")) for i in pl.find("parameters")]
    out = []
    posicional = uhin._valor_posicional(p)
    for nombre, idx in p["parametros"].items():
        if idx >= len(ps):
            continue
        v = ps[idx]
        if nombre == "ic":
            bandera = p.get("banderas", {}).get("ic")
            if bandera is None or bandera >= len(ps) or ps[bandera] in ("0", ""):
                continue
        if nombre in posicional:
            out.append((posicional.index(nombre), v))
        elif nombre == "valor":
            out.append((0, v))
        else:
            out.append((100 + idx, "%s=%s" % (nombre, v)))
    out.sort()
    return [v for _, v in out]


def _parametros_modelo(d, c):
    """['ls=..', 'cs=..', 'rs=..', 'co=..'] del .SUBCKT que guarda el componente (cristal)."""
    ci = d.ci.get(c.ci_id)
    if ci is None:
        return []
    for it in ci.iter("CiaCollString"):
        for s in it.iter():
            v = md.texto(s.attrib.get("Value", ""))
            if ".SUBCKT" in v.upper() and "LS" in v:
                vals = md._modelo_cristal(v, {})
                if all(vals.get(k) is not None for k in ("LS", "CS", "RS", "CO")):
                    return ["%s=%s" % (k.lower(), "%.7g" % vals[k]) for k in ("LS", "CS", "RS", "CO")]
    return []


def decompilar(ruta, plantillas=None):
    plantillas = plantillas or uhin.cargar_plantillas()
    idx = _indice_plantillas(plantillas)
    d = md.Diseno(ruta)
    comps = d.componentes()
    lineas = ["# %s (decompilado de %s)" % (os.path.splitext(os.path.basename(ruta))[0], os.path.basename(ruta)), ""]
    nombres = {}
    sin_plantilla = []
    usados = set()
    todos = {c.refdes for c in comps}
    cont_gnd = 0
    filas = []
    for c in comps:
        clave = idx.get((c.familia, c.nombre))
        del_modelo = []
        if clave is None:
            # un cristal hecho por UHIN lleva nombre propio (XTAL_4MHz): se reconoce por su familia y se
            # recuperan los parametros de su .SUBCKT
            clave = next((k for k, q in plantillas.items() if not k.startswith("__") and q.get("modelo")
                          and q["familia"] == c.familia), None)
            del_modelo = _parametros_modelo(d, c) if clave else []
            if clave is None or not del_modelo:
                sin_plantilla.append(c)
                continue
        p = plantillas[clave]
        if clave in uhin.GLOBALES:
            cont_gnd += 1
            ref = "P%d" % cont_gnd
        elif clave == "gnd":
            cont_gnd += 1
            ref = "GND%d" % cont_gnd
        elif c.refdes in ("", "0") or c.refdes in usados:
            # nombre vacio o repetido: Multisim solo acepta letra(s) + numero, asi que se toma el
            # siguiente numero libre con el mismo prefijo (R5 repetido -> R10 si R1..R9 existen)
            prefijo = re.match(r"[A-Za-z]*", c.refdes or "").group(0) or clave[:1].upper()
            n = 1
            while "%s%d" % (prefijo, n) in usados or "%s%d" % (prefijo, n) in todos:
                n += 1
            ref = "%s%d" % (prefijo, n)
            lineas.append("# %s: en el original se llama %s (repetido); aqui %s" % (ref, c.refdes or "(sin nombre)", ref))
        else:
            ref = c.refdes
        usados.add(ref)
        nombres[c.sym_id] = ref
        nombres_pin = [q["nombre"] for q in p["pines"]]
        ancla = next((a for a in uhin.ANCLAS if a in nombres_pin), nombres_pin[0])
        pa = c.pin(ancla)
        partes = [ref, clave] + _valores(d, c, p) + del_modelo + ["en %s,%s" % (_num(pa.x), _num(pa.y))]
        if clave in uhin.GLOBALES:
            partes.append("global=%s" % (c.refdes or clave.upper()))
        o = _orientacion_texto(c, p)
        if o:
            partes.append(o)
        filas.append(partes)
    ancho = [max(len(f[i]) for f in filas if len(f) > i) for i in range(2)] if filas else [0, 0]
    for f in filas:
        lineas.append("%-*s %-*s %s" % (ancho[0], f[0], ancho[1], f[1], " ".join(f[2:])))
    # redes: un grupo por cada conjunto de cables conectados (como esta dibujado)
    lineas.append("")
    padre = {}

    def raiz(a):
        padre.setdefault(a, a)
        while padre[a] != a:
            padre[a] = padre[padre[a]]
            a = padre[a]
        return a

    for cab in d.cables():
        e1, e2 = cab["extremos"]
        padre[raiz(e1)] = raiz(e2)
        for e in (e1, e2):
            for x in d.destino(e):
                padre[raiz(x)] = raiz(e)
    for jid, _, _ in d.uniones():
        for i in d.defs[jid].find("ConnectList"):
            padre[raiz(i.attrib["ID"])] = raiz(jid)
    grupos = {}
    nombre_nodo = {}
    lugar = {}
    for c in comps:
        if c.sym_id not in nombres:
            continue
        for p in c.pines:
            lugar[(nombres[c.sym_id], p.nombre)] = (p.x, p.y)
            if p.conector in padre:
                grupos.setdefault(raiz(p.conector), []).append((nombres[c.sym_id], p.nombre, p.puerto))
    for it in d.elementos:
        if it.attrib.get("Class") == "CiNode":
            for i in it[0].find("Ports"):
                nombre_nodo[i.attrib["CiID"]] = md.texto(it[0].attrib.get("LocalName"))
    n = 0
    vistas = set()
    quitar = set()
    for g in sorted(grupos.values(), key=lambda g: sorted(g)):
        if len(g) < 2:
            continue
        masas_g = [x for x in g if x[0].startswith("GND")]
        if len(g) == 2 and len(masas_g) == 1:
            # masa pegada a un solo pin (a menos de dos pasos, a veces encima de su patita):
            # no hay donde tender un cable, asi que pasa a ser una masa local de UHIN
            otro = next(x for x in g if not x[0].startswith("GND"))
            (gx, gy), (px, py) = lugar[masas_g[0][:2]], lugar[otro[:2]]
            if abs(gx - px) + abs(gy - py) < 2 * md.GRILLA:
                quitar.add(masas_g[0][0])
                lineas.append("masa %s.%s" % otro[:2])
                continue
        nn = [nombre_nodo.get(p[2]) for p in g if nombre_nodo.get(p[2])]
        tiene_masa = any(ref.startswith("GND") for ref, _, _ in g)
        if tiene_masa:
            nombre = "0"
        elif nn and nn[0] not in vistas and nn[0] != "0":
            nombre = "N" + nn[0] if nn[0][0].isdigit() else nn[0]
        else:
            n += 1
            nombre = "N_%d" % n
        vistas.add(nn[0] if nn else nombre)
        lineas.append("red %s: %s" % (nombre, " ".join("%s.%s" % (r, p) for r, p, _ in g)))
    if quitar:
        lineas = [l for l in lineas if l.split(" ", 1)[0] not in quitar]
    if sin_plantilla:
        lineas.append("")
        lineas.append("# sin plantilla en UHIN (agregalos al catalogo de construir_plantillas.py):")
        for c in sin_plantilla:
            lineas.append("#   %s  %s / %s / %s" % (c.refdes, c.grupo, c.familia, c.nombre))
    return "\n".join(lineas) + "\n", sin_plantilla


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if a != "-o"]
    if not args:
        print(__doc__)
        sys.exit(1)
    texto, faltan = decompilar(args[0])
    if "-o" in sys.argv:
        salida = sys.argv[sys.argv.index("-o") + 1]
        with open(salida, "w", encoding="utf-8") as fh:
            fh.write(texto)
        print("escrito", salida, "(%d sin plantilla)" % len(faltan))
    else:
        print(texto)
