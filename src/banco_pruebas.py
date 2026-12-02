# -*- coding: utf-8 -*-
"""
banco_pruebas.py - Ida y vuelta de UHIN sobre disenos reales de Multisim.

Para cada .ms14 del corpus (ejemplos de NI y disenos del usuario) cuyos componentes tengan
plantilla: decompila a UHIN, vuelve a compilar (trazado nuevo) y abre el resultado en
Multisim para comparar el netlist con el pedido. Escribe un resumen en JSON.

    python banco_pruebas.py [--max N] [--salida carpeta]

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import glob
import json
import os
import sys
import time
import traceback

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import construir_plantillas  # noqa: E402
import decompilar_ms  # noqa: E402
import uhin  # noqa: E402


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    maximo = int(sys.argv[sys.argv.index("--max") + 1]) if "--max" in sys.argv else 10 ** 6
    salida = sys.argv[sys.argv.index("--salida") + 1] if "--salida" in sys.argv else os.path.join(
        os.environ.get("TEMP", "."), "banco_uhin")
    os.makedirs(salida, exist_ok=True)
    plantillas = uhin.cargar_plantillas()
    resultados = []
    hechos = 0
    cosecha = os.path.normcase(os.path.join(AQUI, "cosecha"))
    for ruta in construir_plantillas.archivos():
        if hechos >= maximo:
            break
        if os.path.normcase(os.path.abspath(ruta)).startswith(cosecha):
            continue      # contenedores de cosechar.py: la pieza nueva queda encima de otras, no son disenos
        nombre = os.path.splitext(os.path.basename(ruta))[0]
        fila = {"archivo": ruta}
        t0 = time.time()
        try:
            texto, faltan = decompilar_ms.decompilar(ruta, plantillas)
        except Exception as e:
            fila.update({"estado": "no se lee", "error": str(e)[:200]})
            resultados.append(fila)
            continue
        if faltan:
            fila.update({"estado": "sin plantillas", "faltan": sorted({c.familia + "/" + c.nombre for c in faltan})})
            resultados.append(fila)
            continue
        if not uhin.leer(texto).comps:
            # p. ej. una hoja que solo tiene un bloque jerarquico o esta vacia: no hay nada que trazar
            fila.update({"estado": "sin componentes"})
            resultados.append(fila)
            continue
        hechos += 1
        fuente = os.path.join(salida, nombre + ".uhin")
        with open(fuente, "w", encoding="utf-8") as fh:
            fh.write(texto)
        try:
            prog, inf = uhin.compilar(fuente, os.path.join(salida, nombre + ".ms14"), verificar_ms=True,
                                       imagen=os.path.join(salida, nombre + ".png"), silencioso=True)
            fila.update({
                "estado": "ok" if inf.get("multisim_ok") else "diferencias",
                "componentes": inf["componentes"], "cables": inf["cables"], "cruces": inf["cruces"],
                "solapes": inf["solapes"], "atraviesa": inf["atraviesa"], "toques": inf["toques"],
                "problemas": inf.get("multisim_problemas", []), "avisos": inf["avisos"],
            })
        except Exception as e:
            fila.update({"estado": "error", "error": "%s: %s" % (type(e).__name__, str(e)[:300]),
                         "traza": traceback.format_exc()[-800:]})
        fila["segundos"] = round(time.time() - t0, 1)
        resultados.append(fila)
        print("%-45s %-12s %s" % (nombre[:45], fila["estado"], {k: fila[k] for k in ("cruces", "solapes", "toques", "segundos") if k in fila}), flush=True)
        with open(os.path.join(salida, "resumen.json"), "w", encoding="utf-8") as fh:
            json.dump(resultados, fh, ensure_ascii=False, indent=1)
    cuenta = {}
    for f in resultados:
        cuenta[f["estado"]] = cuenta.get(f["estado"], 0) + 1
    print("resumen:", cuenta)


if __name__ == "__main__":
    main()
