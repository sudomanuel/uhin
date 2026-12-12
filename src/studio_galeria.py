"""Galeria de ejemplos de UHIN Studio: una tarjeta por ejemplo con su esquema, su ficha y su estado.

Al abrirse cada tarjeta muestra la miniatura del esquema guardado, el titulo, las piezas por tipo y las pruebas
declaradas. "Revisar todo" recompila cada ejemplo en una carpeta temporal, compara el .ms14 con el guardado
(galeria.canon) y mide sus pruebas con el motor propio; la tarjeta pasa a verde o rojo a medida que termina y una
barra muestra el avance. Doble clic en una tarjeta: abre el ejemplo en el editor.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""
import os
import re
import tempfile
import threading
import tkinter as tk
from tkinter import ttk

import galeria

VERDE, ROJO, GRIS, AZUL = "#16a34a", "#d93025", "#6b7280", "#2563eb"


class Galeria(tk.Toplevel):
    def __init__(self, app, carpeta=None):
        super().__init__(app)
        self.app, self.carpeta = app, carpeta or galeria.EJEMPLOS
        self.title("Galeria de ejemplos")
        self.geometry("%dx%d" % (int(1320 * max(1.0, self.winfo_fpixels("1i") / 96.0)), int(860 * max(1.0, self.winfo_fpixels("1i") / 96.0))))
        self.configure(bg="#f3f4f6")
        f = app.f
        cab = tk.Frame(self, bg="#f3f4f6", padx=14, pady=10); cab.pack(fill="x")
        tk.Label(cab, text="Galeria de ejemplos", font=f["h2"], bg="#f3f4f6").pack(side="left")
        self.resumen = tk.Label(cab, text="", font=f["h3"], bg="#f3f4f6", fg=GRIS); self.resumen.pack(side="left", padx=16)
        self.boton = ttk.Button(cab, text="Revisar todo: recompilar y medir", command=self.revisar_todo)
        self.boton.pack(side="right")
        self.barra = ttk.Progressbar(cab, length=220, mode="determinate"); self.barra.pack(side="right", padx=10)
        cuerpo = tk.Frame(self, bg="#f3f4f6"); cuerpo.pack(fill="both", expand=True)
        self.c = tk.Canvas(cuerpo, bg="#f3f4f6", highlightthickness=0)
        sb = ttk.Scrollbar(cuerpo, orient="vertical", command=self.c.yview)
        self.c.configure(yscrollcommand=sb.set)
        self.c.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        self.rejilla = tk.Frame(self.c, bg="#f3f4f6")
        self.c.create_window(0, 0, window=self.rejilla, anchor="nw")
        self.rejilla.bind("<Configure>", lambda e: self.c.configure(scrollregion=self.c.bbox("all")))
        self.bind_all("<MouseWheel>", lambda e: self.c.yview_scroll(-e.delta // 120, "units") if self.winfo_exists() else None)
        self.tmp = tempfile.mkdtemp(prefix="uhin_galeria_")
        self.mini = os.path.join(self.tmp, "miniaturas"); os.makedirs(self.mini, exist_ok=True)
        self.tarjetas, self.imagenes = {}, {}
        self.s = max(1.0, self.winfo_fpixels("1i") / 96.0)      # escala de la pantalla (125 %, 150 %...)
        self.vacia = tk.PhotoImage(width=int(385 * self.s), height=int(200 * self.s))
        self.archivos = galeria.ejemplos(self.carpeta)
        for i, ruta in enumerate(self.archivos):
            self._tarjeta(i, ruta)
        self.resumen.configure(text=f"{len(self.archivos)} ejemplos · pulsa Revisar todo para recompilarlos y medirlos")
        threading.Thread(target=self._miniaturas, daemon=True).start()

    # ---- tarjetas
    def _tarjeta(self, i, ruta):
        f = self.app.f
        texto = open(ruta, encoding="utf-8").read()
        titulo, desc = galeria.cabecera(texto)
        base = os.path.splitext(os.path.basename(ruta))[0]
        n_tests = sum(1 for l in texto.splitlines() if re.match(r"\s*test\b", l))
        s = self.s
        ancho, wl = int(410 * s), int(385 * s)
        marco = tk.Frame(self.rejilla, bg="white", highlightthickness=3, highlightbackground="#d1d5db", padx=10, pady=8,
                         width=ancho)
        marco.grid(row=i // 3, column=i % 3, padx=10, pady=10, sticky="n")
        img = tk.Label(marco, bg="white", text="dibujando...", fg=GRIS, image=self.vacia, compound="center")
        img.pack(fill="x")
        tk.Label(marco, text=f"{base[:2]}  {titulo}", font=f["h3"], bg="white", anchor="w", wraplength=wl,
                 justify="left").pack(fill="x", pady=(6, 0))
        tk.Label(marco, text=desc[:150] + ("..." if len(desc) > 150 else ""), font=f["n"], fg=GRIS, bg="white", anchor="w",
                 wraplength=wl, justify="left").pack(fill="x")
        ficha = tk.Label(marco, text=f"{n_tests} pruebas declaradas", font=f["n"], bg="white", fg=GRIS, anchor="w",
                         justify="left", wraplength=wl)
        ficha.pack(fill="x", pady=(4, 0))
        estado = tk.Label(marco, text="", font=f["h3"], bg="white", anchor="w", justify="left", wraplength=wl)
        estado.pack(fill="x")
        pruebas = tk.Label(marco, text="", font=f["n"], bg="white", anchor="w", justify="left", wraplength=wl)
        pruebas.pack(fill="x")
        for w in (marco, img):
            w.bind("<Double-Button-1>", lambda e, r=ruta: self.app.abrir_ejemplo(r))
        self.tarjetas[ruta] = dict(marco=marco, img=img, ficha=ficha, estado=estado, pruebas=pruebas)

    def _miniaturas(self):
        for ruta in self.archivos:
            ms = os.path.splitext(ruta)[0] + ".ms14"
            if not os.path.exists(ms): continue
            try:
                png = galeria.miniatura(ms, os.path.join(self.mini, os.path.basename(ms) + ".png"), ancho=int(385 * self.s))
                self.app.cola.put(lambda r=ruta, p=png: self._poner_imagen(r, p))
            except Exception as e:
                self.app.cola.put(lambda r=ruta, e=e: self.tarjetas[r]["img"].configure(text=f"sin dibujo: {e}"))

    def _poner_imagen(self, ruta, png):
        if not self.winfo_exists(): return
        from PIL import Image, ImageTk
        im = Image.open(png); im.thumbnail((int(385 * self.s), int(200 * self.s)))
        self.imagenes[ruta] = ImageTk.PhotoImage(im)
        self.tarjetas[ruta]["img"].configure(image=self.imagenes[ruta], text="")

    # ---- revision
    def revisar_todo(self):
        self.boton.configure(state="disabled")
        self.barra.configure(maximum=len(self.archivos), value=0)
        for t in self.tarjetas.values():
            t["marco"].configure(highlightbackground=AZUL); t["estado"].configure(text="en cola", fg=GRIS)
        threading.Thread(target=self._trabajo, daemon=True).start()

    def _trabajo(self):
        res = []
        for k, ruta in enumerate(self.archivos):
            self.app.cola.put(lambda r=ruta: self.tarjetas[r]["estado"].configure(text="recompilando y midiendo...", fg=AZUL))
            r = galeria.revisar(ruta, self.tmp)
            res.append(r)
            self.app.cola.put(lambda r=r, k=k: self._mostrar(r, k + 1))
        self.app.cola.put(lambda: self._final(res))

    def _mostrar(self, r, n):
        if not self.winfo_exists(): return
        t = self.tarjetas[r["uhin"]]
        e = galeria.estado(r)
        t["marco"].configure(highlightbackground=VERDE if e == "ok" else ROJO)
        piezas = ", ".join(galeria.nombre(k, v) for k, v in r["piezas"].items())
        t["ficha"].configure(text=f"{piezas}\n{r.get('componentes', 0)} piezas · {r.get('redes', 0)} redes · "
                                  f"{r.get('cables', 0)} cables · hoja {r.get('hoja', '?')} · {r.get('cruces', 0)} cruces · "
                                  f"{r['segundos']} s")
        if r.get("error"):
            t["estado"].configure(text="✖  " + r["error"][:120], fg=ROJO)
        else:
            rep = r.get("reproducible")
            t["estado"].configure(text=("✔  se reproduce igual" if rep else f"✖  {r['diferencias']} lineas distintas"
                                        if rep is False else "sin .ms14 guardado"), fg=VERDE if rep else ROJO)
        lineas = [f"{'✔' if x['ok'] else '✖'} {re.sub(r'^test ', '', x['texto']).split(' tran ')[0][:40]}  →  {x['medido']}"
                  for x in r["tests"]]
        n_ok = sum(x["ok"] for x in r["tests"])
        t["pruebas"].configure(text=(f"pruebas {n_ok}/{len(r['tests'])}\n" + "\n".join(lineas[:4])) if lineas else "",
                               fg=VERDE if n_ok == len(r["tests"]) else ROJO)
        self.barra.configure(value=n)

    def _final(self, res):
        if not self.winfo_exists(): return
        ok = sum(galeria.estado(r) == "ok" for r in res)
        n_t = sum(len(r["tests"]) for r in res); n_tok = sum(x["ok"] for r in res for x in r["tests"])
        rep = sum(bool(r.get("reproducible")) for r in res)
        sin = sum(r.get("reproducible") is None for r in res)
        self.resumen.configure(text=f"{ok} de {len(res)} ejemplos bien · {rep} se reproducen igual" +
                                    (f" ({sin} sin .ms14 guardado)" if sin else "") + " · "
                                    f"{n_tok} de {n_t} pruebas", fg=VERDE if ok == len(res) else ROJO)
        self.boton.configure(state="normal")
