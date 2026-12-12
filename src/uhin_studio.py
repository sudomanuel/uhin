# -*- coding: utf-8 -*-
"""UHIN Studio: editor, compilador y decompilador de circuitos de Multisim 14 escritos en UHIN.

    python uhin_studio.py [archivo.uhin | archivo.ms14]
    python uhin_studio.py --prueba salida.txt        # autoprueba sin ventana

F5 compila, dibuja el circuito y corre los test con el motor propio (sin Multisim) · F6 lo verifica en
Multisim (netlist y test) · F7 abre el .ms14 en Multisim · F8 simula (punto de operacion, transitorio o
AC) y grafica tensiones, corrientes, potencias y energias · F9 ecuacion del circuito (H(s), polos, Q,
ecuacion diferencial) · Ctrl+M simplifica (menos piezas, valores comerciales, piezas comunes; cada
cambio verificado con el motor propio) · Ctrl+D decompila un .ms14 · F1 guia.
En la pestana Circuito un clic sobre un componente lleva a su linea.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""
import contextlib
import glob
import io
import json
import os
import queue
import re
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import uhin  # noqa: E402
import decompilar_ms  # noqa: E402
import dibujar  # noqa: E402
import multisim_com  # noqa: E402,F401  (va dentro del .exe)
import simular  # noqa: E402,F401
import analisis  # noqa: E402,F401
import motor  # noqa: E402,F401
import galeria  # noqa: E402,F401
import studio_galeria  # noqa: E402
import netlista  # noqa: E402,F401
import studio_sim  # noqa: E402
import studio_ec  # noqa: E402
import ecuacion  # noqa: E402,F401
import simplificar  # noqa: E402

APP = "UHIN Studio"
VERSION = "2.1"
AUTOR = "Manuel Inocencio Pusma Jurado"
DERECHOS = "\u00a9 2026 %s. Todos los derechos reservados." % AUTOR
CFG = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "UHIN", "config.json")
DOCS = os.path.join(os.path.expanduser("~"), "Documents", "UHIN")
MULTISIM = r"C:\Program Files (x86)\National Instruments\Circuit Design Suite 14.0\multisim.exe"
CLAVES = ("titulo", "hoja", "red", "masa", "cable", "test", "sim", "centrar")
MODIF = ("en", "h", "v", "h-", "v-", "giro", "espejo", "ancla", "por", "orden", "tran", "paso", "desde",
         "empujon", "@")
PRUEBAS = ("op", "f0", "vpp", "vmax", "vmin", "media", "thd", "ganancia", "fase", "polo", "q", "tran", "ac")
NUEVO = """# Programa nuevo.  F5 compila y dibuja · F6 verifica en Multisim y corre los test · F1 guia
titulo Divisor de tension

# componentes: REF tipo valor en X,Y [h|v|giro N] (X,Y en pasos de grilla)
V1  vdc 12   en 10,10 v
R1  res 10k  en 18,8 h
R2  res 10k  en 26,10 v

# redes: el cable va del primero al ultimo de la lista; los del medio se unen a el
red ENT: V1.1 R1.1
red SAL: R1.2 R2.1
masa V1.2 R2.2

