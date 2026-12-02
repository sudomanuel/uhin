# -*- coding: utf-8 -*-
"""
prueba.py - Diagnostico de UHIN: comprueba que todo lo necesario esta instalado y dice que falta.

    python prueba.py              # entorno, biblioteca, ejemplos (compila + Multisim + tests)
    python prueba.py --rapido     # sin Multisim: compilacion, trazado y tests con el motor propio
    python prueba.py --banco      # ademas, ida y vuelta sobre el corpus de disenos reales
    python prueba.py ../examples/02_colpitts.uhin   # uno solo

Criterio de cada ejemplo (el mismo que se exige a un circuito entregado):
avisos 0, solapes 0, cruces 0, sobre cuerpos 0, toques 0, uniones malas 0, sobre rotulos 0,
netlist identico en Multisim y todos los `test` OK con los dos motores (Multisim y el propio).
Con Multisim ademas se compara el punto de operacion de todos los nodos entre los dos motores
sobre el mismo netlist (netlista.py). Al final lista lo que falla y los pendientes conocidos
(seccion "Pendiente" de UHIN.md). Deja el informe en %TEMP%/uhin_prueba/informe.json.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import glob
import json
import os
import subprocess
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import construir_plantillas  # noqa: E402
import uhin  # noqa: E402

SALIDA = os.path.join(os.environ.get("TEMP", AQUI), "uhin_prueba")
CRITERIO = ("solapes", "cruces", "atraviesa", "toques", "uniones_malas", "sobre_rotulos")


def entorno():
    """(nombre, ok, detalle) de lo que necesita UHIN para funcionar."""
    out = []
    out.append(("base vacia de Multisim", os.path.exists(uhin.md.BASE_VACIA), uhin.md.BASE_VACIA))
    out.append(("PowerShell de 32 bits", os.path.exists(r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"), ""))
    try:
        r = subprocess.run(["reg", "query", r"HKCR\MultisimInterface.MultisimApp"], capture_output=True, text=True)
        out.append(("API COM de Multisim registrada", r.returncode == 0, "MultisimInterface.MultisimApp"))
    except Exception as e:
        out.append(("API COM de Multisim registrada", False, str(e)))
    try:
        import numpy  # noqa: F401
        out.append(("numpy (analisis de ondas)", True, ""))
    except ImportError:
        out.append(("numpy (analisis de ondas)", False, "pip install numpy"))
    return out


def biblioteca():
    """Tipos del catalogo sin plantilla y plantillas con problemas."""
    P = uhin.cargar_plantillas()
    faltan = [k for k in construir_plantillas.CATALOGO if k not in P]
    malas = []
    for k, p in P.items():
        if k.startswith("__"):
            continue
        nombres = [q["nombre"] for q in p["pines"]]
        if len(nombres) != len(set(nombres)):
            malas.append("%s: pines repetidos" % k)
        if any("dir" not in q for q in p["pines"]):
            malas.append("%s: pin sin direccion" % k)
    for k in ("__nodo__", "__nodo0__"):
        if k not in P:
            malas.append("falta la plantilla de nodo %s" % k)
    return len([k for k in P if not k.startswith("__")]), faltan, malas


def pendientes():
    """Lineas de la seccion 'Pendiente' de UHIN.md."""
    ruta = os.path.join(AQUI, "..", "docs", "guia_del_lenguaje.md")
    out, dentro = [], False
    with open(ruta, encoding="utf-8") as fh:
        for l in fh:
            if l.startswith("## "):
                dentro = "Pendiente" in l
                continue
            if dentro and l.strip().startswith("- "):
                out.append(l.strip()[2:])
            elif dentro and out and l.startswith("  ") and l.strip():
                out[-1] += " " + l.strip()      # continuacion del mismo punto
    return out


def comparar_op(ms14, prog):
    """Mayor diferencia (V) entre el punto de operacion del motor propio y el de Multisim, mismo netlist."""
    import motor
    import netlista
    import simular
    nl = netlista.netlista(ms14, uhin.nombres_redes(prog))
    nodos = sorted({n for n in nl.nodos.values() if n != "0"})
    propio = motor.op(nl.texto)
    ms = {k.lower(): v for k, v in simular.op(nl.texto, nodos).items()}
    peor = (0.0, None)
    for n in nodos:
        a = float(propio.v(n)[0])
        b = ms.get("v(%s)" % n.lower())
        if b is None:
            continue
        d = abs(a - b)
        if d > peor[0]:
            peor = (d, n)
    return peor, len(nodos)


def probar_ejemplo(ruta, con_multisim):
    nombre = os.path.splitext(os.path.basename(ruta))[0]
    t0 = time.time()
    fila = {"ejemplo": nombre}
    try:
        prog, inf = uhin.compilar(ruta, os.path.join(SALIDA, nombre + ".ms14"), verificar_ms=con_multisim,
                                  imagen=os.path.join(SALIDA, nombre + ".png") if con_multisim else None,
                                  silencioso=True)
    except Exception as e:
        fila.update({"ok": False, "fallas": ["no compila: %s" % e]})
        return fila
    # los mismos test con el motor propio (sin Multisim)
    t1 = time.time()
    propios = uhin.probar(prog, inf["salida"], "propio") if prog.tests else []
    fila["segundos_motor"] = round(time.time() - t1, 1)
    fallas = []
    for k in CRITERIO:
        if inf[k]:
            fallas.append("%s %d" % (k, inf[k]))
    for a in inf["avisos"]:
        fallas.append("aviso: " + a)
    if con_multisim:
        if not inf.get("multisim_ok"):
            fallas += ["Multisim: " + p for p in inf.get("multisim_problemas", [])]
        for t in inf.get("tests", []):
            if not t["ok"]:
                fallas.append("test linea %d (%s) dio %s en Multisim%s" % (t["linea"], t["texto"][5:], t["medido"],
                                                                         (": " + t["nota"]) if t["nota"] else ""))
        try:
            (dif, nodo), nn = comparar_op(inf["salida"], prog)
            fila["op_motores"] = "%d nodos, dif max %.2g V" % (nn, dif)
            if dif > 1e-3:
                fallas.append("punto de operacion: el motor propio difiere de Multisim en %.3g V (nodo %s)" % (dif, nodo))
        except Exception as e:
            fallas.append("no pude comparar el punto de operacion entre motores: %s" % e)
    for d, ok, m, nota in propios:
        if not ok:
            fallas.append("test linea %d (%s) dio %s con el motor propio%s" % (
                d["linea"], d["texto"][5:], uhin._fmt(m, d["tipo"]), (": " + nota) if nota else ""))
    fila.update({
        "ok": not fallas, "fallas": fallas, "segundos": round(time.time() - t0, 1),
        "componentes": inf["componentes"], "cables": inf["cables"], "uniones": inf["uniones"],
        "tests": ("%d/%d" % (sum(1 for t in inf.get("tests", []) if t["ok"]), inf.get("tests_declarados", 0))
                  if con_multisim else "-"),
        "tests_propio": "%d/%d" % (sum(1 for x in propios if x[1]), len(prog.tests)),
    })
    return fila


def ecuaciones_y_simplificador():
    """(que, ok, detalle): H(s) de cada ejemplo con test de frecuencia y el simplificador sobre el 11."""
    import ecuacion
    import simplificar
    out = []
    for ruta in sorted(glob.glob(os.path.join(AQUI, "..", "examples", "*.uhin"))):
        prog = uhin.leer(open(ruta, encoding="utf-8").read())
        pares = sorted({tuple(d["objetivo"].split("/")) for d in prog.tests
                        if d["tipo"] in ("ganancia", "fase", "polo", "q") and "/" in d["objetivo"]})
        if not pares:
            continue
        nombre = os.path.splitext(os.path.basename(ruta))[0]
        try:
            nl = uhin.netlist_directo(prog)
            for sal, ent in pares:
                t = ecuacion.transferencia(nl.texto, sal, ent)
                fs = [d["f"] for d in prog.tests if d.get("f")] or [1e3]
                r = t.reducida(max(fs) * 100, min(fs) / 100)
                out.append(("ecuacion %s %s/%s" % (nombre[:18], sal, ent), r.error_db < 0.5,
                            "orden %d -> %d en la banda (error %.2f dB)" % (len(t.polos), len(r.polos), r.error_db)))
        except Exception as e:
            out.append(("ecuacion %s" % nombre[:18], False, str(e)))
    # el simplificador no puede dejar piezas colgando ni quitar la salida (paso con el C2 del 08)
    ruta8 = os.path.join(AQUI, "..", "examples", "08_oscilador_cristal_pierce.uhin")
    if os.path.exists(ruta8):
        try:
            final, cambios, n0, n1, prob = simplificar.simplificar_texto(open(ruta8, encoding="utf-8").read(),
                                                                         registro=lambda *a: None)
            sal = os.path.join(SALIDA, "08_simple.uhin")
            with open(sal, "w", encoding="utf-8") as fh:
                fh.write(final)
            prog8, inf8 = uhin.compilar(sal, silencioso=True, probar_tests=True, motor="propio")
            ok8 = not inf8["avisos"] and all(t["ok"] for t in inf8["tests"])
            out.append(("simplificar 08 (sin piezas colgando)", ok8, "%d -> %d componentes, avisos %d, tests %d/%d" % (
                n0, n1, len(inf8["avisos"]), sum(1 for t in inf8["tests"] if t["ok"]), len(inf8["tests"]))))
        except Exception as e:
            out.append(("simplificar 08 (sin piezas colgando)", False, str(e)))
    ruta = os.path.join(AQUI, "..", "examples", "11_filtro_para_simplificar.uhin")
    if os.path.exists(ruta):
        try:
            final, cambios, n0, n1, prob = simplificar.simplificar_texto(open(ruta, encoding="utf-8").read(),
                                                                         registro=lambda *a: None)
            sal = os.path.join(SALIDA, "11_simple.uhin")
            with open(sal, "w", encoding="utf-8") as fh:
                fh.write(final)
            ok_t, tot = simplificar.verificar(sal, registro=lambda *a: None)
            out.append(("simplificar 11_filtro_para_simplificar", n1 <= n0 - 3 and ok_t == tot,
                        "%d -> %d componentes, tests %d/%d" % (n0, n1, ok_t, tot)))
        except Exception as e:
            out.append(("simplificar 11_filtro_para_simplificar", False, str(e)))
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    os.makedirs(SALIDA, exist_ok=True)
    rapido = "--rapido" in sys.argv
    sueltos = [a for a in sys.argv[1:] if not a.startswith("--")]
    informe = {"fecha": time.strftime("%Y-%m-%d %H:%M"), "falta": []}

    print("== 1. Entorno")
    for nombre, ok, det in entorno():
        print("  %-34s %s %s" % (nombre, "OK" if ok else "FALTA", det if not ok else ""))
        if not ok:
            informe["falta"].append("entorno: %s %s" % (nombre, det))

    print("== 2. Biblioteca de plantillas")
    n, faltan, malas = biblioteca()
    print("  %d tipos; sin plantilla: %s" % (n, ", ".join(faltan) or "ninguno"))
    for m in malas:
        print("  problema:", m)
    informe["falta"] += ["plantilla: %s (no hay diseno de origen)" % k for k in faltan]
    informe["falta"] += ["plantilla: " + m for m in malas]

    print("== 3. Ejemplos%s" % (" (sin Multisim)" if rapido else ""))
    rutas = sueltos or sorted(glob.glob(os.path.join(AQUI, "..", "examples", "*.uhin")))
    filas = []
    for r in rutas:
        f = probar_ejemplo(r, not rapido)
        filas.append(f)
        print("  %-28s %-6s comp %-3s cables %-3s tests Multisim %-5s propio %-5s (%4s s)  %s" % (
            f["ejemplo"][:28], "OK" if f["ok"] else "FALLA", f.get("componentes", "-"), f.get("cables", "-"),
            f.get("tests", "-"), f.get("tests_propio", "-"), f.get("segundos_motor", "-"), f.get("op_motores", "")))
        for x in f["fallas"]:
            print("      -", x)
            informe["falta"].append("%s: %s" % (f["ejemplo"], x))
    informe["ejemplos"] = filas

    if not sueltos:
        print("== 4. Ecuaciones y simplificador (motor propio)")
        for linea, ok, det in ecuaciones_y_simplificador():
            print("  %-46s %s %s" % (linea, "OK" if ok else "FALLA", det))
            if not ok:
                informe["falta"].append("%s: %s" % (linea, det))

    if "--banco" in sys.argv:
        print("== 5. Banco de disenos reales (puede tardar 15 min)")
        r = subprocess.run([sys.executable, os.path.join(AQUI, "banco_pruebas.py"), "--salida",
                            os.path.join(SALIDA, "banco")], capture_output=True, text=True)
        resumen = [l for l in r.stdout.splitlines() if l.startswith("resumen:")]
        print("  " + (resumen[-1] if resumen else r.stdout[-500:]))
        informe["banco"] = resumen[-1] if resumen else None

    print("== Pendientes conocidos (UHIN.md)")
    for p in pendientes():
        print("  -", p)
    informe["pendientes"] = pendientes()

    print("== Resultado")
    ok = sum(1 for f in filas if f["ok"])
    print("  ejemplos %d/%d OK; %d cosas por resolver (ademas de los pendientes conocidos)" % (
        ok, len(filas), len(informe["falta"])))
    with open(os.path.join(SALIDA, "informe.json"), "w", encoding="utf-8") as fh:
        json.dump(informe, fh, ensure_ascii=False, indent=1)
    print("  informe:", os.path.join(SALIDA, "informe.json"))
    return 0 if ok == len(filas) and not informe["falta"] else 1


if __name__ == "__main__":
    sys.exit(main())
