# -*- coding: utf-8 -*-
"""
ondas.py - Ondas de un .uhin con los dos motores (el propio y el de Multisim), lado a lado y con sus valores.

    python ondas.py vistas.json [--solo propio|multisim] [--vista N] [--remedir]

vistas.json:
  {"circuito": "LAB5/chip/minimo/modulador_am_offset.uhin", "salida": "LAB5/validacion",
   "vistas": [{"nombre": "V3 = 5 V senoidal", "senales": {"SAL": "Canal A: salida", "M": "Canal B: generador"},
               "tran": "3m", "paso": "25n", "desde": "1m", "empujon": "CT", "ventana": "2m", "am": true,
               "con": [], "cambios": [["vac 5 1k", "vac 2 1k"]], "cristal": false}]}

Cada vista es una parte del ensayo: las redes que se miden (las del osciloscopio), el transitorio, los
cambios al .uhin (amplitud del generador, forma de onda...) y los interruptores cerrados (`con`). Por cada
vista deja <salida>/<circuito>_<n>_<vista>.png (motor propio a la izquierda, Multisim a la derecha, cada
senal con su frecuencia, Vpp y media; con "am": la envolvente y m) y suma sus valores a
<salida>/valores_<circuito>.json. "cristal": el motor propio no sigue el crecimiento lento de un cristal: da la
frecuencia por los polos del circuito linealizado y Multisim la onda de regimen.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import json
import math
import os
import re
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import numpy as np  # noqa: E402

COLOR_CANAL = ["#1f4fd1", "#108a10", "#e07000", "#8a1f8a"]      # como los cables: azul, verde, naranja, morado


def _t(s):
    import msdiseno
    return msdiseno.numero(str(s))


def _slug(s):
    s = s.lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n"), ("ω", "w")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:40]


def _si(v, u):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "--"
    a = abs(v)
    if u == "V" and a < 1e-4:
        return "0 V"
    if a == 0:
        return "0 %s" % u
    pref = ((1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"))
    for k, (f, p) in enumerate(pref):
        if a >= f * 0.99995 or k == len(pref) - 1:
            s = ("%#.4g" % (v / f)).rstrip(".")
            if abs(float(s)) >= 1000 and k > 0:
                f, p = pref[k - 1]
                s = ("%#.4g" % (v / f)).rstrip(".")
            return ("%s %s%s" % (s, p, u)).replace(".", ",")


def preparar(circuito, vista, carpeta):
    """(prog, ruta .ms14) del circuito con los cambios de la vista."""
    import uhin
    texto = open(circuito, encoding="utf-8").read()
    for a, b in vista.get("cambios", []):
        nuevo = re.sub(a, b, texto)
        if nuevo == texto:
            raise SystemExit("el cambio %r no encontro nada en %s" % (a, circuito))
        texto = nuevo
    ruta = os.path.join(carpeta, os.path.basename(circuito))
    with open(ruta, "w", encoding="utf-8") as fh:
        fh.write(texto)
    prog, inf = uhin.compilar(ruta, silencioso=True)
    return prog, inf["salida"]


def medir(t, v, desde, am=False):
    import simular
    a = simular.analizar(t, v, desde)
    out = {k: a.get(k) for k in ("f0", "vpp", "media", "vmax", "vmin")}
    if not out["f0"] and out["vpp"] and out["vpp"] > 1e-3:
        # pocos ciclos en la ventana (la modulante de 1 kHz en 2 ms): cruces de subida y de bajada
        tt, vv = np.asarray(t), np.asarray(v)
        sel = tt >= desde
        tt, vv = tt[sel], vv[sel] - vv[sel].mean()
        k = np.where(np.sign(vv[:-1]) != np.sign(vv[1:]))[0]
        cr = tt[k] - vv[k] * (tt[k + 1] - tt[k]) / (vv[k + 1] - vv[k])
        if len(cr) >= 3:
            out["f0"] = float(1.0 / (2 * np.mean(np.diff(cr))))
    if am and a.get("f0"):
        t = np.asarray(t)
        v = np.asarray(v)
        sel = t >= desde
        t, v = t[sel], v[sel] - np.mean(v[sel])
        n = max(int(round(1.0 / a["f0"] / np.median(np.diff(t)))), 2)
        k = len(v) // n
        env = np.abs(v[:k * n]).reshape(k, n).max(axis=1)
        out.update(emax=float(env.max()), emin=float(env.min()),
                   m=float((env.max() - env.min()) / (env.max() + env.min())))
    return out


def correr(motor, prog, ms14, vista):
    """{red: (t, v)} y {red: valores} con un motor ('propio' o 'multisim')."""
    import uhin
    import simular
    import motor as mp
    con = vista.get("con", [])
    T, paso = _t(vista["tran"]), _t(vista["paso"])
    desde = _t(vista.get("desde", 0.7 * T))
    emp = vista.get("empujon")
    m_ = uhin._MotorPropio(prog, ms14, con) if motor == "propio" else uhin._MotorMultisim(prog, ms14, con)
    redes = list(vista["senales"])
    nodos = [uhin._nodo(prog, m_.mapa, r, 0) for r in redes]
    if any(n is None for n in nodos):
        raise SystemExit("no encuentro el nodo de %s" % [r for r, n in zip(redes, nodos) if n is None])
    if vista.get("cristal") and motor == "propio":
        import ecuacion
        sim, x, G, C = mp.linealizar(m_.net)
        N = sim.N
        polos = [p for p in ecuacion.sin_fugas(ecuacion.polos_de(G[:N, :N], C[:N, :N])) if p.imag > 0]
        f_esp = vista["cristal"]
        cerca = [p for p in polos if abs(p.imag / (2 * math.pi) - f_esp) < 0.05 * f_esp]
        p = max(cerca, key=lambda z: z.real)
        val = {r: {"f0": p.imag / (2 * math.pi), "sigma": p.real, "polo": True} for r in redes}
        return None, val
    net = simular._empujon(m_.net, emp)[0] if emp else m_.net
    if motor == "propio":
        r = mp.tran(net, T, paso, empezar=desde * 0.999)
        t = np.asarray(r.eje)
        datos = {red: (t, np.asarray(r.v(n))) for red, n in zip(redes, nodos)}
    else:
        d = simular.correr(net, "tran -env-options %g %g %g %g" % (paso, T, desde * 0.999, paso),
                           [n for n in nodos if n != "0"], espera=1800)
        d = {k.lower(): x for k, x in d.items()}
        t = np.asarray(d["time"])
        datos = {red: (t, np.asarray(d["v(%s)" % n.lower()])) for red, n in zip(redes, nodos)}
    val = {red: medir(t, v, desde, vista.get("am") and i == 0) for i, (red, (t, v)) in enumerate(datos.items())}
    return datos, val


def graficar(titulo, vista, res, salida):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    redes = list(vista["senales"])
    motores = [m for m in ("propio", "multisim") if m in res]
    fig, ejes = plt.subplots(len(redes), len(motores), figsize=(7.2 * len(motores), 2.3 * len(redes) + 1.3),
                             squeeze=False, sharex="col")
    T = _t(vista["tran"])
    ventana = _t(vista.get("ventana", 0)) or None
    for j, mot in enumerate(motores):
        datos, val = res[mot]
        for i, red in enumerate(redes):
            ax = ejes[i][j]
            col = COLOR_CANAL[i % 4]
            v = val[red]
            if datos is None:
                ax.text(0.5, 0.5, "f = %s por los polos del circuito linealizado\n(el motor propio no sigue el "
                        "crecimiento lento del cristal:\nla onda de regimen es la de Multisim)" % _si(v["f0"], "Hz"),
                        ha="center", va="center", transform=ax.transAxes, fontsize=9)
                ax.set_yticks([])
            else:
                t, y = datos[red]
                if ventana:
                    sel = t >= t[-1] - ventana
                    t, y = t[sel], y[sel]
                esc, u = (1e3, "ms") if (t[-1] - t[0]) >= 1e-3 else (1e6, "us")
                ax.plot((t - t[0]) * esc, y, color=col, lw=0.8)
                ax.set_xlabel("t (%s, desde %s)" % (u, _si(t[0], "s")) if i == len(redes) - 1 else "")
                txt = "f = %s   Vpp = %s   media = %s" % (_si(v.get("f0"), "Hz"), _si(v.get("vpp"), "V"),
                                                          _si(v.get("media"), "V"))
                if "m" in v:
                    txt += "\nenvolvente %s ... %s de pico   m = %.3f" % (_si(v["emin"], "V"), _si(v["emax"], "V"), v["m"])
                    ax.axhline(v["emax"] + (v.get("media") or 0), color="0.5", lw=0.5, ls="--")
                    ax.axhline(v["emin"] + (v.get("media") or 0), color="0.5", lw=0.5, ls="--")
                ax.text(0.01, 0.97, txt, transform=ax.transAxes, va="top", fontsize=8.5,
                        bbox=dict(boxstyle="round", fc="white", ec=col, alpha=0.9))
                ax.grid(alpha=0.3)
            ax.set_ylabel("%s (V)" % vista["senales"][red], fontsize=8.5)
            if i == 0:
                ax.set_title("Motor propio (UHIN)" if mot == "propio" else "Multisim 14", fontsize=11)
    fig.suptitle("%s - %s" % (titulo, vista["nombre"]), fontsize=12)
    fig.tight_layout()
    fig.savefig(salida, dpi=110)
    plt.close(fig)


def comparar_valores(res, red):
    """Diferencia relativa propio vs Multisim de f0 y Vpp (en %)."""
    if "propio" not in res or "multisim" not in res:
        return {}
    a, b = res["propio"][1][red], res["multisim"][1][red]
    out = {}
    for k in ("f0", "vpp", "m"):
        if a.get(k) and b.get(k):
            out[k] = 100.0 * (a[k] - b[k]) / b[k]
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    spec = json.load(open(sys.argv[1], encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(sys.argv[1]))
    circuito = os.path.join(base, spec["circuito"]) if not os.path.isabs(spec["circuito"]) else spec["circuito"]
    salida = os.path.join(base, spec["salida"]) if not os.path.isabs(spec["salida"]) else spec["salida"]
    os.makedirs(salida, exist_ok=True)
    solo = sys.argv[sys.argv.index("--solo") + 1] if "--solo" in sys.argv else None
    unica = int(sys.argv[sys.argv.index("--vista") + 1]) if "--vista" in sys.argv else None
    nombre = os.path.splitext(os.path.basename(circuito))[0]
    ruta_val = os.path.join(salida, "valores_%s.json" % nombre)       # uno por circuito: se corren en paralelo
    todos = json.load(open(ruta_val, encoding="utf-8")) if os.path.exists(ruta_val) else {}
    titulo = spec.get("titulo", nombre)
    for k, vista in enumerate(spec["vistas"], 1):
        if unica and k != unica:
            continue
        clave = "%s|%d|%s" % (nombre, k, vista["nombre"])
        previo = todos.get(clave, {})
        res = {}
        if "--remedir" in sys.argv:
            # recalcula los valores y la figura con las ondas guardadas, sin simular
            desde = _t(vista.get("desde", 0.7 * _t(vista["tran"])))
            for mot in ("propio", "multisim"):
                npz = os.path.join(salida, "datos", "%s_%d_%s.npz" % (nombre, k, mot))
                if not os.path.exists(npz):
                    continue
                previo.setdefault("datos_npz", {})[mot] = npz
                previo.setdefault("valores", {})
                z = np.load(npz)
                if "nulo" in z:
                    if mot in previo["valores"]:
                        res[mot] = (None, previo["valores"][mot])
                    else:      # cristal: la frecuencia por los polos se vuelve a calcular
                        carpeta = tempfile.mkdtemp(prefix="ondas_")
                        prog, ms14 = preparar(circuito, vista, carpeta)
                        res[mot] = correr(mot, prog, ms14, vista)
                    continue
                datos = {r: (z["t"], z[r]) for r in vista["senales"]}
                val = {r: medir(z["t"], z[r], desde, vista.get("am") and i == 0) for i, r in enumerate(vista["senales"])}
                res[mot] = (datos, val)
            if not res:
                continue
            png = os.path.join(salida, "%s_%d_%s.png" % (nombre, k, _slug(vista["nombre"])))
            graficar(titulo, vista, res, png)
            previo.update(circuito=os.path.relpath(circuito, base), vista=vista, valores={m: res[m][1] for m in res}, png=png,
                          diferencia={r: comparar_valores(res, r) for r in vista["senales"]})
            todos[clave] = previo
            with open(ruta_val, "w", encoding="utf-8") as fh:
                json.dump(todos, fh, indent=1, ensure_ascii=False, default=float)
            print("remedido %s" % vista["nombre"], flush=True)
            continue
        carpeta = tempfile.mkdtemp(prefix="ondas_")
        prog, ms14 = preparar(circuito, vista, carpeta)
        for mot in ("propio", "multisim"):
            if solo and mot != solo:
                if mot in previo.get("datos_npz", {}):
                    z = np.load(previo["datos_npz"][mot])
                    datos = None if "nulo" in z else {r: (z["t"], z[r]) for r in vista["senales"]}
                    res[mot] = (datos, previo["valores"][mot])
                continue
            t0 = time.time()
            datos, val = correr(mot, prog, ms14, vista)
            res[mot] = (datos, val)
            npz = os.path.join(salida, "datos", "%s_%d_%s.npz" % (nombre, k, mot))
            os.makedirs(os.path.dirname(npz), exist_ok=True)
            if datos is None:
                np.savez_compressed(npz, nulo=np.zeros(1))
            else:
                t = next(iter(datos.values()))[0]
                np.savez_compressed(npz, t=t, **{r: datos[r][1] for r in datos})
            previo.setdefault("datos_npz", {})[mot] = npz
            print("  %s / %s: %s (%.0f s)" % (vista["nombre"], mot, ", ".join(
                "%s f=%s Vpp=%s%s" % (r, _si(v.get("f0"), "Hz"), _si(v.get("vpp"), "V"),
                                      " m=%.3f" % v["m"] if "m" in v else "") for r, v in val.items()), time.time() - t0),
                  flush=True)
        png = os.path.join(salida, "%s_%d_%s.png" % (nombre, k, _slug(vista["nombre"])))
        graficar(titulo, vista, res, png)
        previo.update(circuito=os.path.relpath(circuito, base), vista=vista, png=png,
                      valores={m: res[m][1] for m in res},
                      diferencia={r: comparar_valores(res, r) for r in vista["senales"]})
        todos[clave] = previo
        with open(ruta_val, "w", encoding="utf-8") as fh:
            json.dump(todos, fh, indent=1, ensure_ascii=False, default=float)
        print("%s -> %s" % (vista["nombre"], png), flush=True)


if __name__ == "__main__":
    main()
