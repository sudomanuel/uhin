# -*- coding: utf-8 -*-
"""
cosechar.py - Trae de la base de datos de Multisim un componente que ningun diseno tiene.

    python cosechar.py Misc CRYSTAL "HC-49/U_5MHz"
    python cosechar.py Transistors JFET_N J310
    python cosechar.py --en circuito.ms14 D1 Transistors JFET_N J310 [salida.ms14]

Abre un ejemplo de NI con un diodo (anfitrion), le pide a Multisim por la API COM que
reemplace ese diodo por la pieza pedida (ReplaceComponent) y guarda el resultado en
tools/cosecha/. construir_plantillas.py busca primero ahi, asi que basta agregar la pieza
a su CATALOGO y reconstruir.

Notas (comprobado el 2026-10-05):
- Se usa VBScript (cscript de 32 bits): el enlazador COM de PowerShell cae con una
  violacion de acceso en esta llamada.
- ReplaceComponent no acepta resistencias, capacitores ni inductores como pieza a
  reemplazar ("does not support RLC's"): por eso el anfitrion es un diodo.
- Sobre un archivo generado por UHIN la llamada tira a Multisim; sobre un archivo guardado
  por Multisim funciona. Por eso `--en` (reemplazar una pieza de cualquier circuito, tambien
  de uno hecho con UHIN) primero lo hace volver a guardar por Multisim (multisim_com.normalizar).
  La pieza a reemplazar no puede ser R, L ni C.
- Los nombres de grupo y familia son los de la base (Misc/CRYSTAL, Transistors/JFET_N...);
  los nombres de piezas se pueden buscar en
  C:\\ProgramData\\National Instruments\\Circuit Design Suite\\14.0\\database\\MSCOMP_S.PRD.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import glob
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

AQUI = os.path.dirname(os.path.abspath(__file__))
COSECHA = os.path.join(AQUI, "cosecha")
CSCRIPT = r"C:\Windows\SysWOW64\cscript.exe"
ANFITRION = "FullWaveVoltageConverter.ms14"     # ejemplo de NI con el diodo D1

_VBS = r'''On Error Resume Next
Set app = CreateObject("MultisimInterface.MultisimApp")
app.Connect
Set c = app.OpenFile("{anfitrion}")
c.ReplaceComponent "{refdes}", "", 0, "{grupo}", "{familia}", "{nombre}", ""
If Err.Number <> 0 Then
  WScript.Echo "ERROR " & Err.Description & " / " & app.LastErrorMessage
Else
  c.SaveAs "{salida}"
  If Err.Number <> 0 Then WScript.Echo "ERROR al guardar: " & app.LastErrorMessage Else WScript.Echo "OK"
End If
app.Disconnect
'''


def anfitrion():
    for r in glob.glob(r"C:\Users\Public\Documents\National Instruments\Circuit Design Suite 14.0\samples\**\%s"
                       % ANFITRION, recursive=True):
        return r
    raise RuntimeError("no encuentro el ejemplo anfitrion %s" % ANFITRION)


def reemplazar(archivo, refdes, grupo, familia, nombre, salida, normalizar=True):
    """Multisim reemplaza la pieza `refdes` de `archivo` por grupo/familia/nombre de su base y
    guarda en `salida`. Con normalizar=True el archivo se vuelve a guardar antes por Multisim."""
    import multisim_com
    archivo, salida = os.path.abspath(archivo), os.path.abspath(salida)
    if normalizar:
        archivo = multisim_com.normalizar(archivo, os.path.join(tempfile.mkdtemp(prefix="cosecha_"),
                                                                os.path.basename(archivo)))
    vbs = os.path.join(tempfile.mkdtemp(prefix="cosecha_"), "c.vbs")
    with open(vbs, "w", encoding="cp1252") as fh:
        fh.write(_VBS.format(anfitrion=archivo, refdes=refdes, grupo=grupo, familia=familia, nombre=nombre,
                             salida=salida))
    r = subprocess.run([CSCRIPT, "//nologo", vbs], capture_output=True, text=True, timeout=240)
    msg = (r.stdout + r.stderr).strip()
    if not msg.startswith("OK") or not os.path.exists(salida):
        raise RuntimeError("Multisim no pudo poner %s/%s/%s en %s: %s" % (grupo, familia, nombre, refdes, msg))
    return salida


def cosechar(grupo, familia, nombre):
    os.makedirs(COSECHA, exist_ok=True)
    salida = os.path.join(COSECHA, "%s_%s.ms14" % (familia, re.sub(r"[^A-Za-z0-9.]+", "_", nombre)))
    return reemplazar(anfitrion(), "D1", grupo, familia, nombre, salida, normalizar=False)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) >= 7 and sys.argv[1] == "--en":
        _, _, arch, ref, gr, fa, no = sys.argv[:7]
        sal = sys.argv[7] if len(sys.argv) > 7 else os.path.splitext(arch)[0] + "_%s.ms14" % ref
        print(reemplazar(arch, ref, gr, fa, no, sal))
        sys.exit(0)
    if len(sys.argv) != 4:
        print(__doc__)
        sys.exit(1)
    print(cosechar(*sys.argv[1:]))
