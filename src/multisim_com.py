# -*- coding: utf-8 -*-
"""
multisim_com.py - Maneja NI Multisim 14 sin pantalla, por su API de automatizacion COM.

Multisim registra MultisimInterface.MultisimApp (MSInterface.dll, servidor COM de
32 bits). Un Python de 64 bits no puede cargarlo, asi que este modulo arma un
script y lo ejecuta en el PowerShell de 32 bits (SysWOW64). Cada sesion abre una
instancia nueva y oculta de Multisim: no toca la que el usuario tenga abierta.

    from multisim_com import revisar
    r = revisar("circuito.ms14", imagen="circuito.png", netlist="netlist.txt",
                dc=["V(1)", "V(2)"])
    r["componentes"]   # ['C1', 'Q1', 'R1', ...]
    r["red"]           # {'0': [('R3','2'), ...], '1': [...]}  (del reporte de netlist)
    r["dc"]            # {'V(1)': 12.0, ...}

Si un archivo hace que Multisim muestre un dialogo modal (archivo danado), la
sesion se corta por tiempo y se cierran solo las instancias que abrio esta sesion.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import json
import os
import re
import subprocess
import sys
import shutil
import tempfile
import time

PS32 = r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"

_PLANTILLA = r'''
$ErrorActionPreference = "Stop"
$res = @{ ok = $false; pasos = @() }
function Paso($t) {
    $script:res.pasos += $t
    $script:res | ConvertTo-Json -Depth 5 | Out-File -Encoding utf8 __SALIDA__
}
try {
    $app = New-Object -ComObject MultisimInterface.MultisimApp
    $app.Connect()
    Paso "conectado"
    try {
        $c = $app.OpenFile(__ARCHIVO__)
        $res.circuito = $c.CircuitName
        $res.componentes = @($c.EnumComponents(0))
        Paso "abierto"
        $rlc = @{}
        foreach ($n in @($c.EnumComponents(1))) { try { $rlc[$n] = $c.RLCValue($n) } catch {} }
        $res.rlc = $rlc
        Paso "rlc"
        if (__IMAGEN__ -ne "") { $c.GetCircuitImage(0, __IMAGEN__) | Out-Null; Paso "imagen" }
__VALORES__
__GUARDAR__
        if (__NETLIST__ -ne "") { $c.ReportNetlist($false, 0, __NETLIST__) | Out-Null; Paso "netlist" }
__DC__
        $res.ok = $true
        Paso "fin"
    } catch {
        $res.error = $_.Exception.Message
        try { $res.error_multisim = $app.LastErrorMessage } catch {}
        Paso "error"
    }
    try { $app.Disconnect() } catch {}
} catch {
    $res.error = $_.Exception.Message
    Paso "error"
}
'''


def _q(s):
    """Cadena literal de PowerShell (comillas simples)."""
    return "'" + str(s).replace("'", "''") + "'"


def _pids_multisim():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq multisim.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return set()
    return {int(m.group(1)) for m in re.finditer(r'"multisim\.exe","(\d+)"', out, re.I)}


def leer_netlist(ruta):
    """Reporte de netlist de Multisim (texto de columnas fijas) -> {red: [(componente, pin), ...]}.

    Las columnas se leen por la posicion de los titulos (Net, Sheet, Component, Pin): el
    nombre de la hoja puede tener espacios y partirse en varias lineas.
    """
    red = {}
    with open(ruta, encoding="utf-8", errors="replace") as fh:
        lineas = fh.read().splitlines()
    cab = next((l for l in lineas if l.startswith("Net") and "Component" in l and "Pin" in l), None)
    if cab is None:
        return red
    c_comp, c_pin = cab.index("Component"), cab.index("Pin")
    c_hoja = cab.index("Sheet")
    for ln in lineas:
        if not ln.strip() or ln.startswith(("Net", "Netlist", "-")) or ln[:c_hoja].strip() == "":
            continue
        nombre = ln[:c_hoja].strip()
        comp = ln[c_comp:c_pin].strip()
        pin = ln[c_pin:].strip()
        if nombre and comp:
            red.setdefault(nombre, []).append((comp, pin))
    return red


def normalizar(archivo, salida=None, espera=240):
    """Multisim abre `archivo` y lo vuelve a guardar en su forma canonica (por defecto encima).

    Un .ms14 de UHIN abre y simula bien, pero algunas llamadas de la API (ReplaceComponent)
    solo funcionan sobre un archivo que Multisim ya guardo una vez. -> ruta normalizada
    """
    archivo = os.path.abspath(archivo)
    salida = os.path.abspath(salida or archivo)
    tmp = os.path.join(tempfile.mkdtemp(prefix="msnorm_"), os.path.basename(salida))
    r = revisar(archivo, guardar_como=tmp, espera=espera)
    if not os.path.exists(tmp):
        raise RuntimeError("Multisim no pudo volver a guardar %s: %s" % (archivo, r.get("error") or r))
    shutil.move(tmp, salida)
    return salida


def revisar(archivo, imagen=None, netlist=None, dc=None, valores=None,
            guardar_como=None, espera=240, intentos=3):
    """revisar_una con reintentos: con algunas piezas cosechadas (el AD633) la API de 32 bits a
    veces se cae al abrir el archivo y a la vuelta siguiente abre bien."""
    r = {}
    for _ in range(intentos):
        r = revisar_una(archivo, imagen, netlist, dc, valores, guardar_como, espera)
        if not str(r.get("error", "")).startswith("PowerShell se cayo"):
            break
        time.sleep(2)
    return r


def revisar_una(archivo, imagen=None, netlist=None, dc=None, valores=None,
                guardar_como=None, espera=240):
    """Abre `archivo` en una instancia oculta de Multisim y devuelve lo que pudo leer.

    imagen       ruta .png para la captura del esquema (GetCircuitImage)
    netlist      ruta .txt para el reporte de netlist; se lee y va en r["red"]
    dc           lista de salidas para el punto de operacion, p. ej. ["V(1)", "I(Q1[IC])"]
    valores      {"R1": 91e3, ...} valores RLC a fijar antes de guardar
    guardar_como ruta .ms14: Multisim reescribe el archivo en su forma canonica
    """
    archivo = os.path.abspath(archivo)
    tmp = tempfile.mkdtemp(prefix="mscom_")
    salida = os.path.join(tmp, "res.json")
    net = os.path.abspath(netlist) if netlist else (os.path.join(tmp, "netlist.txt"))
    img = os.path.abspath(imagen) if imagen else ""
    bloque_valores = ""
    if valores:
        bloque_valores = "\n".join("        $c.RLCValue(%s) = %r" % (_q(k), float(v)) for k, v in valores.items())
        bloque_valores += '\n        Paso "valores"'
    bloque_dc = ""
    if dc:
        arr = "[string[]]@(" + ", ".join(_q(x) for x in dc) + ")"
        bloque_dc = ("        $r = $c.DoDCOperatingPoint(%s)\n"
                     "        $res.dc = @($r)\n"
                     "        $res.dc_nombres = %s\n"
                     '        Paso "dc"' % (arr, arr))
    bloque_guardar = ""
    if guardar_como:
        bloque_guardar = '        $c.SaveAs(%s) | Out-Null\n        Paso "guardado"' % _q(os.path.abspath(guardar_como))
    script = (_PLANTILLA.replace("__ARCHIVO__", _q(archivo))
              .replace("__NETLIST__", _q(net)).replace("__IMAGEN__", _q(img))
              .replace("__VALORES__", bloque_valores).replace("__DC__", bloque_dc)
              .replace("__GUARDAR__", bloque_guardar).replace("__SALIDA__", _q(salida)))
    ps1 = os.path.join(tmp, "sesion.ps1")
    with open(ps1, "w", encoding="utf-8-sig") as fh:
        fh.write(script)
    antes = _pids_multisim()
    t0 = time.time()
    try:
        proc = subprocess.run([PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1],
                              capture_output=True, text=True, timeout=espera)
    except subprocess.TimeoutExpired:
        for pid in _pids_multisim() - antes:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        return {"ok": False, "error": "Multisim no respondio en %d s (dialogo modal?)" % espera,
                "segundos": round(time.time() - t0, 1)}
    if not os.path.exists(salida):
        return {"ok": False, "error": "la sesion no dejo resultado", "segundos": round(time.time() - t0, 1),
                "salida": (proc.stdout + proc.stderr)[-3000:]}
    with open(salida, encoding="utf-8-sig") as fh:
        r = json.load(fh)
    if "fin" not in r.get("pasos", []) and "error" not in r:
        r["error"] = "PowerShell se cayo despues de: " + ", ".join(r.get("pasos", []))
        r["ok"] = False
        for pid in _pids_multisim() - antes:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    r["segundos"] = round(time.time() - t0, 1)
    if r.get("dc") is not None:
        r["dc"] = dict(zip(r.pop("dc_nombres"), r["dc"]))
    if os.path.exists(net):
        r["red"] = leer_netlist(net)
    return r


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        print("uso: python multisim_com.py circuito.ms14 [captura.png]")
        sys.exit(1)
    res = revisar(sys.argv[1], imagen=sys.argv[2] if len(sys.argv) > 2 else None)
    print(json.dumps(res, ensure_ascii=False, indent=1))
