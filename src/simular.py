# -*- coding: utf-8 -*-
"""
simular.py - Simula un .ms14 con el motor de Multisim, sin pantalla, y devuelve las ondas.

Mecanismo (el del ejemplo oficial "SPICE Command Line" de NI):
  1. netlist: se abre el circuito, se arranca un instante la simulacion para que XSPICE lo
     cargue y el comando `listing` devuelve el netlist SPICE exacto que arma Multisim
     (modelos incluidos). Se limpia y se guarda como .cir.
  2. analisis: en un documento nuevo, DoCommandLine ejecuta un archivo de comandos nutmeg
     (`source netlist.cir`, `save`, `tran`/`ac`, `write-and-destroy-iplot datos.raw`). Es
     ASINCRONO: hay que esperar a que el archivo de datos aparezca y la simulacion pare.
  3. se lee el archivo de datos (ASCII de SPICE) y se miden f0, Vpp, THD.

    python simular.py circuito.ms14 op
    python simular.py circuito.ms14 tran 60u --paso 2n --nodos 3,5 --empujon C1 --csv ondas.csv
    python simular.py circuito.ms14 ac 1k 100M --nodos 5

Los nodos son los del netlist de Multisim (numeros); `nodos_de_uhin()` traduce los
nombres de red de un .uhin a esos numeros con el reporte de netlist.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

from multisim_com import PS32, _pids_multisim  # noqa: E402

_PS_LISTADO = r'''
param([string]$archivo, [string]$cmd, [string]$log, [string]$net)
$app = New-Object -ComObject MultisimInterface.MultisimApp
$app.Connect()
$c = $app.OpenFile($archivo)
try { $c.RunSimulation(0.000001, $true) | Out-Null } catch { "ERROR simulacion: " + $app.LastErrorMessage }
try { $c.StopSimulation() | Out-Null } catch {}
try { $c.DoCommandLine($cmd, $log) | Out-Null } catch { "ERROR listado: " + $app.LastErrorMessage }
Start-Sleep -Milliseconds 500
try { $c.ReportNetlist($false, 0, $net) | Out-Null } catch { "ERROR reporte: " + $app.LastErrorMessage }
try { $app.Disconnect() } catch {}
'''

_PS_ANALISIS = r'''
param([string]$cmd, [string]$log, [string]$raw, [int]$espera)
$app = New-Object -ComObject MultisimInterface.MultisimApp
$app.Connect()
$c = $app.NewFile()
try { $c.DoCommandLine($cmd, $log) | Out-Null } catch { "ERROR comandos: " + $app.LastErrorMessage }
$t0 = Get-Date
$st = -1
while (((Get-Date) - $t0).TotalSeconds -lt $espera) {
  Start-Sleep -Milliseconds 300
  try { $st = $c.SimulationState } catch {}
  if ((Test-Path $raw) -and $st -eq 0) { break }
}
if (-not (Test-Path $raw)) { "ERROR sin datos: " + $app.LastErrorMessage }
try { $app.Disconnect() } catch {}
'''


def _ps(texto, args, espera):
    tmp = tempfile.mkdtemp(prefix="mssim_")
    ps1 = os.path.join(tmp, "s.ps1")
    with open(ps1, "w", encoding="utf-8-sig") as fh:
        fh.write(texto)
    antes = _pids_multisim()
    try:
        r = subprocess.run([PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1] + list(args),
                           capture_output=True, text=True, timeout=espera + 60)
    except subprocess.TimeoutExpired:
        for pid in _pids_multisim() - antes:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        raise RuntimeError("Multisim no respondio")
    errores = [l for l in r.stdout.splitlines() if l.startswith("ERROR")]
    return errores


# ---------------------------------------------------------------- netlist

def _limpiar_listado(log):
    with open(log, encoding="latin-1") as fh:
        lineas = fh.read().splitlines()
    titulo, cartas, vistas = None, [], set()
    for l in lineas:
        m = re.match(r"^\s*(\d+)\s*:\s?(.*)$", l)
        if m:
            clave = (int(m.group(1)), m.group(2).rstrip())
            if clave in vistas:
                continue
            vistas.add(clave)
            t = clave[1]
            if re.match(r"(?i)^\.end\s*$", t):
                continue
            cartas.append(t)
        elif titulo is None and l.strip().startswith("**"):
            titulo = l.strip()
    if not cartas:
        raise RuntimeError("el listado de XSPICE salio vacio (el circuito no se pudo cargar)")
    import motor  # el parche del macromodelo del AD633 (motor.parche_ad633) vale para los dos motores
    return motor.parche_ad633("\n".join([titulo or "* circuito"] + cartas + [".end"]) + "\n")


def netlist(ms14, carpeta=None):
    """(texto del netlist SPICE, ruta del reporte de netlist) del circuito."""
    carpeta = carpeta or tempfile.mkdtemp(prefix="mssim_")
    cmd = os.path.join(carpeta, "listado.txt")
    with open(cmd, "w") as fh:
        fh.write("listing\n")
    log = os.path.join(carpeta, "listado_log.txt")
    rep = os.path.join(carpeta, "reporte.txt")
    for intento in range(3):      # la API de 32 bits a veces se cae al abrir (AD633); se reintenta
        for f in (log, rep):
            if os.path.exists(f):
                os.remove(f)
        err = _ps(_PS_LISTADO, ["-archivo", os.path.abspath(ms14), "-cmd", cmd, "-log", log, "-net", rep], 120)
        if os.path.exists(log) or err:
            break
        time.sleep(2)
    if err and not os.path.exists(log):
        raise RuntimeError("; ".join(err))
    if any("simulacion" in e for e in err):
        raise RuntimeError("Multisim no puede simular el circuito: " + "; ".join(err))
    return _limpiar_listado(log), rep


def nodos_de_uhin(prog, reporte):
    """{nombre de red UHIN: nodo SPICE} comparando los pines con el reporte de netlist."""
    import multisim_com
    red = multisim_com.leer_netlist(reporte)
    por_pin = {}
    for nodo, miembros in red.items():
        for comp, pin in miembros:
            por_pin[(comp, pin)] = nodo
    out = {}
    for r in prog.redes:
        for ref, pin in r.pines:
            if (ref, pin) in por_pin:
                out.setdefault(r.nombre, por_pin[(ref, pin)])
                break
    return out


# ---------------------------------------------------------------- datos

def leer_raw(ruta):
    """Archivo de datos ASCII de SPICE -> {variable: lista}; complejos como (re, im)."""
    with open(ruta, encoding="latin-1") as fh:
        txt = fh.read().splitlines()
    nv = int([l for l in txt if l.startswith("No. Variables")][0].split(":")[1])
    npt = int([l for l in txt if l.startswith("No. Points")][0].split(":")[1])
    complejo = any(l.startswith("Flags") and "complex" in l for l in txt)
    i = txt.index("Variables:")
    nombres = [txt[i + 1 + k].strip().split("\t")[-1].strip() for k in range(nv)]
    j = txt.index("Values:") + 1
    vals = []
    for l in txt[j:]:
        l = l.strip()
        if not l:
            continue
        v = l.split("\t")[-1].strip()
        if complejo:
            re_, im_ = v.split(",")
            vals.append((float(re_), float(im_)))
        else:
            vals.append(float(v))
    datos = {n: [] for n in nombres}
    for p in range(min(npt, len(vals) // nv)):
        for k, n in enumerate(nombres):
            datos[n].append(vals[p * nv + k])
    return datos


def analizar(t, v, desde=None):
    """f0 por cruces interpolados, Vpp, valor medio y THD (armonicos 2-5) desde `desde`."""
    import numpy as np
    t = np.asarray(t)
    v = np.asarray(v)
    if desde is not None:
        sel = t >= desde
        t, v = t[sel], v[sel]
    out = {"vmin": float(v.min()), "vmax": float(v.max()), "vpp": float(v.max() - v.min()),
           "media": float(v.mean())}
    if out["vpp"] < 1e-3:
        out["oscila"] = False
        return out
    x = v - v.mean()
    cr = [t[i] - x[i] * (t[i + 1] - t[i]) / (x[i + 1] - x[i]) for i in range(len(x) - 1) if x[i] < 0 <= x[i + 1]]
    if len(cr) < 3:
        out["oscila"] = False
        return out
    # cruces respecto de la media movil de un periodo: si el nivel DC todavia se mueve (un
    # oscilador que esta arrancando, con milivoltios de amplitud) la media fija sesga los cruces
    periodo = (cr[-1] - cr[0]) / (len(cr) - 1)
    dt = float(np.median(np.diff(t)))
    if dt > 0 and periodo > 4 * dt and t[-1] - t[0] > 6 * periodo:
        tu = np.arange(t[0], t[-1], dt)
        vu = np.interp(tu, t, v)
        w = max(3, int(round(periodo / dt)))
        base = np.convolve(vu, np.ones(w) / w, mode="same")
        xu = (vu - base)[w:-w]
        tt = tu[w:-w]
        cr2 = [tt[i] - xu[i] * (tt[i + 1] - tt[i]) / (xu[i + 1] - xu[i]) for i in range(len(xu) - 1)
               if xu[i] < 0 <= xu[i + 1]]
        if len(cr2) >= 3:
            cr = cr2
    f0 = (len(cr) - 1) / (cr[-1] - cr[0])
    out.update({"oscila": True, "f0": float(f0), "ciclos": len(cr) - 1})
    # THD sobre un numero entero de ciclos, remuestreado uniforme
    t0, t1 = cr[0], cr[-1]
    n = 4096
    tu = np.linspace(t0, t1, n, endpoint=False)
    vu = np.interp(tu, t, v) - v.mean()
    esp = np.abs(np.fft.rfft(vu * np.hanning(n)))
    k1 = len(cr) - 1
    def pico(k):
        lo, hi = max(1, k * k1 - 2), min(len(esp) - 1, k * k1 + 2)
        return float(esp[lo:hi + 1].max())
    a1 = pico(1)
    arm = [pico(k) for k in range(2, 6)]
    out["thd"] = float(math.sqrt(sum(a * a for a in arm)) / a1) if a1 > 0 else None
    return out


# ---------------------------------------------------------------- analisis

def _empujon(net, comp, carpeta_nodos=None):
    """Agrega un pulso de corriente de 10 ns en paralelo con `comp` (arranque de osciladores)."""
    for l in net.splitlines():
        p = l.split()
        if p and p[0].lower() == (comp[0] + comp).lower() or (p and p[0].lower() == comp.lower()):
            n1, n2 = p[1], p[2]
            extra = "iEMPUJON %s %s pulse(0 1m 0 1n 1n 10n 1)" % (n2, n1)
            # solo antes del .end final: un replace de "\n.end" tambien entraba en cada ".ends"
            # de los subcircuitos (y metia otro pulso dentro, p. ej. en el del potenciometro)
            cuerpo = re.sub(r"(?is)\n\.end\s*$", "", net.rstrip() + "\n")
            return cuerpo + "\n" + extra + "\n.end\n", (n1, n2)
    raise KeyError("no encuentro %s en el netlist" % comp)


def correr(net, analisis, nodos, carpeta=None, espera=180):
    """Ejecuta `analisis` (linea nutmeg: 'tran ...' o 'ac ...') sobre el netlist; devuelve los datos."""
    carpeta = carpeta or tempfile.mkdtemp(prefix="mssim_")
    ruta_net = os.path.join(carpeta, "netlist.cir")
    with open(ruta_net, "w") as fh:
        fh.write(net)
    raw = os.path.join(carpeta, "datos.raw")
    if os.path.exists(raw):
        os.remove(raw)
    cmd = os.path.join(carpeta, "comandos.cir")
    # el motor solo reconoce nodos con nombre si van en minusculas ($vcc, no $VCC)
    vars_ = ["$" + n.lower() for n in nodos]
    pagina = "Transient Analysis" if analisis.startswith("tran") else "AC Analysis"
    with open(cmd, "w") as fh:
        fh.write("\n".join([
            'source "%s"' % ruta_net,
            "begin-scope page %s" % pagina,
            "checknodes %d" % len(vars_),
            "save " + " ".join(vars_),
            "iplot " + " ".join(vars_),
            "iplotExt " + " ".join("%s[3 0]" % v for v in vars_),
            "set trtol = 7", "set itl4 = 100", "set convlimit", "set rshunt = 1e+012", "set dynamicdc",
            analisis,
            "if-error end-scope audit-log-show",
            'write-and-destroy-iplot "%s"' % raw,
            "end-scope",
        ]) + "\n")
    log = os.path.join(carpeta, "comandos_log.txt")
    err = _ps(_PS_ANALISIS, ["-cmd", cmd, "-log", log, "-raw", raw, "-espera", str(espera)], espera)
    if not os.path.exists(raw):
        detalle = ""
        if os.path.exists(log):
            with open(log, encoding="latin-1") as fh:
                detalle = fh.read()[-800:]
        raise RuntimeError("la simulacion no dejo datos: %s %s" % ("; ".join(err), detalle))
    return leer_raw(raw)


def tran(net, tstop, paso, nodos, empujon=None, carpeta=None, desde=0.0):
    """Transitorio hasta tstop; guarda desde `desde` (menos datos en simulaciones largas)."""
    if empujon:
        net, _ = _empujon(net, empujon)
    linea = "tran -env-options %g %g %g %g" % (paso, tstop, desde, paso)
    # espera segun el largo (con margen: hasta 1 s por cada 1500 pasos)
    espera = int(max(180, 120 + tstop / paso / 1500.0))
    return correr(net, linea, nodos, carpeta, espera=espera)


def op(net, nodos, carpeta=None):
    d = correr(net, "tran -env-options 1e-012 1e-011 0 1e-012", nodos, carpeta)
    return {k: v[0] for k, v in d.items() if k != "time"}


def ac(net, f0, f1, nodos, puntos=50, carpeta=None):
    return correr(net, "ac dec %d %g %g" % (puntos, f0, f1), nodos, carpeta)


def _tiempo(s):
    import msdiseno
    return msdiseno.numero(s)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser(description="Simula un .ms14 con el motor de Multisim")
    ap.add_argument("ms14")
    ap.add_argument("analisis", choices=["op", "tran", "ac", "netlist"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--paso", default="2n")
    ap.add_argument("--nodos", default="")
    ap.add_argument("--empujon", default=None, help="componente en cuyo paralelo se inyecta un pulso de arranque")
    ap.add_argument("--desde", default=None, help="analizar la onda desde este tiempo")
    ap.add_argument("--csv", default=None)
    a = ap.parse_args()
    t0 = time.time()
    net, rep = netlist(a.ms14)
    if a.analisis == "netlist":
        print(net)
        sys.exit(0)
    nodos = [n for n in a.nodos.split(",") if n] or sorted({x for l in net.splitlines()[1:] if l and l[0].isalpha()
                                                          for x in l.split()[1:3] if x != "0" and not x.startswith("%")})
    if a.analisis == "op":
        print(json.dumps(op(net, nodos), indent=1))
    elif a.analisis == "tran":
        d = tran(net, _tiempo(a.args[0]), _tiempo(a.paso), nodos, a.empujon)
        desde = _tiempo(a.desde) if a.desde else d["time"][-1] * 0.6
        for n in d:
            if n != "time":
                r = analizar(d["time"], d[n], desde)
                print(n, json.dumps({k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.items()}))
        if a.csv:
            with open(a.csv, "w") as fh:
                cols = list(d)
                fh.write(",".join(cols) + "\n")
                for i in range(len(d["time"])):
                    fh.write(",".join("%.9g" % d[c][i] for c in cols) + "\n")
    elif a.analisis == "ac":
        d = ac(net, _tiempo(a.args[0]), _tiempo(a.args[1]), nodos)
        for i in range(0, len(d["frequency"]), max(1, len(d["frequency"]) // 15)):
            f = d["frequency"][i][0]
            print("%12.4g Hz  " % f + "  ".join("%s %8.3f dB" % (n, 20 * math.log10(max(1e-30, math.hypot(*d[n][i]))))
                                               for n in d if n != "frequency"))
    print("(%.1f s)" % (time.time() - t0))
