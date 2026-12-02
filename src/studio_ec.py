# -*- coding: utf-8 -*-
"""
studio_ec.py - Pestana Ecuacion de UHIN Studio: H(s), polos, ceros y ecuacion diferencial.

Se elige la salida y la entrada (una red, o la fuente AC) y la banda de interes; a la
izquierda sale el texto (H(s) exacta y simbolica, ecuacion diferencial, polos con su f0 y Q,
ceros, y la forma reducida en la banda), a la derecha el Bode de H exacta y de la reducida.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import math
import threading
import traceback
import tkinter as tk
from tkinter import ttk

import numpy as np

import analisis
import ecuacion
import motor

FUENTE = "(fuente AC)"


class Ecuacion(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.ms14 = self.prog = None
        self.texto_net = None
        b = ttk.Frame(self, padding=(4, 3))
        b.pack(fill="x")
        ttk.Label(b, text="Salida").pack(side="left")
        self.sal = ttk.Combobox(b, width=10, state="readonly")
        self.sal.pack(side="left", padx=(2, 8))
        ttk.Label(b, text="entrada").pack(side="left")
        self.ent = ttk.Combobox(b, width=12, state="readonly")
        self.ent.pack(side="left", padx=(2, 8))
        ttk.Label(b, text="banda").pack(side="left")
        self.f0 = ttk.Entry(b, width=8)
        self.f0.pack(side="left", padx=2)
        ttk.Label(b, text="a").pack(side="left")
        self.f1 = ttk.Entry(b, width=8)
        self.f1.pack(side="left", padx=2)
        self.boton = ttk.Button(b, text="Calcular  F9", command=self.calcular)
        self.boton.pack(side="left", padx=8)
        self.estado = ttk.Label(b, text="")
        self.estado.pack(side="left")
        cuerpo = ttk.PanedWindow(self, orient="horizontal")
        cuerpo.pack(fill="both", expand=True)
        izq = ttk.Frame(cuerpo)
        self.txt = tk.Text(izq, wrap="none", font=app.fuente_chica, bg="#fbfbf7", borderwidth=0, padx=8, pady=6)
        ys = ttk.Scrollbar(izq, orient="vertical", command=self.txt.yview)
        xs = ttk.Scrollbar(izq, orient="horizontal", command=self.txt.xview)
        self.txt.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.txt.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        izq.rowconfigure(0, weight=1)
        izq.columnconfigure(0, weight=1)
        self.txt.tag_configure("tit", font=app.f["h3"])
        cuerpo.add(izq, weight=3)
        self.der = ttk.Frame(cuerpo)
        cuerpo.add(self.der, weight=2)
        self.fig = self.canvas = None
        self._escribir([("Compila (F5) y pulsa Calcular (F9): la ecuacion sale del circuito linealizado en su "
                         "punto de operacion, sin Multisim.", None)])

    def _escribir(self, lineas):
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        for l, tag in lineas:
            self.txt.insert("end", l + "\n", (tag,) if tag else ())
        self.txt.configure(state="disabled")

    def preparar(self, ms14, prog):
        self.ms14, self.prog = ms14, prog
        self.texto_net = None
        redes = sorted({r.nombre for r in prog.redes if r.nombre.upper() not in ("0", "GND", "MASA", "TIERRA")})
        self.sal["values"] = redes
        self.ent["values"] = [FUENTE] + redes
        par = next((d["objetivo"].split("/") for d in prog.tests if d["tipo"] in ("ganancia", "fase", "polo", "q")
                    and "/" in d["objetivo"]), None)
        if par:
            self.sal.set(par[0])
            self.ent.set(par[1])
        elif redes:
            self.sal.set(redes[-1])
            self.ent.set(FUENTE)
        fs = [d["f"] for d in prog.tests if d.get("f")]
        sims = [s for s in getattr(prog, "sims", []) if s["tipo"] == "ac"]
        if sims:
            lo, hi = sims[0]["f0"], sims[0]["f1"]
        elif fs:
            lo, hi = min(fs) / 100.0, max(fs) * 100.0
        else:
            lo, hi = 10.0, 10e6
        for e, v in ((self.f0, lo), (self.f1, hi)):
            e.delete(0, "end")
            e.insert(0, analisis.spice(v))

    def calcular(self):
        if not self.ms14:
            self._escribir([("Compila primero (F5).", None)])
            return
        sal, ent = self.sal.get(), self.ent.get()
        if not sal:
            return
        try:
            lo = motor.valor(self.f0.get().replace(",", "."))
            hi = motor.valor(self.f1.get().replace(",", "."))
        except motor.ErrorMotor as e:
            self.estado.configure(text="banda invalida: %s" % e)
            return
        estados = self.app.v_sim.estados()          # la misma posicion de los interruptores
        if estados != getattr(self, "_estados", {}):
            self.texto_net = None
        self._estados = estados
        self.boton.configure(state="disabled")
        self.estado.configure(text="calculando..." + ("  (%s en la otra posicion)" % ", ".join(estados)
                                                      if estados else ""))

        def trabajo():
            try:
                if self.texto_net is None:
                    self.texto_net = analisis.Sesion(self.ms14, self.prog, estados).texto
                try:
                    t = ecuacion.transferencia(self.texto_net, sal, None if ent == FUENTE else ent)
                except ecuacion.SinFuente:
                    m = ecuacion.modos(self.texto_net)
                    lineas = [(m.resumen()[0], "tit")] + [(l, None) for l in m.resumen()[1:]]
                    lineas += [("", None), ("Para ver una H(s), elige una red de entrada (se excita el circuito en "
                                            "ese punto) o agrega una fuente vac.", None)]
                    self.app.cola.put(lambda lineas=lineas, m=m: self._fin_modos(m, lineas))
                    return
                simb = ecuacion.simbolica(self.texto_net, sal, None if ent == FUENTE else ent, segundos=10)
                if simb is not None:
                    t.simbolica = simb[0]
                r = t.reducida(hi, lo)
                lineas = [("Funcion de transferencia", "tit")] + [(l, None) for l in t.resumen()]
                lineas += [("", None), ("Forma reducida", "tit")] + [(l, None) for l in t.resumen_banda(lo, hi)]
                if t.oscila():
                    f, sg = t.oscila()
                    lineas.append(("", None))
                    lineas.append(("El circuito oscila: un par de polos crece con sigma = %+.4g 1/s; arranca a %s." % (
                        sg, analisis._si(f, "Hz")), "tit"))
                self.app.cola.put(lambda: self._fin(t, r, lo, hi, lineas, None))
            except Exception as e:
                # el mensaje se arma aqui: Python borra 'e' al salir del except y la lambda no lo veria
                msg = "%s\n%s" % (e, traceback.format_exc())
                self.app.cola.put(lambda msg=msg: self._fin(None, None, lo, hi, None, msg))
        threading.Thread(target=trabajo, daemon=True).start()

    def _fin(self, t, r, lo, hi, lineas, error):
        self.boton.configure(state="normal")
        if error:
            self.estado.configure(text="no se pudo calcular")
            self._escribir([("ERROR: " + error, None)])
            return
        self.estado.configure(text="orden %d (reducida: %d)" % (len(t.polos), len(r.polos)))
        self._escribir(lineas)
        self._bode(t, r, lo, hi)

    def _fin_modos(self, m, lineas):
        self.boton.configure(state="normal")
        o = m.t.oscila()
        self.estado.configure(text="%d modos%s" % (len(m.t.polos), (", oscila a %s" % analisis._si(o[0], "Hz")) if o else ""))
        self._escribir(lineas)
        if True:
            self._lienzo()
            self.fig.clear()
            ax = self.fig.add_subplot(111)
            # cada modo: frecuencia |s|/2pi contra amortiguamiento zeta (-Re/|s|); bajo cero crece
            pares = m.t.pares()
            for tipo, f0, zeta, q, p in pares:
                z = 1.0 if tipo == "real" and p.real < 0 else (-1.0 if tipo == "real" else zeta)
                crece = p.real > 0
                ax.scatter([max(f0, 1e-3)], [z], marker="o" if tipo == "complejo" else "x", s=40,
                           color="#c62828" if crece else "#1f4fd6")
                if tipo == "complejo":
                    ax.annotate(analisis._si(f0, "Hz"), (f0, z), textcoords="offset points", xytext=(6, 4), fontsize=8)
            ax.axhline(0, color="#999999", linewidth=0.8)
            ax.set_xscale("log")
            ax.set_ylim(-1.15, 1.15)
            ax.set_xlabel("frecuencia del modo |s|/2pi (Hz)")
            ax.set_ylabel("amortiguamiento zeta")
            pos = analisis.posiciones(self.prog, getattr(self, "_estados", {}))
            ax.set_title(("%s\n" % ", ".join(pos) if pos else "")
                         + "modos: azul se apaga, rojo crece (oscila); x = real", fontsize=9)
            ax.grid(True, which="both", alpha=0.3)
            self.canvas.draw_idle()

    def _lienzo(self):
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        if self.canvas is None:
            self.fig = Figure(figsize=(4, 3), dpi=96, layout="constrained")
            self.canvas = FigureCanvasTkAgg(self.fig, master=self.der)
            self.canvas._update_device_pixel_ratio = lambda event=None: None
            self.canvas._set_device_pixel_ratio(1.0)
            self.fig.set_dpi(self.winfo_fpixels("1i"))
            self.canvas.get_tk_widget().pack(fill="both", expand=True)

    def _bode(self, t, r, lo, hi):
        self._lienzo()
        self.fig.clear()
        fs = np.logspace(math.log10(lo), math.log10(hi), 300)
        s = 2j * math.pi * fs
        he, hr = t(s), r(s)
        a1 = self.fig.add_subplot(211)
        a2 = self.fig.add_subplot(212, sharex=a1)
        a1.semilogx(fs, 20 * np.log10(np.maximum(np.abs(he), 1e-30)), label="exacta")
        a1.semilogx(fs, 20 * np.log10(np.maximum(np.abs(hr), 1e-30)), "--", label="reducida")
        a2.semilogx(fs, np.degrees(np.angle(he)))
        a2.semilogx(fs, np.degrees(np.angle(hr)), "--")
        for tipo, f0, zeta, q, p in r.pares():
            if lo <= f0 <= hi:
                for a in (a1, a2):
                    a.axvline(f0, color="#999999", linewidth=0.7, linestyle=":")
        a1.set_ylabel("|H| (dB)")
        a2.set_ylabel("fase (grados)")
        a2.set_xlabel("frecuencia (Hz)")
        a1.tick_params(labelbottom=False)
        a1.legend(fontsize=8)
        for a in (a1, a2):
            a.grid(True, which="both", alpha=0.3)
        self.canvas.draw_idle()
