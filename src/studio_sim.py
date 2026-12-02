# -*- coding: utf-8 -*-
"""
studio_sim.py - Pestana Simulacion de UHIN Studio: el motor propio con graficas.

Arriba se elige el analisis (punto de operacion, transitorio o barrido AC) y sus datos; a la
izquierda, las senales (tension de cada red y, por componente, corriente por pin, potencia y,
en capacitores e inductores, carga/flujo y energia); a la derecha, las graficas con zoom
(barra de matplotlib) o la tabla del punto de operacion.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import threading
import traceback
import tkinter as tk
from tkinter import ttk

import analisis
import motor

ANALISIS = ("Punto de operacion", "Transitorio", "Barrido AC")


class Simulacion(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.sesion = None
        self.res = None
        self.senales = {}
        self.ms14 = None
        self.prog = None
        self._barra()
        cuerpo = ttk.PanedWindow(self, orient="horizontal")
        cuerpo.pack(fill="both", expand=True)
        izq = ttk.Frame(cuerpo)
        ttk.Label(izq, text="Senales (Ctrl+clic para varias)").pack(anchor="w", padx=4, pady=(4, 0))
        self.arbol = ttk.Treeview(izq, show="tree", selectmode="extended")
        ys = ttk.Scrollbar(izq, orient="vertical", command=self.arbol.yview)
        self.arbol.configure(yscrollcommand=ys.set)
        self.arbol.pack(side="left", fill="both", expand=True)
        ys.pack(side="left", fill="y")
        self.arbol.bind("<<TreeviewSelect>>", lambda e: self.dibujar())
        cuerpo.add(izq, weight=1)
        self.der = ttk.Frame(cuerpo)
        cuerpo.add(self.der, weight=4)
        self.fig = self.canvas = None
        self.tabla = None
        self.mensaje("Compila (F5) y pulsa Simular (F8): el circuito se resuelve con el motor propio, sin Multisim.")

    # ---- barra de datos del analisis
    def _barra(self):
        b = ttk.Frame(self, padding=(4, 3))
        b.pack(fill="x")
        ttk.Label(b, text="Analisis:").pack(side="left")
        self.tipo = ttk.Combobox(b, values=ANALISIS, state="readonly", width=19)
        self.tipo.current(0)
        self.tipo.pack(side="left", padx=4)
        self.tipo.bind("<<ComboboxSelected>>", lambda e: self._campos())
        self.campos = {}
        self.marco_campos = ttk.Frame(b)
        self.marco_campos.pack(side="left")
        for clave, etiqueta, ancho in (("tran", "duracion", 8), ("paso", "paso", 7), ("desde", "desde", 7),
                                       ("empujon", "empujon", 6), ("f0", "f inicial", 7), ("f1", "f final", 7),
                                       ("puntos", "puntos/dec", 4)):
            f = ttk.Frame(self.marco_campos)
            ttk.Label(f, text=etiqueta).pack(side="left", padx=(6, 2))
            e = ttk.Entry(f, width=ancho)
            e.pack(side="left")
            self.campos[clave] = (f, e)
        # interruptores: una casilla por cada uno (marcada = en su otra posicion)
        self.marco_sw = ttk.Frame(b)
        self.marco_sw.pack(side="left", padx=(8, 0))
        self.vars_sw = {}
        self.boton = ttk.Button(b, text="Simular  F8", command=self.simular)
        self.boton.pack(side="left", padx=8)
        self.estado = ttk.Label(b, text="")
        self.estado.pack(side="left", padx=6)
        self._campos()

    def _campos(self):
        t = self.tipo.get()
        visibles = {"Transitorio": ("tran", "paso", "desde", "empujon"), "Barrido AC": ("f0", "f1", "puntos")}.get(t, ())
        for k, (f, e) in self.campos.items():
            f.pack_forget()
        for k in visibles:
            self.campos[k][0].pack(side="left")

    def _poner(self, clave, valor):
        e = self.campos[clave][1]
        e.delete(0, "end")
        if valor not in (None, ""):
            e.insert(0, valor if isinstance(valor, str) else analisis.spice(valor))

    def estados(self):
        """{refdes: True} de los interruptores marcados (en su otra posicion)."""
        return {r: True for r, v in self.vars_sw.items() if v.get()}

    def _interruptores(self, prog, marcados=()):
        for w in self.marco_sw.winfo_children():
            w.destroy()
        previos = {r: v.get() for r, v in self.vars_sw.items()}
        self.vars_sw = {}
        refs = sorted(r for r, c in prog.comps.items() if c.tipo in ("spst", "spdt", "pulsador"))
        if refs:
            ttk.Label(self.marco_sw, text="otra posicion:").pack(side="left")
        for r in refs:
            v = tk.BooleanVar(value=previos.get(r, r in marcados))
            ttk.Checkbutton(self.marco_sw, text=r, variable=v).pack(side="left", padx=2)
            self.vars_sw[r] = v

    def preparar(self, ms14, prog):
        """Tras compilar: guarda el circuito y llena los campos con los 'sim' o los 'test' del programa."""
        self.ms14, self.prog = ms14, prog
        self.sesion = None
        sims = list(getattr(prog, "sims", []) or [])
        self._interruptores(prog, sims[0].get("con", []) if sims else [])
        tran = next((s for s in sims if s["tipo"] == "tran"), None)
        acs = next((s for s in sims if s["tipo"] == "ac"), None)
        if tran is None:
            t = next((d for d in prog.tests if d.get("tran")), None)
            if t:
                tran = {"tran": t["tran"], "paso": t["paso"], "empujon": t["empujon"], "desde": t["desde"]}
        if acs is None:
            fs = [d["f"] for d in prog.tests if d.get("f")]
            if fs:
                acs = {"f0": min(fs) / 100.0, "f1": max(fs) * 100.0, "puntos": 20}
        self._poner("tran", tran["tran"] if tran else 1e-3)
        self._poner("paso", tran.get("paso") if tran else None)
        self._poner("desde", tran.get("desde") if tran else None)
        self._poner("empujon", tran.get("empujon") if tran else "")
        self._poner("f0", acs["f0"] if acs else 10.0)
        self._poner("f1", acs["f1"] if acs else 10e6)
        self._poner("puntos", str(acs.get("puntos", 20)) if acs else "20")
        if sims:
            self.tipo.current({"op": 0, "tran": 1, "ac": 2}[sims[0]["tipo"]])
        elif tran:
            self.tipo.current(1)
        elif acs:
            self.tipo.current(2)
        else:
            self.tipo.current(0)
        self._campos()

    # ---- simular
    def simular(self):
        if not self.ms14:
            self.mensaje("Compila primero (F5).")
            return
        t = self.tipo.get()

        def num(clave, defecto=None):
            v = self.campos[clave][1].get().strip()
            return motor.valor(v.replace(",", ".")) if v else defecto
        try:
            if t == "Transitorio":
                tstop = num("tran")
                pedido = ("tran", tstop, num("paso", tstop / 2000.0), num("desde", 0.0),
                          self.campos["empujon"][1].get().strip() or None)
            elif t == "Barrido AC":
                pedido = ("ac", num("f0"), num("f1"), int(num("puntos", 20)))
            else:
                pedido = ("op",)
        except motor.ErrorMotor as e:
            self.estado.configure(text="dato invalido: %s" % e)
            return
        estados = self.estados()                     # Tk solo desde el hilo de la ventana
        self.boton.configure(state="disabled")
        self.estado.configure(text="simulando..." + ("  (%s en la otra posicion)" % ", ".join(estados)
                                                     if estados else ""))
        self.app.configure(cursor="watch")

        def trabajo():
            import time
            t0 = time.time()
            try:
                if self.sesion is None or getattr(self.sesion, "estados", {}) != estados:
                    self.sesion = analisis.Sesion(self.ms14, self.prog, estados)
                    self.sesion.estados = estados
                s = self.sesion
                if pedido[0] == "tran":
                    r = s.tran(pedido[1], pedido[2], pedido[4], pedido[3])
                elif pedido[0] == "ac":
                    r = s.ac(pedido[1], pedido[2], pedido[3])
                else:
                    r = s.op()
                sen = s.senales(r)
                self.app.cola.put(lambda: self._fin(r, sen, time.time() - t0, None, estados))
            except Exception as e:
                # el mensaje se arma aqui: Python borra 'e' al salir del except y la lambda no lo veria
                msg = "%s\n%s" % (e, traceback.format_exc())
                self.app.cola.put(lambda msg=msg: self._fin(None, None, 0, msg))
        threading.Thread(target=trabajo, daemon=True).start()

    def _fin(self, r, sen, segundos, error, estados=None):
        self.boton.configure(state="normal")
        self.estados_res = estados or {}             # con que posicion de los interruptores salio esta grafica
        self.app.configure(cursor="")
        if error:
            self.estado.configure(text="no se pudo simular (ver consola)")
            self.app.consola.escribir("ERROR al simular: " + error, tag="err")
            return
        self.res, self.senales = r, sen
        n = len(r.eje)
        self.estado.configure(text="%.2f s%s" % (segundos, "" if r.tipo == "op" else ", %d puntos" % n))
        previas = set(self.elegidas())
        self._llenar_arbol()
        if r.tipo == "op":
            self._tabla()
            return
        elegir = [x for x in previas if x in sen] or [k for k in sen if k.startswith("V(")][:3]
        for iid in elegir:
            if self.arbol.exists(iid):
                self.arbol.selection_add(iid)
        self.dibujar()

    def _llenar_arbol(self):
        a = self.arbol
        a.delete(*a.get_children())
        a.insert("", "end", iid="#redes", text="Tensiones de red", open=True)
        for k in self.senales:
            if k.startswith("V(") and k[2:-1] in [n for n in self.sesion.nodos()]:
                a.insert("#redes", "end", iid=k, text=k)
        for ref in self.sesion.componentes():
            hijos = [k for k in self.senales if k.split("(", 1)[1].split(")")[0].split(".")[0] == ref
                     and not (k.startswith("V(") and k[2:-1] in self.sesion.nodos())]
            if not hijos:
                continue
            a.insert("", "end", iid="#" + ref, text=ref, open=False)
            for k in hijos:
                a.insert("#" + ref, "end", iid=k, text=k)

    def elegidas(self):
        return [i for i in self.arbol.selection() if not i.startswith("#")]

    # ---- vistas
    def _limpiar(self):
        for w in self.der.winfo_children():
            w.destroy()
        self.fig = self.canvas = self.tabla = None

    def mensaje(self, s):
        self._limpiar()
        ttk.Label(self.der, text=s, wraplength=600, foreground="#555555").pack(padx=16, pady=16, anchor="nw")

    def _tabla(self):
        self._limpiar()
        cols = ("magnitud", "valor")
        t = ttk.Treeview(self.der, columns=cols, show="headings")
        t.heading("magnitud", text="Magnitud")
        t.heading("valor", text="Valor (punto de operacion)")
        t.column("magnitud", width=200, anchor="w")
        t.column("valor", width=200, anchor="e")
        ys = ttk.Scrollbar(self.der, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=ys.set)
        t.pack(side="left", fill="both", expand=True)
        ys.pack(side="left", fill="y")
        for que, val in self.sesion.tabla_op(self.res):
            t.insert("", "end", values=(que, val))
        self.tabla = t

    def dibujar(self):
        if self.res is None or self.res.tipo == "op":
            return
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
        if self.canvas is None:
            self._limpiar()
            self.fig = Figure(figsize=(4, 2.5), dpi=96, layout="constrained")   # se reacomoda al cambiar el tamano
            self.canvas = FigureCanvasTkAgg(self.fig, master=self.der)
            # con la ventana en alta resolucion (DPI) matplotlib escalaba dos veces y la figura salia
            # mas grande que el panel: escala 1 y los DPI reales de la pantalla en la figura
            self.canvas._update_device_pixel_ratio = lambda event=None: None
            self.canvas._set_device_pixel_ratio(1.0)
            self.fig.set_dpi(self.winfo_fpixels("1i"))
            barra = NavigationToolbar2Tk(self.canvas, self.der, pack_toolbar=False)
            barra.update()
            barra.pack(side="bottom", fill="x")
            self.canvas.get_tk_widget().pack(fill="both", expand=True)
        # el titulo y el nombre al guardar dicen en que posicion estaba cada interruptor (S1 en L1 / S1 en X1)
        titulo, archivo = analisis.rotulo(self.ms14, self.prog, getattr(self, "estados_res", {}), self.res.tipo)
        analisis.graficar(self.res, self.senales, self.elegidas(), titulo=titulo, figura=self.fig)
        self.canvas.get_default_filename = lambda: archivo
        self.canvas.draw_idle()