# teoria: SAL = 12 * 10k / (10k + 10k) = 6 V
test op SAL = 6 \u00b11%
"""
COLOR = dict(clave=("#1f4fd6", "bold"), ref=("#b00020", "bold"), tipo=("#8a2be2", ""), num=("#0b7f86", ""),
             op=("#d2691e", "bold"), pin=("#1d8a3a", ""), prop=("#a0522d", ""), com=("#8a8a8a", "italic"))


def config():
    try:
        return json.load(open(CFG, encoding="utf-8"))
    except Exception:
        return {}


def guardar_config(c):
    try:
        os.makedirs(os.path.dirname(CFG), exist_ok=True)
        json.dump(c, open(CFG, "w", encoding="utf-8"), indent=1)
    except Exception:
        pass


def tipos():
    try:
        return set(k for k in uhin.cargar_plantillas() if not k.startswith("__"))
    except Exception:
        return set()


# ---------------------------------------------------------------- pestana de edicion
class Editor(ttk.Frame):
    def __init__(self, master, app, path=None, texto="", sugerido=None):
        super().__init__(master)
        self.app, self.path, self.sugerido, self._job = app, path, sugerido, None
        self.nums = tk.Canvas(self, width=46, bg="#f2f2f2", highlightthickness=0)
        self.text = tk.Text(self, wrap="none", undo=True, maxundo=-1, font=app.fuente, bg="#ffffff", fg="#1e1e1e",
                            insertbackground="#000000", selectbackground="#cce4ff", borderwidth=0, padx=8, pady=6,
                            tabs=(app.fuente.measure("    "),))
        ys = ttk.Scrollbar(self, orient="vertical", command=self._yview)
        xs = ttk.Scrollbar(self, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=lambda a, b: (ys.set(a, b), self.numeros()), xscrollcommand=xs.set)
        self.nums.grid(row=0, column=0, sticky="ns")
        self.text.grid(row=0, column=1, sticky="nsew")
        ys.grid(row=0, column=2, sticky="ns")
        xs.grid(row=1, column=1, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        for tag, (col, estilo) in COLOR.items():
            f = app.fuente_b if estilo == "bold" else app.fuente_i if estilo == "italic" else app.fuente
            self.text.tag_configure(tag, foreground=col, font=f)
        self.text.tag_configure("error", background="#ffe1e1")
        self.text.tag_configure("buscado", background="#fff2a8")
        self.text.tag_configure("marcado", background="#e3f0ff")
        self.text.insert("1.0", texto)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.text.bind("<<Modified>>", lambda e: self.app.titulos())
        self.text.bind("<KeyRelease>", self._tecla)
        self.text.bind("<ButtonRelease-1>", lambda e: self.app.estado_cursor())
        self.text.bind("<Configure>", lambda e: self.numeros())
        self.text.bind("<Tab>", lambda e: (self.text.insert("insert", "    "), "break")[1])
        for k, f in app.atajos.items():
            self.text.bind(k, lambda e, f=f: (f(), "break")[1])
        self.resaltar()

    def _yview(self, *a):
        self.text.yview(*a)
        self.numeros()

    def numeros(self):
        c = self.nums
        c.delete("all")
        i, ult = self.text.index("@0,0"), None
        while i != ult:
            d = self.text.dlineinfo(i)
            if d is None:
                break
            c.create_text(40, d[1] + d[3] / 2, anchor="e", text=i.split(".")[0], font=self.app.fuente_chica,
                          fill="#9a9a9a")
            ult, i = i, self.text.index("%s+1line" % i)

    def _tecla(self, e=None):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(180, self.resaltar)
        self.numeros()
        self.app.estado_cursor()

    def modificado(self):
        return bool(self.text.edit_modified())

    def contenido(self):
        return self.text.get("1.0", "end-1c")

    def nombre(self):
        return os.path.basename(self.path or self.sugerido or "sin_titulo.uhin")

    def resaltar(self):
        t = self.text
        for tag in COLOR:
            t.tag_remove(tag, "1.0", "end")
        for n, linea in enumerate(t.get("1.0", "end-1c").split("\n"), 1):
            k = linea.find("#")
            cuerpo = linea if k < 0 else linea[:k]

            def ponga(tag, a, b, n=n):
                t.tag_add(tag, "%d.%d" % (n, a), "%d.%d" % (n, b))

            pal = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"\S+", cuerpo)]
            if pal:
                w0 = pal[0][0]
                if w0 in CLAVES:
                    ponga("clave", pal[0][1], pal[0][2])
                    if w0 in ("test", "sim") and len(pal) > 1 and pal[1][0] in PRUEBAS:
                        ponga("tipo", pal[1][1], pal[1][2])
                    if w0 == "red" and len(pal) > 1:
                        ponga("ref", pal[1][1], pal[1][2])
                else:
                    ponga("ref", pal[0][1], pal[0][2])
                    if len(pal) > 1 and pal[1][0] in self.app.tipos:
                        ponga("tipo", pal[1][1], pal[1][2])
            for m in re.finditer(r"\b[A-Za-z_]\w*\.[\w+-]+", cuerpo):
                ponga("pin", *m.span())
            for m in re.finditer(r"(?<![\w.])[-+]?\d+(?:\.\d+)?[a-zA-Z\u00b5\u03a9%]{0,3}"
                                 r"(?:,[-+]?\d+(?:\.\d+)?)?(?![\w.])", cuerpo):
                ponga("num", *m.span())
            for m in re.finditer(r"\b(\w+)=", cuerpo):
                ponga("prop", m.start(1), m.end(1))
            for w, a, b in pal[1:]:
                if w in MODIF:
                    ponga("op", a, b)
            for m in re.finditer(r"\u00b1|/|:", cuerpo):
                ponga("op", *m.span())
            if k >= 0:
                ponga("com", k, len(linea))

    def ir_a(self, n, marcar=True, tag="error"):
        self.text.see("%d.0" % n)
        self.text.mark_set("insert", "%d.0" % n)
        self.text.focus_set()
        if marcar:
            self.text.tag_add(tag, "%d.0" % n, "%d.0 lineend+1c" % n)
        self.app.estado_cursor()


# ---------------------------------------------------------------- consola
class Consola(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app, self.k = app, 0
        self.text = tk.Text(self, height=11, font=app.fuente_chica, bg="#1b1d23", fg="#d6d6d6", borderwidth=0,
                            padx=8, pady=6, wrap="word", state="disabled")
        ys = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=ys.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        for tag, col in dict(ok="#4ec97b", err="#ff6b6b", av="#e5c07b", dim="#7f848e", info="#61afef").items():
            self.text.tag_configure(tag, foreground=col)
        self.text.tag_configure("link", underline=True)

    def limpiar(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def escribir(self, s, editor=None, tag=None):
        self.text.configure(state="normal")
        for linea in s.splitlines():
            t = tag or ("err" if re.search(r"ERROR|FALLA|DIFERENCIAS|Traceback|Error", linea) else
                        "ok" if re.match(r"\s*(OK|Multisim: netlist identico)", linea) or linea.rstrip().endswith(" OK")
                        else "av" if "aviso" in linea else None)
            ini = self.text.index("end-1c")
            self.text.insert("end", linea + "\n", (t,) if t else ())
            for m in re.finditer(r"linea (\d+)", linea):
                if editor is None:
                    continue
                self.k += 1
                nom = "l%d" % self.k
                a, b = "%s+%dc" % (ini, m.start()), "%s+%dc" % (ini, m.end())
                self.text.tag_add(nom, a, b)
                self.text.tag_add("link", a, b)
                self.text.tag_bind(nom, "<Button-1>", lambda e, ed=editor, n=int(m.group(1)): self.app.ir_a(ed, n))
                self.text.tag_bind(nom, "<Enter>", lambda e: self.text.configure(cursor="hand2"))
                self.text.tag_bind(nom, "<Leave>", lambda e: self.text.configure(cursor=""))
        self.text.see("end")
        self.text.configure(state="disabled")


# ---------------------------------------------------------------- vista del circuito
class Circuito(ttk.Frame):
    """El .ms14 dibujado (dibujar.py) con zoom; un clic sobre un componente lleva a su linea."""

    ESCALA = 2.0      # resolucion del dibujo; el zoom reescala esta imagen

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        b = ttk.Frame(self, padding=(4, 2))
        b.pack(fill="x")
        for txt, f in (("\u2212", lambda: self.zoom(1 / 1.25)), ("+", lambda: self.zoom(1.25)),
                       ("Ajustar", self.ajustar)):
            ttk.Button(b, text=txt, width=8 if len(txt) > 1 else 3, command=f).pack(side="left", padx=2)
        self.var_hoja = tk.BooleanVar(value=False)
        ttk.Checkbutton(b, text="Hoja completa", variable=self.var_hoja, command=self.recargar).pack(side="left", padx=8)
        self.info = ttk.Label(b, text="")
        self.info.pack(side="left", padx=8)
        marco = ttk.Frame(self)
        marco.pack(fill="both", expand=True)
        self.c = tk.Canvas(marco, bg="#ffffff", highlightthickness=0)
        ys = ttk.Scrollbar(marco, orient="vertical", command=self.c.yview)
        xs = ttk.Scrollbar(marco, orient="horizontal", command=self.c.xview)
        self.c.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.c.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        marco.rowconfigure(0, weight=1)
        marco.columnconfigure(0, weight=1)
        self.c.bind("<Button-1>", self._clic)
        self.c.bind("<Configure>", lambda e: self.ajustar() if self.auto else None)
        self.auto = True          # se reajusta al tamano del panel hasta que el usuario use el zoom
        self.c.bind("<Control-MouseWheel>", lambda e: self.zoom(1.25 if e.delta > 0 else 0.8))
        self.c.bind("<MouseWheel>", lambda e: self.c.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.c.bind("<Shift-MouseWheel>", lambda e: self.c.xview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.im = self.foto = None
        self.z = 1.0
        self.ms14 = self.prog = self.editor = None
        self.desplaz = (0, 0)
        self.mensaje("Compila (F5) para ver aqui el circuito tal como queda en Multisim.")

    def mensaje(self, s):
        self.c.delete("all")
        self.c.create_text(20, 20, anchor="nw", text=s, font=self.app.f["n"], fill="#666666", width=700)

    @staticmethod
    def preparar(ms14, hoja=False):
        """Dibuja en el hilo de trabajo (PIL); la foto de Tk se crea despues en el hilo de la ventana."""
        return dibujar.dibujar(ms14, False, Circuito.ESCALA, grilla=True, recortar=not hoja)

    def cargar(self, ms14, im=None, prog=None, desplaz=(0, 0), editor=None):
        self.ms14, self.prog, self.desplaz, self.editor = ms14, prog, desplaz, editor
        self.im = im if im is not None else self.preparar(ms14, self.var_hoja.get())
        self.auto = True
        self.foto = None
        self.info.configure(text=os.path.basename(ms14) + "   (clic en un componente: ir a su linea)")
        self.ajustar()

    def recargar(self):
        if self.ms14 and os.path.exists(self.ms14):
            self.cargar(self.ms14, None, self.prog, self.desplaz, self.editor)

    def ajustar(self):
        if self.im is None:
            return
        w, h = self.c.winfo_width(), self.c.winfo_height()
        if w < 50 or h < 50:          # el panel todavia no tiene tamano: se ajusta al mostrarse
            return
        z = min((w - 4) / float(self.im.width), (h - 4) / float(self.im.height), 1.5)
        if self.foto is None or abs(z - self.z) > 1e-3:
            self.z = z
            self._mostrar()

    def zoom(self, k):
        self.auto = False
        if self.im is not None:
            self.z = min(max(self.z * k, 0.1), 4.0)
            self._mostrar()

    def _mostrar(self):
        from PIL import Image, ImageTk
        w, h = max(1, int(self.im.width * self.z)), max(1, int(self.im.height * self.z))
        self.foto = ImageTk.PhotoImage(self.im.resize((w, h), Image.LANCZOS))
        self.c.delete("all")
        self.c.create_image(0, 0, anchor="nw", image=self.foto)
        self.c.configure(scrollregion=(0, 0, w, h))

    def _clic(self, e):
        if self.im is None or self.prog is None or self.editor is None:
            return
        x = self.c.canvasx(e.x) / self.z / self.ESCALA
        y = self.c.canvasy(e.y) / self.z / self.ESCALA
        ox, oy = self.im.info.get("origen", (0, 0))
        x, y = x + ox - self.desplaz[0], y + oy - self.desplaz[1]
        mejor = None
        for c in self.prog.comps.values():
            if c.caja is None:
                continue
            x0, y0, x1, y1 = c.caja
            if x0 - 4 <= x <= x1 + 4 and y0 - 4 <= y <= y1 + 4:
                area = (x1 - x0) * (y1 - y0)
                if mejor is None or area < mejor[0]:
                    mejor = (area, c)
        if mejor:
            c = mejor[1]
            ed = self.editor
            ed.text.tag_remove("marcado", "1.0", "end")
            self.app.tabs.select(ed)
            ed.ir_a(c.linea, tag="marcado")
            self.app.estado.configure(text="%s (%s) en la linea %d" % (c.ref, c.tipo, c.linea))


# ---------------------------------------------------------------- tests
class Tests(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        cols = ("linea", "test", "medido", "resultado", "nota")
        self.t = ttk.Treeview(self, columns=cols, show="headings", height=8)
        for c, w in zip(cols, (60, 380, 140, 90, 380)):
            self.t.heading(c, text=c.capitalize())
            self.t.column(c, width=w, anchor="w")
        self.t.tag_configure("ok", foreground="#1d8a3a")
        self.t.tag_configure("falla", foreground="#c62828")
        ys = ttk.Scrollbar(self, orient="vertical", command=self.t.yview)
        self.t.configure(yscrollcommand=ys.set)
        self.t.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.t.bind("<Double-1>", self._ir)
        self.editor = None

    def mostrar(self, inf, editor):
        self.editor = editor
        self.t.delete(*self.t.get_children())
        for d in inf.get("tests", []):
            self.t.insert("", "end", values=(d["linea"], d["texto"][5:], d["medido"], "OK" if d["ok"] else "FALLA",
                                             d["nota"] or ""), tags=("ok" if d["ok"] else "falla",))
        if not inf.get("tests") and inf.get("tests_declarados"):
            self.t.insert("", "end", values=("", "%d test declarados: se corren con F6 (Multisim)" %
                                             inf["tests_declarados"], "", "", ""))

    def _ir(self, e):
        it = self.t.focus()
        if it and self.editor:
            v = self.t.item(it, "values")
            if v and str(v[0]).isdigit():
                self.app.ir_a(self.editor, int(v[0]))


# ---------------------------------------------------------------- ayuda
class Ayuda(ttk.Frame):
    """UHIN.md con titulos resaltados y bloques de codigo en monoespaciada."""

    def __init__(self, master, texto, app):
        super().__init__(master)
        t = tk.Text(self, wrap="word", font=app.f["n"], padx=18, pady=12, borderwidth=0, bg="#fbfbf7")
        ys = ttk.Scrollbar(self, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=ys.set)
        t.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        t.tag_configure("h1", font=app.f["h1"], spacing1=10, spacing3=6)
        t.tag_configure("h2", font=app.f["h2"], spacing1=10, spacing3=4, foreground="#1f4fd6")
        t.tag_configure("h3", font=app.f["h3"], spacing1=6, spacing3=2)
        t.tag_configure("cod", font=app.fuente_chica, background="#f0f0f0")
        t.tag_configure("tabla", font=app.fuente_chica)
        self.marcas = []
        en_codigo = False
        for linea in texto.splitlines():
            if linea.startswith("```"):
                en_codigo = not en_codigo
                continue
            if en_codigo:
                t.insert("end", linea + "\n", "cod")
            elif linea.startswith("#"):
                nivel = min(len(linea) - len(linea.lstrip("#")), 3)
                self.marcas.append(t.index("end-1c"))
                t.insert("end", linea.lstrip("#").strip() + "\n", "h%d" % nivel)
            elif linea.startswith("|"):
                t.insert("end", linea + "\n", "tabla")
            else:
                t.insert("end", linea.replace("**", "").replace("`", "") + "\n")
        t.configure(state="disabled")


# ---------------------------------------------------------------- aplicacion
class Studio(tk.Tk):
    def __init__(self, archivos=()):
        super().__init__()
        self.cfg = config()
        self.title(APP)
        self.geometry(self.cfg.get("geometria", "1180x780"))
        if self.cfg.get("maximizada", True):
            self.after(10, lambda: self.state("zoomed"))
        try:
            self.iconbitmap(os.path.join(HERE, "uhin.ico"))
        except Exception:
            pass
        from tkinter import font as tkfont
        base = "Consolas" if "Consolas" in tkfont.families() else "Courier New"
        self.fuente = tkfont.Font(family=base, size=11)
        self.fuente_b = tkfont.Font(family=base, size=11, weight="bold")
        self.fuente_i = tkfont.Font(family=base, size=11, slant="italic")
        self.fuente_chica = tkfont.Font(family=base, size=10)
        ui = "Segoe UI" if "Segoe UI" in tkfont.families() else "Arial"
        self.f = dict(n=tkfont.Font(family=ui, size=10), h1=tkfont.Font(family=ui, size=18, weight="bold"),
                      h2=tkfont.Font(family=ui, size=14, weight="bold"), h3=tkfont.Font(family=ui, size=11, weight="bold"))
        st = ttk.Style(self)
        if "vista" in st.theme_names():
            st.theme_use("vista")
        self.tipos = tipos()
        self._menu()
        self._barra()
        self.estado = ttk.Label(self, anchor="w", padding=(8, 2))
        self.estado.pack(fill="x", side="bottom")
        self.panel = ttk.PanedWindow(self, orient="vertical")
        self.tabs = ttk.Notebook(self.panel)
        self.abajo = ttk.Notebook(self.panel)
        self.consola = Consola(self.abajo, self)
        self.v_circ = Circuito(self.abajo, self)
        self.v_tests = Tests(self.abajo, self)
        self.v_sim = studio_sim.Simulacion(self.abajo, self)
        self.v_ec = studio_ec.Ecuacion(self.abajo, self)
        for w, t in ((self.consola, "Consola"), (self.v_circ, "Circuito"), (self.v_tests, "Tests"),
                     (self.v_sim, "Simulacion"), (self.v_ec, "Ecuacion")):
            self.abajo.add(w, text=t)
        self.panel.add(self.tabs, weight=3)
        self.panel.add(self.abajo, weight=2)
        self.panel.pack(fill="both", expand=True)
        self.tabs.bind("<<NotebookTabChanged>>", lambda e: (self.titulos(), self.estado_cursor()))
        self.protocol("WM_DELETE_WINDOW", self.salir)
        self.ocupado, self.cola = False, queue.Queue()
        self.after(100, self._revisar_cola)
        for a in archivos:
            self.abrir(a)
        if not self.tabs.tabs():
            self.nuevo()
        self.consola.escribir("%s %s: F5 compilar y dibujar · F6 verificar en Multisim y correr los test · "
                              "F7 abrir en Multisim · F8 simular y graficar · F9 ecuacion · Ctrl+D decompilar .ms14 · F1 guia" % (
                                  APP, VERSION),
                              tag="dim")
        self.consola.escribir(DERECHOS, tag="dim")

    # ---- menus y barra
    def _menu(self):
        m = tk.Menu(self)
        self.config(menu=m)
        a = tk.Menu(m, tearoff=0)
        m.add_cascade(label="Archivo", menu=a)
        a.add_command(label="Nuevo", accelerator="Ctrl+N", command=self.nuevo)
        a.add_command(label="Abrir...", accelerator="Ctrl+O", command=self.abrir_dialogo)
        a.add_command(label="Decompilar .ms14...", accelerator="Ctrl+D", command=self.decompilar_dialogo)
        self.recientes = tk.Menu(a, tearoff=0)
        a.add_cascade(label="Recientes", menu=self.recientes)
        a.add_separator()
        a.add_command(label="Guardar", accelerator="Ctrl+S", command=lambda: self.guardar(self.actual()))
        a.add_command(label="Guardar como...", command=lambda: self.guardar(self.actual(), como=True))
        a.add_command(label="Cerrar pestana", accelerator="Ctrl+W", command=self.cerrar)
        a.add_separator()
        a.add_command(label="Salir", command=self.salir)
        e = tk.Menu(m, tearoff=0)
        m.add_cascade(label="Editar", menu=e)
        e.add_command(label="Deshacer", accelerator="Ctrl+Z", command=lambda: self._txt("edit_undo"))
        e.add_command(label="Rehacer", accelerator="Ctrl+Y", command=lambda: self._txt("edit_redo"))
        e.add_separator()
        e.add_command(label="Buscar...", accelerator="Ctrl+F", command=self.buscar)
        e.add_command(label="Comentar / descomentar", accelerator="Ctrl+K", command=self.comentar)
        x = tk.Menu(m, tearoff=0)
        m.add_cascade(label="Ejecutar", menu=x)
        x.add_command(label="Compilar y dibujar", accelerator="F5", command=self.compilar)
        x.add_command(label="Verificar en Multisim y correr los test", accelerator="F6",
                      command=lambda: self.compilar(multisim=True))
        x.add_command(label="Abrir en Multisim", accelerator="F7", command=self.abrir_multisim)
        x.add_command(label="Simular y graficar (motor propio)", accelerator="F8", command=self.simular)
        x.add_command(label="Ecuacion del circuito (H(s), polos, Q)", accelerator="F9", command=self.ecuacion)
        x.add_command(label="Simplificar el circuito", accelerator="Ctrl+M", command=self.simplificar)
        x.add_separator()
        x.add_command(label="Ruta de Multisim...", command=self.ruta_multisim)
        ej = tk.Menu(m, tearoff=0)
        m.add_cascade(label="Archivos de prueba", menu=ej)
        ej.add_command(label="Galeria de ejemplos (ficha, esquema y revision)...", accelerator="Ctrl+G",
                       command=self.galeria)
        ej.add_separator()
        for f in sorted(glob.glob(os.path.join(HERE, "..", "examples", "*.uhin"))):
            ej.add_command(label=os.path.splitext(os.path.basename(f))[0].replace("_", " "),
                           command=lambda f=f: self.abrir_ejemplo(f))
        h = tk.Menu(m, tearoff=0)
        m.add_cascade(label="Ayuda", menu=h)
        h.add_command(label="Guia de UHIN", accelerator="F1", command=self.ayuda)
        h.add_command(label="Acerca de", command=lambda: messagebox.showinfo(
            APP, "%s %s\n\nEditor, compilador y decompilador de UHIN: circuitos de Multisim 14 (.ms14) escritos en "
                 "pocas lineas, con cables trazados sin cruces, verificacion del netlist y pruebas simuladas.\n\n%s"
                 % (APP, VERSION, DERECHOS)))
        self.atajos = {"<Control-n>": self.nuevo, "<Control-o>": self.abrir_dialogo,
                       "<Control-d>": self.decompilar_dialogo, "<Control-s>": lambda: self.guardar(self.actual()),
                       "<Control-w>": self.cerrar, "<F5>": self.compilar,
                       "<F6>": lambda: self.compilar(multisim=True), "<F7>": self.abrir_multisim, "<F8>": self.simular, "<F9>": self.ecuacion,
                       "<Control-m>": self.simplificar,
                       "<F1>": self.ayuda, "<Control-f>": self.buscar, "<Control-k>": self.comentar,
                       "<Control-y>": lambda: self._txt("edit_redo"), "<Control-g>": self.galeria}
        for k, f in self.atajos.items():
            self.bind_all(k, lambda e, f=f: (f(), "break")[1])
        self._recientes()

    def _barra(self):
        b = ttk.Frame(self, padding=(6, 4))
        b.pack(fill="x")
        self.botones = []
        for txt, f in (("Nuevo", self.nuevo), ("Abrir", self.abrir_dialogo), ("Guardar", lambda: self.guardar(self.actual())),
                       (None, None), ("Compilar  F5", self.compilar),
                       ("Multisim + tests  F6", lambda: self.compilar(multisim=True)),
                       ("Abrir en Multisim  F7", self.abrir_multisim), ("Simular  F8", self.simular), ("Ecuacion  F9", self.ecuacion),
                       ("Simplificar  Ctrl+M", self.simplificar),
                       ("Decompilar .ms14", self.decompilar_dialogo), (None, None), ("Galeria  Ctrl+G", self.galeria)):
            if txt is None:
                ttk.Separator(b, orient="vertical").pack(side="left", fill="y", padx=6)
                continue
            w = ttk.Button(b, text=txt, command=f)
            w.pack(side="left", padx=2)
            self.botones.append(w)

    def _recientes(self):
        self.recientes.delete(0, "end")
        for f in self.cfg.get("recientes", []):
            self.recientes.add_command(label=f, command=lambda f=f: self.abrir(f))

    def _txt(self, metodo):
        ed = self.actual()
        if ed:
            try:
                getattr(ed.text, metodo)()
            except tk.TclError:
                pass
            ed.resaltar()

    # ---- pestanas
    def actual(self):
        t = self.tabs.select()
        w = self.nametowidget(t) if t else None
        return w if isinstance(w, Editor) else None

    def editores(self):
        return [w for w in (self.nametowidget(t) for t in self.tabs.tabs()) if isinstance(w, Editor)]

    def _pestana(self, ed):
        self.tabs.add(ed, text=ed.nombre())
        self.tabs.select(ed)
        ed.text.focus_set()
        self.titulos()
        return ed

    def titulos(self):
        for ed in self.editores():
            self.tabs.tab(ed, text=ed.nombre() + (" *" if ed.modificado() else ""))
        ed = self.actual()
        self.title("%s - %s" % (APP, ed.path or ed.nombre()) if ed else APP)

    def estado_cursor(self):
        ed = self.actual()
        if ed:
            l, c = ed.text.index("insert").split(".")
            self.estado.configure(text="Linea %s, columna %d    %s" % (l, int(c) + 1, ed.path or "(sin guardar)"))

    def nuevo(self, texto=NUEVO, sugerido=None):
        return self._pestana(Editor(self.tabs, self, texto=texto, sugerido=sugerido))

    def abrir_dialogo(self):
        f = filedialog.askopenfilename(title="Abrir", filetypes=[("UHIN o Multisim", "*.uhin *.ms14"),
                                                                ("UHIN", "*.uhin"), ("Multisim", "*.ms14")],
                                       initialdir=self.cfg.get("carpeta", DOCS if os.path.isdir(DOCS) else None))
        if f:
            self.abrir(f)

    def abrir(self, f):
        f = os.path.abspath(f)
        if not os.path.exists(f):
            self.consola.escribir("no existe %s" % f, tag="err")
            return None
        if f.lower().endswith(".ms14"):
            return self.decompilar(f)
        for ed in self.editores():
            if ed.path and os.path.normcase(ed.path) == os.path.normcase(f):
                self.tabs.select(ed)
                return ed
        texto = open(f, encoding="utf-8").read()
        self._reciente(f)
        return self._pestana(Editor(self.tabs, self, path=f, texto=texto))

    def galeria(self, revisar=False):
        """Ventana con una tarjeta por ejemplo: esquema, ficha, reproduccion y pruebas."""
        g = getattr(self, "_galeria", None)
        if g is None or not g.winfo_exists():
            g = self._galeria = studio_galeria.Galeria(self)
        g.lift()
        if revisar:
            g.revisar_todo()
        return g

    def abrir_ejemplo(self, f):
        self.nuevo(open(f, encoding="utf-8").read(), sugerido=os.path.basename(f))

    def _reciente(self, f):
        r = [f] + [x for x in self.cfg.get("recientes", []) if os.path.normcase(x) != os.path.normcase(f)]
        self.cfg["recientes"] = r[:10]
        self.cfg["carpeta"] = os.path.dirname(f)
        guardar_config(self.cfg)
        self._recientes()

    def guardar(self, ed, como=False):
        if ed is None:
            return False
        if como or not ed.path:
            os.makedirs(DOCS, exist_ok=True)
            f = filedialog.asksaveasfilename(title="Guardar como", defaultextension=".uhin",
                                             filetypes=[("UHIN", "*.uhin")], initialfile=ed.nombre(),
                                             initialdir=self.cfg.get("carpeta", DOCS))
            if not f:
                return False
            ed.path = os.path.abspath(f)
        open(ed.path, "w", encoding="utf-8", newline="\n").write(ed.contenido())
        ed.text.edit_modified(False)
        self._reciente(ed.path)
        self.titulos()
        self.estado_cursor()
        return True

    def cerrar(self, ed=None):
        if ed is None:
            t = self.tabs.select()
            if not t:
                return True
            ed = self.nametowidget(t)
            if not isinstance(ed, Editor):
                self.tabs.forget(ed)
                ed.destroy()
                self.titulos()
                return True
        if ed.modificado():
            r = messagebox.askyesnocancel(APP, "%s tiene cambios. \u00bfGuardar antes de cerrar?" % ed.nombre())
            if r is None or (r and not self.guardar(ed)):
                return False
        self.tabs.forget(ed)
        ed.destroy()
        self.titulos()
        return True

    def salir(self):
        for ed in self.editores():
            if not self.cerrar(ed):
                return
        self.cfg["maximizada"] = self.state() == "zoomed"
        if not self.cfg["maximizada"]:
            self.cfg["geometria"] = self.geometry()
        guardar_config(self.cfg)
        self.destroy()

    # ---- edicion
    def ir_a(self, ed, n):
        if ed in self.editores():
            self.tabs.select(ed)
            ed.ir_a(n)

    def buscar(self):
        ed = self.actual()
        if not ed:
            return
        w = tk.Toplevel(self)
        w.title("Buscar")
        w.transient(self)
        e = ttk.Entry(w, width=34)
        e.pack(side="left", padx=6, pady=6)
        e.focus_set()

        def sig(ev=None):
            s = e.get()
            if not s:
                return
            ed.text.tag_remove("buscado", "1.0", "end")
            i = (ed.text.search(s, "insert+1c", nocase=True, stopindex="end") or
                 ed.text.search(s, "1.0", nocase=True, stopindex="end"))
            if i:
                ed.text.tag_add("buscado", i, "%s+%dc" % (i, len(s)))
                ed.text.mark_set("insert", i)
                ed.text.see(i)
        ttk.Button(w, text="Siguiente", command=sig).pack(side="left", padx=4)
        e.bind("<Return>", sig)
        w.bind("<Escape>", lambda ev: w.destroy())

    def comentar(self):
        ed = self.actual()
        if not ed:
            return
        t = ed.text
        a, b = (t.index("sel.first"), t.index("sel.last")) if t.tag_ranges("sel") else (t.index("insert"),) * 2
        l0, l1 = int(a.split(".")[0]), int(b.split(".")[0])
        lineas = [t.get("%d.0" % n, "%d.end" % n) for n in range(l0, l1 + 1)]
        quitar = all(re.match(r"\s*#", l) or not l.strip() for l in lineas)
        for n, l in zip(range(l0, l1 + 1), lineas):
            if quitar:
                nuevo = re.sub(r"^(\s*)# ?", r"\1", l)
            elif l.strip():
                nuevo = "# " + l
            else:
                continue
            t.delete("%d.0" % n, "%d.end" % n)
            t.insert("%d.0" % n, nuevo)
        ed.resaltar()

    # ---- compilar, verificar, decompilar
    def _ocupar(self, si, texto=""):
        self.ocupado = si
        for b in self.botones:
            b.configure(state="disabled" if si else "normal")
        self.configure(cursor="watch" if si else "")
        if texto:
            self.estado.configure(text=texto)

    def compilar(self, multisim=False):
        ed = self.actual()
        if not ed or self.ocupado:
            return
        if (ed.modificado() or not ed.path) and not self.guardar(ed):
            return
        ed.text.tag_remove("error", "1.0", "end")
        self.consola.limpiar()
        self.consola.escribir("> %s %s" % ("verificar en Multisim" if multisim else "compilar", ed.path), tag="dim")
        self.abajo.select(0)
        self._ocupar(True, "Multisim trabajando en segundo plano (netlist y test: puede tardar unos minutos)..."
                     if multisim else "Compilando...")
        ruta = ed.path
        hoja_completa = self.v_circ.var_hoja.get()       # Tk solo desde el hilo de la ventana

        def trabajo():
            buf, prog, inf, im, rc = io.StringIO(), None, None, None, 0
            try:
                with contextlib.redirect_stdout(buf):
                    prog, inf = uhin.compilar(ruta, verificar_ms=multisim, probar_tests=True,
                                              motor="multisim" if multisim else "propio")
                im = Circuito.preparar(inf["salida"], hoja_completa)
                if multisim and (not inf.get("multisim_ok") or any(not t["ok"] for t in inf.get("tests", []))):
                    rc = 2
            except uhin.ErrorUhin as e:
                buf.write("ERROR %s\n" % e)
                rc = 1
            except BaseException:
                buf.write(traceback.format_exc())
                rc = 99
            self.cola.put((ed, buf.getvalue(), rc, prog, inf, im))
        threading.Thread(target=trabajo, daemon=True).start()

    def _revisar_cola(self):
        """Procesa los resultados de los hilos. Un error al mostrar un resultado ya no detiene el ciclo
        (antes la ventana quedaba en 'compilando' para siempre y el error no se veia)."""
        try:
            while True:
                x = self.cola.get_nowait()
                try:
                    x() if callable(x) else self._fin(*x)
                except Exception:
                    self.error_interno(traceback.format_exc())
        except queue.Empty:
            pass
        finally:
            self._vigilar_ocupado()
            self.after(100, self._revisar_cola)

    def _vigilar_ocupado(self):
        """Si una tarea lleva mas de 2 minutos, deja en errores.log donde esta cada hilo (una vez por tarea)."""
        import time as _t
        if not self.ocupado:
            self._desde_ocupado = None
            return
        if getattr(self, "_desde_ocupado", None) is None:
            self._desde_ocupado, self._volcado = _t.time(), False
        elif not self._volcado and _t.time() - self._desde_ocupado > 120:
            self._volcado = True
            pilas = []
            for tid, marco in sys._current_frames().items():
                nombre = next((t.name for t in threading.enumerate() if t.ident == tid), str(tid))
                pilas.append("--- hilo %s\n%s" % (nombre, "".join(traceback.format_stack(marco))))
            _registrar_error("tarea de mas de 2 minutos; estado de los hilos:\n" + "\n".join(pilas))
            self.consola.escribir("La tarea lleva mas de 2 minutos: deje el estado de los hilos en %s" %
                                  os.path.join(os.path.dirname(CFG), "errores.log"), tag="av")

    def error_interno(self, texto):
        """Un error del Studio: a la consola, a la barra de estado y a %APPDATA%\\UHIN\\errores.log."""
        self._ocupar(False)
        try:
            self.abajo.select(0)
            self.consola.escribir("ERROR interno del Studio (queda en errores.log):\n" + texto, tag="err")
            self.estado.configure(text="Error interno (ver consola)")
        except Exception:
            pass
        _registrar_error(texto)

    def _fin(self, ed, salida, rc, prog, inf, im):
        self._ocupar(False)
        self.consola.escribir(salida, editor=ed)
        if rc == 1:
            for m in re.finditer(r"linea (\d+)", salida):
                n = int(m.group(1))
                ed.text.tag_add("error", "%d.0" % n, "%d.0 lineend+1c" % n)
            self.estado.configure(text='Error de compilacion: haz clic en "linea N" de la consola')
            return
        if rc == 99 or inf is None:
            self.estado.configure(text="Fallo interno (ver consola)")
            return
        malos = sum(inf[k] for k in ("solapes", "cruces", "atraviesa", "toques", "uniones_malas", "sobre_rotulos"))
        tests = inf.get("tests", [])
        texto = "Compilado: %s   (%s)" % (inf["salida"], "trazado limpio" if not malos and not inf["avisos"]
                                           else "%d detalles de trazado, ver consola" % (malos + len(inf["avisos"])))
        if "multisim_ok" in inf:
            texto += "   Multisim: %s" % ("netlist OK" if inf["multisim_ok"] else "DIFERENCIAS")
        if tests:
            texto += "   tests %d/%d (%s)" % (sum(1 for t in tests if t["ok"]), len(tests),
                                              "Multisim" if inf.get("motor_tests") == "multisim" else "motor propio")
        self.estado.configure(text=texto)
        self.abajo.select(2 if rc == 2 and tests else 0 if rc == 2 else 1)
        alto = self.panel.winfo_height()
        if self.panel.sashpos(0) > alto * 0.5:
            self.panel.sashpos(0, int(alto * 0.42))       # mas sitio para ver el circuito
        self.update_idletasks()
        self.v_circ.cargar(inf["salida"], im, prog, inf.get("desplazamiento", (0, 0)), ed)
        self.v_tests.mostrar(inf, ed)
        self.v_sim.preparar(inf["salida"], prog)
        self.v_ec.preparar(inf["salida"], prog)

    def simular(self):
        """F8: el analisis elegido en la pestana Simulacion (si no se compilo, compila antes)."""
        self.abajo.select(self.v_sim)
        ed = self.actual()
        if self.v_sim.ms14 is None and ed is not None:
            self.compilar()
            return
        self.v_sim.simular()

    def ecuacion(self):
        """F9: H(s), polos, Q y ecuacion diferencial de la salida elegida."""
        self.abajo.select(self.v_ec)
        if self.v_ec.ms14 is None and self.actual() is not None:
            self.compilar()
            return
        self.v_ec.calcular()

    def simplificar(self):
        """Ctrl+M: version mas simple del programa (en una pestana nueva, sin guardar)."""
        ed = self.actual()
        if not ed or self.ocupado:
            return
        if (ed.modificado() or not ed.path) and not self.guardar(ed):
            return
        self.abajo.select(0)
        self.consola.limpiar()
        self.consola.escribir("> simplificar %s" % ed.path, tag="dim")
        self._ocupar(True, "Simplificando: cada cambio se prueba con el motor propio...")
        texto, nombre = ed.contenido(), ed.nombre()

        def registro(l):
            self.cola.put(lambda l=l: self.consola.escribir(l))

        def trabajo():
            try:
                final, cambios, n0, n1, prob = simplificar.simplificar_texto(texto, nombre, registro=registro)
                self.cola.put(lambda: self._fin_simplificar(ed, final, cambios, n0, n1))
            except Exception:
                tb = traceback.format_exc()
                self.cola.put(lambda: (self._ocupar(False), self.consola.escribir(tb, tag="err")))
        threading.Thread(target=trabajo, daemon=True).start()

    def _fin_simplificar(self, ed, final, cambios, n0, n1):
        self._ocupar(False)
        if not cambios:
            self.consola.escribir("No encontre nada que simplificar sin cambiar lo que hace el circuito.", tag="ok")
            self.estado.configure(text="Sin cambios: el circuito ya es simple")
            return
        base = os.path.splitext(ed.nombre())[0]
        nuevo = self.nuevo(final, sugerido=base + "_simple.uhin")
        if ed.path:
            nuevo.sugerido = os.path.splitext(ed.path)[0] + "_simple.uhin"
        self.consola.escribir("Version simple en una pestana nueva (%d -> %d componentes, %d cambios). Guardala (Ctrl+S) "
                              "y compila (F5): sus test se vuelven a correr." % (n0, n1, len(cambios)), tag="ok")
        self.estado.configure(text="Simplificado: %d -> %d componentes" % (n0, n1))

    def ruta_multisim(self):
        f = filedialog.askopenfilename(title="multisim.exe", filetypes=[("Programa", "*.exe")],
                                       initialfile="multisim.exe")
        if f:
            self.cfg["multisim"] = f
            guardar_config(self.cfg)
        return f

    def abrir_multisim(self):
        ed = self.actual()
        ms14 = os.path.splitext(ed.path)[0] + ".ms14" if ed and ed.path else None
        if not ms14 or not os.path.exists(ms14):
            messagebox.showinfo(APP, "Compila primero (F5): todavia no hay .ms14 para esta pestana.")
            return
        exe = self.cfg.get("multisim", MULTISIM)
        if not os.path.exists(exe):
            exe = self.ruta_multisim()
        if not exe:
            return
        try:
            subprocess.Popen([exe, ms14])
            self.consola.escribir("Multisim abre %s (si ya lo tenia abierto, cierralo antes de abrir la version nueva)."
                                  % os.path.basename(ms14), tag="info")
        except Exception as e:
            self.consola.escribir("no pude abrir Multisim: %s" % e, tag="err")

    def decompilar_dialogo(self):
        f = filedialog.askopenfilename(title="Decompilar un circuito de Multisim", filetypes=[("Multisim", "*.ms14")],
                                       initialdir=self.cfg.get("carpeta", None))
        if f:
            self.decompilar(f)

    def decompilar(self, f):
        self.abajo.select(0)
        self.consola.limpiar()
        self.consola.escribir("> decompilar %s" % f, tag="dim")
        try:
            txt, faltan = decompilar_ms.decompilar(f)
        except Exception:
            self.consola.escribir(traceback.format_exc(), tag="err")
            return None
        ed = self.nuevo(txt, sugerido=os.path.splitext(os.path.basename(f))[0] + ".uhin")
        self.consola.escribir("OK: %d lineas de UHIN" % len(txt.splitlines()))
        if faltan:
            self.consola.escribir("aviso: %d componente(s) sin plantilla (listados al final del programa)" % len(faltan))
        self.consola.escribir("Guarda (Ctrl+S) y compila (F5) para regenerarlo con cables nuevos.", tag="dim")
        return ed

    def ayuda(self):
        for t in self.tabs.tabs():
            if isinstance(self.nametowidget(t), Ayuda):
                self.tabs.select(t)
                return
        f = os.path.join(HERE, "..", "docs", "guia_del_lenguaje.md")
        txt = open(f, encoding="utf-8").read() if os.path.exists(f) else "# Falta UHIN.md"
        w = Ayuda(self.tabs, txt, self)
        self.tabs.add(w, text="Guia")
        self.tabs.select(w)
        self.titulos()


def _registrar_error(texto):
    try:
        ruta = os.path.join(os.path.dirname(CFG), "errores.log")
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        import time as _t
        with open(ruta, "a", encoding="utf-8") as fh:
            fh.write("=== %s (UHIN Studio %s)\n%s\n" % (_t.strftime("%Y-%m-%d %H:%M:%S"), VERSION, texto))
    except Exception:
        pass


def _instalar_errores(app):
    """Errores de Tk y de los hilos: a la consola del Studio y a errores.log (en el .exe no hay consola)."""
    app.report_callback_exception = lambda exc, val, tb: app.error_interno(
        "".join(traceback.format_exception(exc, val, tb)))

    def hilo(a):
        texto = "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback))
        _registrar_error(texto)
        try:
            app.cola.put(lambda: app.error_interno(texto))
        except Exception:
            pass
    threading.excepthook = hilo


def diagnostico(ruta, salida):
    """Lo mismo que F5 (hilo + cola) sin mostrar la ventana; escribe lo que paso en `salida`."""
    import tempfile
    import time as _t
    global CFG
    CFG = os.path.join(tempfile.mkdtemp(prefix="uhin_diag_"), "config.json")   # no tocar la config real
    app = Studio([ruta])
    app.withdraw()
    _instalar_errores(app)
    log = []
    t0 = [_t.time()]

    def vigilar():
        if app.ocupado and _t.time() - t0[0] < 300:
            app.after(500, vigilar)
            return
        log.append("ocupado=%s tras %.1f s; estado: %s" % (app.ocupado, _t.time() - t0[0], app.estado.cget("text")))
        log.append(app.consola.text.get("1.0", "end"))
        open(salida, "w", encoding="utf-8").write("\n".join(log))
        app.after(100, app.destroy)

    def iniciar():
        t0[0] = _t.time()
        app.compilar()
        app.after(500, vigilar)
    app.after(500, iniciar)
    app.mainloop()


def prueba(salida):
    """Autoprueba sin mostrar la ventana: cada archivo de prueba se compila, se dibuja en la pestana Circuito
    y su .ms14 se decompila; ademas se abre la guia. -> archivo de texto"""
    import shutil
    import tempfile
    global CFG
    CFG = os.path.join(tempfile.mkdtemp(prefix="uhin_prueba_cfg_"), "config.json")
    app = Studio()
    app.withdraw()
    log = []
    d = tempfile.mkdtemp(prefix="uhin_studio_")
    for f0 in sorted(glob.glob(os.path.join(HERE, "..", "examples", "*.uhin"))):
        nom = os.path.basename(f0)
        f = os.path.join(d, nom)
        shutil.copy(f0, f)
        ed = app.abrir(f)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                prog, inf = uhin.compilar(f, probar_tests=True, motor="propio")
            im = Circuito.preparar(inf["salida"])
            app.v_circ.cargar(inf["salida"], im, prog, inf.get("desplazamiento", (0, 0)), ed)
            app.v_tests.mostrar(inf, ed)
            # simulacion: punto de operacion y el primer 'sim'/'test' de transitorio, sin Multisim
            app.v_sim.preparar(inf["salida"], prog)
            ses = analisis.Sesion(inf["salida"], prog)
            app.v_sim.sesion = ses
            r = ses.op()
            app.v_sim._fin(r, ses.senales(r), 0.0, None)
            filas_op = len(ses.tabla_op(r))
            n_ok = sum(1 for t in inf["tests"] if t["ok"])
            app.update_idletasks()
            txt, faltan = decompilar_ms.decompilar(inf["salida"])
            log.append("%s: OK  imagen %dx%d, %d lineas decompiladas, %d sin plantilla, tests %d/%d (motor propio),"
                       " punto de operacion %d filas" % (nom, im.width, im.height, len(txt.splitlines()), len(faltan),
                                                        n_ok, len(inf["tests"]), filas_op))
            log.append("  " + buf.getvalue().splitlines()[1])
        except Exception:
            log.append("%s: FALLA\n%s" % (nom, traceback.format_exc()))
    # ecuacion (con la forma simbolica), una grafica y el simplificador: lo que mas depende de
    # scipy, sympy y matplotlib dentro del .exe
    try:
        f5 = os.path.join(d, "05_tanque_rlc.uhin")
        prog, inf = uhin.compilar(f5, silencioso=True)
        texto = analisis.Sesion(inf["salida"], prog).texto
        t = ecuacion.transferencia(texto, "T", "ENT")
        simb = ecuacion.simbolica(texto, "T", "ENT", segundos=30)
        par = t.pares()[0]
        log.append("ecuacion 05: f0 %.1f Hz, Q %.2f, simbolica %s" % (par[1], par[3], simb[0] if simb else "--"))
        app.v_sim.preparar(inf["salida"], prog)
        ses = analisis.Sesion(inf["salida"], prog)
        r = ses.ac(1e4, 1e7, 10)
        png = os.path.join(d, "bode.png")
        analisis.graficar(r, ses.senales(r), ["V(T)"], png)
        log.append("grafica: %s (%d bytes)" % (os.path.basename(png), os.path.getsize(png)))
        f11 = os.path.join(HERE, "..", "examples", "11_filtro_para_simplificar.uhin")
        final, cambios, n0, n1, prob = simplificar.simplificar_texto(open(f11, encoding="utf-8").read(),
                                                                     registro=lambda *a: None)
        log.append("simplificar 11: %d -> %d componentes, %d cambios" % (n0, n1, len(cambios)))
    except Exception:
        log.append("FALLA en ecuacion/grafica/simplificar:\n%s" % traceback.format_exc())
    app.ayuda()
    app.update_idletasks()
    log.append("guia: %d secciones" % len(app.nametowidget(app.tabs.select()).marcas))
    open(salida, "w", encoding="utf-8").write("\n".join(log) + "\n")
    app.destroy()


def alta_resolucion():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--galeria":          # abre la galeria (y la revisa con --revisar)
        alta_resolucion(); app = Studio([]); app.after(500, lambda: app.galeria(revisar="--revisar" in sys.argv))
        app.mainloop(); sys.exit(0)
    if len(sys.argv) > 2 and sys.argv[1] == "--prueba":
        prueba(sys.argv[2])
        sys.exit(0)
    if len(sys.argv) > 3 and sys.argv[1] == "--diagnostico":
        diagnostico(sys.argv[2], sys.argv[3])
        sys.exit(0)
    alta_resolucion()
    _app = Studio(sys.argv[1:])
    _instalar_errores(_app)
    _app.mainloop()
