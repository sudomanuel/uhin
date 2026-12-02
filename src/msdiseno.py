# -*- coding: utf-8 -*-
"""
msdiseno.py - Modelo del esquematico de Multisim 14: leer, extraer plantillas y generar.

Lo que se averiguo del XML (ingenieria inversa con disenos reales y pruebas por COM):

* El esquematico vive en DesignSheet[CSCH_CAPSubSheet]/Sheet/XMLSubSheet/CIITHierDoc/
  Diagram/CIITDiagram. Tiene dos capas:
    - grafica: Components/CODComposite/Objects (simbolos CIITSymbolComp, cables
      CIITLinkComp, uniones CODPinComp) y ReferencedComponents (extremos de cable);
    - logica: Elements (CiComponent, CiPort, CiNode, CiModel, CiCircuit).
* **Manda la capa grafica.** Multisim reconstruye los nodos (CiNode) al abrir: borrar un
  cable solo del dibujo desconecta el pin; borrar todos los CiNode no cambia el netlist.
  Por eso el generador escribe simbolos, CiComponent/CiPort/CiModel y cables, y deja los
  nodos a Multisim.
* Un cable (CIITLinkComp) une exactamente dos extremos (Connect1, Connect2): cada extremo
  es un CODPinComp de ReferencedComponents cuya ConnectList apunta a un pin de simbolo
  (CIITPinConnectorComp) o a una union (CODPinComp en Objects). El pin y la union guardan
  a su vez el extremo en su propia ConnectList. Points = la polilinea ortogonal.
* Transformaciones de Stingray: x' = x*M00 + y*M10 + M20, y' = x*M01 + y*M11 + M21
  (vector fila, hijo * padre). El simbolo guarda la traslacion; la rotacion va en sus
  hijos. OrientationFlip = giro k (0..3, de 90 grados en sentido horario en pantalla)
  + 0x100 (espejo vertical) + 0x1000 (espejo horizontal); matriz = H * V * R^k.
* Grilla de 9 unidades; los pines de las plantillas caen en multiplos de 9.
* Cadenas: "&ASC" + texto, o "&UNI" + texto con cada caracter no ASCII como _uc1XXXX.

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import copy
import os
import re
import uuid
import xml.etree.ElementTree as ET

import ms14

GRILLA = 9
AQUI = os.path.dirname(os.path.abspath(__file__))
BASE_VACIA = os.path.join(AQUI, "base_vacia.ms14")


# ---------------------------------------------------------------- cadenas

def texto(s):
    """Decodifica una cadena de Multisim (&ASC / &UNI)."""
    if s is None:
        return ""
    if s.startswith("&ASC"):
        return s[4:]
    if s.startswith("&UNI"):
        return re.sub(r"_uc1([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s[4:])
    return s


def cadena(s):
    """Codifica texto como lo guarda Multisim."""
    if s == "":
        return ""
    if all(ord(c) < 128 for c in s):
        return "&ASC" + s
    return "&UNI" + "".join(c if ord(c) < 128 else "_uc1%04x" % ord(c) for c in s)


# ---------------------------------------------------------------- matrices

class Matriz(object):
    """Transformacion afin de Stingray (vector fila)."""

    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(self, a=1.0, b=0.0, c=0.0, d=1.0, e=0.0, f=0.0):
        self.a, self.b, self.c, self.d, self.e, self.f = a, b, c, d, e, f

    @classmethod
    def de(cls, elem):
        g = elem.attrib.get
        return cls(float(g("Transformer-M00", 1)), float(g("Transformer-M01", 0)),
                   float(g("Transformer-M10", 0)), float(g("Transformer-M11", 1)),
                   float(g("Transformer-M20", 0)), float(g("Transformer-M21", 0)))

    def por(self, o):
        """self seguida de o."""
        return Matriz(self.a * o.a + self.b * o.c, self.a * o.b + self.b * o.d,
                      self.c * o.a + self.d * o.c, self.c * o.b + self.d * o.d,
                      self.e * o.a + self.f * o.c + o.e, self.e * o.b + self.f * o.d + o.f)

    def inversa(self):
        det = self.a * self.d - self.b * self.c
        a, b, c, d = self.d / det, -self.b / det, -self.c / det, self.a / det
        return Matriz(a, b, c, d, -(self.e * a + self.f * c), -(self.e * b + self.f * d))

    def punto(self, x, y):
        return (x * self.a + y * self.c + self.e, x * self.b + y * self.d + self.f)

    def redonda(self):
        return Matriz(*[round(v) if abs(v - round(v)) < 1e-4 else v for v in
                        (self.a, self.b, self.c, self.d, self.e, self.f)])

    def es_identidad(self):
        r = self.redonda()
        return (r.a, r.b, r.c, r.d, r.e, r.f) == (1, 0, 0, 1, 0, 0)

    def poner(self, elem):
        for k, v in zip(("M00", "M01", "M10", "M11", "M20", "M21"),
                        (self.a, self.b, self.c, self.d, self.e, self.f)):
            elem.set("Transformer-" + k, _num(v))

    def __repr__(self):
        r = self.redonda()
        return "Matriz(%s)" % ", ".join(str(v) for v in (r.a, r.b, r.c, r.d, r.e, r.f))


def _num(v):
    """Formato de numeros de Multisim: '1.', '0.', '378.', '-4.37113883e-008'."""
    if abs(v - round(v)) < 1e-6:
        return "%d." % round(v)
    return repr(float(v))


_GIROS = {0: (1, 0, 0, 1), 1: (0, 1, -1, 0), 2: (-1, 0, 0, -1), 3: (0, -1, 1, 0)}


def matriz_orientacion(codigo):
    """OrientationFlip -> Matriz sin traslacion (H * V * R^k)."""
    m = Matriz()
    if codigo & 0x1000:
        m = m.por(Matriz(-1, 0, 0, 1))
    if codigo & 0x100:
        m = m.por(Matriz(1, 0, 0, -1))
    m = m.por(Matriz(*_GIROS[codigo & 3]))
    return m


def codigo_orientacion(giro=0, espejo=False):
    """giro en grados (0, 90, 180, 270; horario en pantalla) y espejo horizontal."""
    k = (int(giro) // 90) % 4
    return k | (0x1000 if espejo else 0)


# ---------------------------------------------------------------- lectura

_RX_ATRIBUTO = re.compile(rb'="([^"]*)"')


def proteger_atributos(datos):
    """Multisim guarda saltos de linea literales dentro de atributos (modelos SPICE de varias
    lineas, textos RTF en base64). Un parser XML los normaliza a espacios y el modelo queda
    roto: el simulador falla con 'Unexpected simulation error' aunque el netlist salga bien.
    Se pasan a referencias de caracter para conservarlos; tambien se quitan bytes NUL sueltos."""
    def cambio(m):
        v = m.group(1)
        if b"\n" in v or b"\r" in v or b"\t" in v:
            v = v.replace(b"\r", b"&#13;").replace(b"\n", b"&#10;").replace(b"\t", b"&#9;")
        return b'="' + v + b'"'
    return _RX_ATRIBUTO.sub(cambio, datos.replace(b"\x00", b""))


def _hoja(raiz):
    for e in raiz.iter("DesignSheet"):
        if e.attrib.get("Class") == "CSCH_CAPSubSheet":
            return e
    raise ValueError("el archivo no tiene esquematico (CSCH_CAPSubSheet)")


class Pin(object):
    def __init__(self, nombre, numero, x, y, conector, conexiones, puerto_logico):
        self.nombre, self.numero = nombre, numero
        self.x, self.y = x, y
        self.conector = conector          # ID del CIITPinConnectorComp
        self.conexiones = conexiones      # IDs de extremos de cable conectados
        self.puerto = puerto_logico       # CiID del CiPort

    def __repr__(self):
        return "Pin(%s @%g,%g)" % (self.nombre, self.x, self.y)


class Componente(object):
    def __init__(self):
        self.refdes = ""
        self.grupo = self.familia = self.nombre = ""
        self.valor = ""
        self.orientacion = 0
        self.colocacion = Matriz()
        self.caja = None                  # (x0, y0, x1, y1) del cuerpo en coordenadas globales
        self.pines = []
        self.sym_id = ""
        self.ci_id = ""

    def pin(self, nombre):
        for p in self.pines:
            if p.nombre == nombre:
                return p
        for p in self.pines:
            if p.numero == nombre:
                return p
        raise KeyError("%s no tiene el pin %s (tiene %s)" % (
            self.refdes, nombre, ", ".join(p.nombre for p in self.pines)))

    def __repr__(self):
        return "Componente(%s %s/%s %s)" % (self.refdes, self.familia, self.nombre, self.valor)


class Diseno(object):
    """Esquematico de un .ms14 (o de su XML) listo para consultar."""

    def __init__(self, fuente):
        if isinstance(fuente, (bytes, bytearray)):
            datos = bytes(fuente)
        elif fuente.lower().endswith(".ms14"):
            datos = ms14.leer_bytes(fuente)
        else:
            with open(fuente, "rb") as fh:
                datos = fh.read()
        i = datos.index(b"<MSMElectronicsWorkbench")
        self.cabecera = datos[:i]
        self.raiz = ET.fromstring(proteger_atributos(datos[i:]))
        self.hoja = _hoja(self.raiz)
        self.doc = self.hoja.find("Sheet/XMLSubSheet/CIITHierDoc")
        self.diagrama = self.doc.find("Diagram/CIITDiagram")
        self.comp = self.diagrama.find("Components/CODComposite")
        self.objetos = self.comp.find("Objects")
        self.referidos = self.comp.find("ReferencedComponents")
        self.elementos = self.diagrama.find("Elements")
        self.instrumentos = self.doc.find("InstrumentsData")
        self._indexar()

    # indices
    def _indexar(self):
        self.defs = {}
        for it in self.comp.iter("Item"):
            if "ID" in it.attrib and len(it) == 1 and it[0].tag == it.attrib.get("Class"):
                self.defs[it.attrib["ID"]] = it[0]
        self.ci = {}
        for it in self.elementos:
            if "CiID" in it.attrib and len(it):
                self.ci[it.attrib["CiID"]] = it[0]
        circ = [c for c in self.ci.values() if c.tag == "CiCircuit"]
        self.circuito_id = [k for k, v in self.ci.items() if v.tag == "CiCircuit"][0] if circ else None
        # refdes visibles: el gestor de RefDes del proyecto traduce el nombre interno
        # (CiComponent LocalName, p. ej. R2) al que muestra Multisim (p. ej. R3)
        self.alias = {}
        titulo = texto(self.hoja.attrib.get("Title", ""))
        for cont in self.raiz.iter("RefDesInfoContainer"):
            cir = texto(cont.attrib.get("CIR", ""))
            if cir != "#1/%s:" % titulo:
                continue
            for ri in cont.iter("RefDesInfo"):
                interno = texto(ri.attrib.get("IRPrefix", "")) + ri.attrib.get("IRNumber", "")
                dat = ri.find("RefDesInfoData")
                if dat is not None and dat.attrib.get("Number"):
                    self.alias[interno] = texto(dat.attrib.get("Prefix", "")) + dat.attrib["Number"]

    def bytes(self):
        # ElementTree escribe los saltos de linea de los atributos como &#10;; el parser de
        # Multisim no decodifica esas referencias, asi que se devuelven a su forma literal
        x = ET.tostring(self.raiz, encoding="unicode")
        x = x.replace("&#10;", "\n").replace("&#13;", "\r").replace("&#09;", "\t")
        return self.cabecera + x.encode("utf-8")

    def guardar(self, ruta):
        ms14.escribir_bytes(ruta, self.bytes())

    # componentes
    def componentes(self):
        out = []
        for it in self.objetos:
            # los interruptores y reles se guardan como simbolos animados
            if it.attrib.get("Class") not in ("CIITSymbolComp", "CIITAnimationSymbolComp"):
                continue
            out.append(self._componente(it))
        return out

    def _componente(self, item):
        s = item[0]
        c = Componente()
        c.sym_id = item.attrib["ID"]
        c.ci_id = s.attrib.get("CiComponent", "")
        ci = self.ci.get(c.ci_id)
        c.interno = texto(ci.attrib.get("LocalName")) if ci is not None else ""
        c.refdes = self.alias.get(c.interno, c.interno)
        c.grupo, c.familia, c.nombre = tipo_componente(ci)
        c.orientacion = int(s.attrib.get("OrientationFlip", "0"))
        padre = Matriz.de(s)
        borde = None
        for o in s.find("Objects"):
            k = o.attrib.get("Class")
            e = o[0]
            if k == "CIITSymTextCompValue":
                c.valor = texto(e.attrib.get("Output", ""))
            elif k == "CIITSymbolBorderRect":
                borde = e
        if borde is not None:
            c.colocacion = Matriz.de(borde).por(padre)
            g = borde.attrib
            pts = [c.colocacion.punto(float(g["pt0X"]), float(g["pt0Y"])),
                   c.colocacion.punto(float(g["pt1X"]), float(g["pt1Y"]))]
            c.caja = (min(p[0] for p in pts), min(p[1] for p in pts),
                      max(p[0] for p in pts), max(p[1] for p in pts))
        else:
            c.colocacion = padre
        for ps in pines_directos(s):
            mp = Matriz.de(ps).por(padre)
            for pc_item in ps.find("Objects"):
                if pc_item.attrib.get("Class") != "CIITPinConnectorComp":
                    continue
                pc = pc_item[0]
                x, y = Matriz.de(pc).por(mp).punto(float(pc.attrib["ptCenterX"]), float(pc.attrib["ptCenterY"]))
                con = [i.attrib["ID"] for i in pc.find("ConnectList")] if pc.find("ConnectList") is not None else []
                c.pines.append(Pin(texto(ps.attrib.get("PinName", "")), texto(ps.attrib.get("PinNumber", "")),
                                   round(x, 3), round(y, 3), pc_item.attrib["ID"], con, ps.attrib.get("PortID", "")))
        return c

    # cables y uniones
    def uniones(self):
        return [(it.attrib["ID"], float(it[0].attrib["CenterX"]), float(it[0].attrib["CenterY"]))
                for it in self.objetos if it.attrib.get("Class") == "CODPinComp"]

    def cables(self):
        out = []
        for it in self.objetos:
            if it.attrib.get("Class") != "CIITLinkComp":
                continue
            l = it[0]
            pts = [(float(p.attrib["X"]), float(p.attrib["Y"])) for p in l.find("Points")]
            out.append({"id": it.attrib["ID"], "puntos": pts,
                        "extremos": [l.attrib.get("Connect1"), l.attrib.get("Connect2")]})
        return out

    def destino(self, puerto_id):
        """IDs a los que se conecta el extremo de cable `puerto_id`."""
        p = self.defs.get(puerto_id)
        if p is None or p.find("ConnectList") is None:
            return []
        return [i.attrib["ID"] for i in p.find("ConnectList")]

    def redes(self):
        """Conectividad del dibujo: lista de conjuntos {(refdes, pin)} (pines sueltos no salen)."""
        padre = {}

        def raiz(a):
            padre.setdefault(a, a)
            while padre[a] != a:
                padre[a] = padre[padre[a]]
                a = padre[a]
            return a

        def unir(a, b):
            padre[raiz(a)] = raiz(b)

        for cab in self.cables():
            e1, e2 = cab["extremos"]
            unir(e1, e2)
            for e in (e1, e2):
                for d in self.destino(e):
                    unir(e, d)
        for jid, _, _ in self.uniones():
            j = self.defs[jid]
            for i in j.find("ConnectList"):
                unir(jid, i.attrib["ID"])
        comps = self.componentes()
        globales = {}
        for c in comps:
            g = red_global(c)
            if g is not None:
                for p in c.pines:
                    padre.setdefault(p.conector, p.conector)
                    if g in globales:
                        unir(p.conector, globales[g])
                    else:
                        globales[g] = p.conector
        grupos = {}
        for c in comps:
            if red_global(c) is not None:
                continue
            for p in c.pines:
                if p.conector in padre:
                    grupos.setdefault(raiz(p.conector), set()).add((c.refdes, p.nombre))
        nombres = {raiz(v): k for k, v in globales.items()}
        out = []
        for k, g in grupos.items():
            out.append((nombres.get(k), g))
        return out


_GLOBALES = {"GROUND": "0", "DGND": "DGND"}


def red_global(c):
    """Nombre de la red global de un simbolo de masa o alimentacion (GROUND -> '0'), o None."""
    if c.familia != "POWER_SOURCES":
        return None
    if c.nombre in _GLOBALES:
        return _GLOBALES[c.nombre]
    if c.nombre in ("VCC", "VDD", "VEE", "VSS"):
        return c.refdes or c.nombre
    return None


def tipo_componente(ci):
    """(grupo, familia, nombre) de un CiComponent, '' si no se puede leer."""
    if ci is None:
        return ("", "", "")
    for cs in ci.iter("CiaCollString"):
        s = [texto(i.attrib.get("Value", "")) for i in cs.find("strings")]
        if len(s) >= 15 and s[0]:
            return (s[14], s[0], s[1])
        break
    # instrumentos: segunda coleccion con el tipo ('scope', 'SCOPE', 'XSC%d')
    css = list(ci.iter("CiaCollString"))
    if len(css) >= 2:
        s = [texto(i.attrib.get("Value", "")) for i in css[1].find("strings")]
        if len(s) >= 5 and s[4].startswith("X"):
            return ("Instruments", s[3], s[1])
    return ("", "", "")


# ---------------------------------------------------------------- plantillas

_REFS_ID = ("ID", "Connect1", "Connect2", "SymCompID", "CiComponent", "PortID", "NodeText")
_REFS_CI = ("CiID", "Component", "Model", "SymCompID", "CiComponent", "PortID")


def extraer_plantilla(dis, refdes):
    comp = [c for c in dis.componentes() if c.refdes == refdes]
    if not comp:
        raise KeyError(refdes)
    return extraer_plantilla_comp(dis, comp[0])


def extraer_plantilla_comp(dis, c):
    """Saca de un diseno real la plantilla de un componente, normalizada a su marco propio.

    Devuelve un dict serializable: tipo, pines locales, caja local, el simbolo y la parte
    logica como texto XML (sin conexiones), el bloque del instrumento si lo hay.
    """
    refdes = c.refdes
    item = [it for it in dis.objetos if it.attrib.get("ID") == c.sym_id][0]
    sym = copy.deepcopy(item)
    s = sym[0]
    padre = Matriz.de(s)
    inv = c.colocacion.inversa()
    for k in ("M00", "M01", "M10", "M11", "M20", "M21"):
        s.attrib.pop("Transformer-" + k, None)
    s.set("OrientationFlip", "0")
    for o in s.find("Objects"):
        e = o[0]
        local = Matriz.de(e).por(padre).por(inv).redonda()
        if o.attrib.get("Class", "").startswith("CIITSymText"):
            local = Matriz(1, 0, 0, 1, local.e, local.f)  # los rotulos no giran
        local.poner(e)
    # simbolos animados: cada capa (posicion del interruptor) trae sus hijos con las
    # coordenadas absolutas del diseno de origen; se llevan al marco propio igual que Objects
    for capa in s.iter("CIITAnimationLayerComp"):
        mc = Matriz.de(capa)
        objs = capa.find("Objects")
        if objs is None:
            continue
        for o in objs:
            if len(o):
                e = o[0]
                Matriz.de(e).por(mc).por(padre).por(inv).redonda().poner(e)
        for k in ("M00", "M01", "M10", "M11", "M20", "M21"):
            capa.attrib.pop("Transformer-" + k, None)
    _dibujo_estado_inicial(s)
    for pc in s.iter("CIITPinConnectorComp"):
        cl = pc.find("ConnectList")
        if cl is not None:
            for i in list(cl):
                cl.remove(i)
    # parte logica
    ci_item = [it for it in dis.elementos if it.attrib.get("CiID") == c.ci_id][0]
    logico = [copy.deepcopy(ci_item)]
    ci = ci_item[0]
    puertos = [i.attrib["CiID"] for i in ci.find("Ports")] if ci.find("Ports") is not None else []
    for pid in puertos:
        pit = [it for it in dis.elementos if it.attrib.get("CiID") == pid][0]
        p = copy.deepcopy(pit)
        n = p[0].find("Nodes")
        if n is not None:
            for i in list(n):
                n.remove(i)
        logico.append(p)
    modelo = ci.attrib.get("Model")
    if modelo:
        for it in dis.elementos:
            if it.attrib.get("CiID") == modelo:
                logico.append(copy.deepcopy(it))
    instr = None
    paquete = s.attrib.get("FileDataPackageID", "")
    if dis.instrumentos is not None:
        for nodo in dis.instrumentos:
            if texto(nodo.attrib.get("CompLongName", "")).split("#")[0] in (refdes, c.interno):
                instr = ET.tostring(nodo, encoding="unicode")
    # pines y caja en el marco local
    pines = []
    dirs = direcciones_pines(sym[0])
    for p in c.pines:
        x, y = inv.punto(p.x, p.y)
        q = {"nombre": p.nombre, "numero": p.numero, "x": round(x), "y": round(y)}
        q["dir"] = dirs.get(p.nombre) or _dir_desde_caja(x, y, c, inv)
        pines.append(q)
    caja = None
    if c.caja:
        a = inv.punto(c.caja[0], c.caja[1])
        b = inv.punto(c.caja[2], c.caja[3])
        caja = [round(min(a[0], b[0])), round(min(a[1], b[1])), round(max(a[0], b[0])), round(max(a[1], b[1]))]
    return {
        "grupo": c.grupo, "familia": c.familia, "nombre": c.nombre,
        "prefijo": re.sub(r"\d+$", "", refdes) or refdes,
        "valor": c.valor, "pines": pines, "caja": caja,
        "simbolo": ET.tostring(sym, encoding="unicode"),
        "logico": [ET.tostring(x, encoding="unicode") for x in logico],
        "instrumento": instr, "paquete": paquete,
        "origen": "",
    }


_TRAZOS = ("CODLineComp", "CODMultiLineComp", "CODPolygonComp", "CIITArcComp", "CODEllipseComp")


def _dibujo_estado_inicial(s):
    """Un simbolo animado muestra en Objects el dibujo de su posicion actual (CurIndex). La
    instancia de origen pudo quedar en cualquier posicion; al abrir el archivo Multisim arranca
    en la 0 (spst abierto, spdt en el pin 1), asi que el dibujo se lleva a esa capa para que
    el esquema no contradiga al circuito."""
    capas = [c for c in s.iter("CIITAnimationLayerComp")]
    if not capas:
        return
    obj = s.find("Objects")
    capa0 = capas[0].find("Objects")
    if obj is None or capa0 is None:
        return
    nuevos = [copy.deepcopy(it) for it in capa0 if len(it) and it[0].tag in _TRAZOS]
    viejos = [it for it in obj if len(it) and it[0].tag in _TRAZOS]
    if not nuevos or len(nuevos) != len(viejos):
        return
    for v, n in zip(viejos, nuevos):
        n.set("ID", v.attrib.get("ID", n.attrib.get("ID", "")))
        i = list(obj).index(v)
        obj.remove(v)
        obj.insert(i, n)
    s.set("CurIndex", "0")


def posiciones_rotulos(caja, pines, lineas=1):
    """Donde van los rotulos (nombre, valor, ubicacion) de un componente ya colocado.

    pines: [(x, y, (dx, dy))] globales. Se prueban los lados en orden (derecha, encima,
    debajo, izquierda; una pieza horizontal de dos pines empieza por encima) y gana el primero
    cuyos rotulos no tocan la salida de ningun pin (tres pasos de grilla en su direccion):
    el texto no debe quedar donde nacen los cables. lineas: renglones del bloque de valor
    (con el "50 %" de las piezas con cursor).
    """
    x0, y0, x1, y1 = caja
    cx = (x0 + x1) / 2.0
    extra = 14 * (max(1, lineas) - 1)
    lados = {
        "derecha": (x1 + 3, y0 - 9),
        "encima": (cx - 8, y0 - 30 - extra),
        "debajo": (cx - 8, y1 + 4),
        "izquierda": (x0 - 66, y0 - 9),
    }
    horizontal = len(pines) == 2 and abs(pines[0][1] - pines[1][1]) < 1
    orden = ["encima", "debajo", "derecha", "izquierda"] if horizontal else ["derecha", "encima", "debajo", "izquierda"]
    salidas = [((x, y), (x + d[0] * 3 * GRILLA, y + d[1] * 3 * GRILLA)) for x, y, d in pines]

    def choca(px, py):
        cajas = [(px, py, px + 30, py + 13), (px, py + 16, px + 66, py + 29 + extra)]
        for (a, b) in salidas:
            sx0, sx1 = sorted((a[0], b[0]))
            sy0, sy1 = sorted((a[1], b[1]))
            for (bx0, by0, bx1, by1) in cajas:
                if sx0 <= bx1 and sx1 >= bx0 and sy0 <= by1 and sy1 >= by0:
                    return True
        return False

    elegido = next((l for l in orden if not choca(*lados[l])), orden[0])
    px, py = lados[elegido]
    return {"CIITSymTextCompName": (px, py), "CIITSymTextCompValue": (px, py + 16),
            "CIITSymTextCompLocation": (px, py + 24)}


def pines_directos(s):
    """Pines del simbolo (hijos directos de Objects). Los simbolos animados (interruptores,
    reles) guardan ademas una copia de cada pin por posicion en AnimationLayers: esas copias
    no son pines propios y no se cuentan."""
    obj = s.find("Objects")
    if obj is None:
        return []
    return [it[0] for it in obj if it.attrib.get("Class") == "CIITPinSymbolComp" and len(it)]


def direcciones_pines(s):
    """{pin: [dx, dy]} hacia afuera del cuerpo, del trazo del pin en el simbolo ya normalizado."""
    out = {}
    for ps in pines_directos(s):
        m = Matriz.de(ps)
        con = None
        lineas = []
        for it in ps.find("Objects"):
            e = it[0]
            if it.attrib.get("Class") == "CIITPinConnectorComp":
                con = m.punto(float(e.attrib["ptCenterX"]), float(e.attrib["ptCenterY"]))
            elif it.attrib.get("Class") == "CODLineComp":
                lineas.append((m.punto(float(e.attrib["pt0X"]), float(e.attrib["pt0Y"])),
                               m.punto(float(e.attrib["pt1X"]), float(e.attrib["pt1Y"]))))
        if con is None or not lineas:
            continue
        a, b = lineas[0]
        base = a if (abs(b[0] - con[0]) + abs(b[1] - con[1])) < (abs(a[0] - con[0]) + abs(a[1] - con[1])) else b
        dx, dy = con[0] - base[0], con[1] - base[1]
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            continue
        out[texto(ps.attrib.get("PinName", ""))] = [int(round(dx / max(abs(dx), abs(dy)))) if abs(dx) >= abs(dy) else 0,
                                                    int(round(dy / max(abs(dx), abs(dy)))) if abs(dy) > abs(dx) else 0]
    return out


def _dir_desde_caja(x, y, c, inv):
    if not c.caja:
        return [0, 1]
    a = inv.punto(c.caja[0], c.caja[1])
    b = inv.punto(c.caja[2], c.caja[3])
    x0, x1 = min(a[0], b[0]), max(a[0], b[0])
    y0, y1 = min(a[1], b[1]), max(a[1], b[1])
    d = {(-1, 0): x - x0, (1, 0): x1 - x, (0, -1): y - y0, (0, 1): y1 - y}
    return list(min(d, key=lambda k: abs(d[k])))


# ---------------------------------------------------------------- generacion

def pin_plantilla(plantilla, nombre=None):
    """Pin de la plantilla por nombre (o numero); sin nombre: el pin '1', o el primero."""
    pines = plantilla["pines"]
    if nombre is None:
        nombres = [p["nombre"] for p in pines]
        nombre = next((n for n in ("1", "X1", "A", "inA", "L1") if n in nombres), nombres[0])
    for p in pines:
        if p["nombre"] == nombre:
            return p
    for p in pines:
        if p["numero"] == nombre:
            return p
    raise KeyError("la plantilla %s no tiene el pin %s (tiene %s)" % (
        plantilla.get("nombre"), nombre, ", ".join(p["nombre"] for p in pines)))


_ATR_COMUN = {"instID": "0", "Stretchable": "1", "Moveable": "1", "LabelSelectable": "1",
              "Selectable": "1", "LockedPenColor": "0", "LockedBrushColor": "0", "Layer": "511"}


class Generador(object):
    """Arma un esquematico sobre la base vacia de Multisim."""

    def __init__(self, base=BASE_VACIA, nombre_circuito=None):
        self.dis = Diseno(base)
        self.nombre = nombre_circuito or texto(self.dis.hoja.attrib.get("Title", "")) or "circuito"
        self._sig = 700000000
        self.componentes = {}           # refdes -> dict(pines={nombre: (x, y, conector_id)}, caja)
        self.uniones = {}               # (x, y) -> id
        self._conectores = {}           # id -> elemento con ConnectList (pines y uniones)
        self.cables = []                # (id, puntos)

    def nuevo_id(self):
        self._sig += 8
        return str(self._sig)

    # componentes
    def agregar(self, plantilla, refdes, x, y, orientacion=0, valor=None, ancla=None, rotulo=None,
                valores=None, clave_ref=None, red_global=None, posicion=None, tecla=None):
        """Coloca `plantilla` con su pin `ancla` (por defecto el '1') en (x, y) unidades.

        valor    valor principal ('91k', '10n', '12')
        valores  {parametro: texto} con los nombres del catalogo (amp, f, v1...)
        clave_ref  nombre con que se citan sus pines en cable() (por defecto el refdes;
                   las masas se llaman todas '0' en Multisim y necesitan una clave propia)
        red_global nombre de la red global de un simbolo de alimentacion (VCC, VDD, 24V...):
                   va en el NetModifier NI_EWB_NET_GLOBAL de su pin, no en el refdes
        Devuelve {nombre_pin: (x, y)} en coordenadas globales.
        """
        valores = dict(valores or {})
        if valor is not None:
            valores.setdefault("valor", valor)
        del_modelo = {k: valores.pop(k) for k in list(valores) if k in plantilla.get("modelo", {})}
        o = matriz_orientacion(orientacion)
        pines = plantilla["pines"]
        a = pin_plantilla(plantilla, ancla)
        ax, ay = o.punto(a["x"], a["y"])
        coloc = o.por(Matriz(1, 0, 0, 1, x - ax, y - ay)).redonda()
        mapa_id, mapa_ci = {}, {}
        sym = ET.fromstring(plantilla["simbolo"])
        logico = [ET.fromstring(t) for t in plantilla["logico"]]
        for e in sym.iter():
            if "ID" in e.attrib and e.tag == "Item" and len(e):
                mapa_id[e.attrib["ID"]] = self.nuevo_id()
        for it in logico:
            mapa_ci[it.attrib["CiID"]] = self.nuevo_id()
        sym_id_nuevo = mapa_id[sym.attrib["ID"]]
        ci_nuevo = mapa_ci[logico[0].attrib["CiID"]]
        circ = self.dis.circuito_id
        # simbolo
        sym.set("ID", sym_id_nuevo)
        s = sym[0]
        s.set("CiComponent", ci_nuevo)
        s.set("OrientationFlip", str(orientacion))
        if plantilla.get("paquete"):
            s.set("FileDataPackageID", cadena("X_%x" % int(self.nuevo_id())))
        for e in s.iter():
            if e.tag == "Item" and e.attrib.get("ID") in mapa_id:
                e.set("ID", mapa_id[e.attrib["ID"]])
            if e.attrib.get("PortID") in mapa_ci:
                e.set("PortID", mapa_ci[e.attrib["PortID"]])
        caja = plantilla.get("caja")
        if caja:
            p0, p1 = coloc.punto(caja[0], caja[1]), coloc.punto(caja[2], caja[3])
            caja_g = (min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1]))
        else:
            xs = [coloc.punto(p["x"], p["y"])[0] for p in pines]
            ys = [coloc.punto(p["x"], p["y"])[1] for p in pines]
            caja_g = (min(xs), min(ys), max(xs), max(ys))
        # textos primero (el lugar de los rotulos depende de cuantas lineas ocupa el valor)
        lineas_valor, variable = 1, None
        for ob in s.find("Objects"):
            k = ob.attrib.get("Class", "")
            e = ob[0]
            if k == "CIITSymTextCompName":
                # masas y alimentaciones globales no muestran nombre; el resto, su refdes
                if plantilla.get("familia") != "POWER_SOURCES" or e.attrib.get("Output", "") != "":
                    e.set("Output", cadena(refdes))
            elif k == "CIITSymTextCompValue":
                if plantilla.get("rotulo") and "{" not in plantilla["rotulo"]:
                    e.set("Output", cadena(plantilla["rotulo"]))      # rotulo fijo del catalogo
                elif valores:
                    e.set("Output", cadena(rotulo_valor(plantilla, valores, texto(e.attrib.get("Output", "")))))
                elif del_modelo:
                    e.set("Output", cadena(rotulo_modelo(plantilla, del_modelo)))
                lineas_valor = max(1, len(texto(e.attrib.get("Output", "")).strip("\n").split("\n")))
            elif k == "CIITVariableSymText":
                variable = e                     # el "50 %" de potenciometros y capacitores variables
                if posicion is not None:         # Multisim lo rehace al abrir; el dibujo lo lee de aqui
                    e.set("Output", cadena("%g %%" % posicion))
        etiquetas = rotulo or self._rotulos(caja_g, pines, coloc, lineas_valor + (1 if variable is not None else 0))
        for ob in s.find("Objects"):
            k = ob.attrib.get("Class", "")
            e = ob[0]
            if k.startswith("CIITSymText"):
                lx, ly = etiquetas.get(k, (caja_g[2] + 2, caja_g[1]))
                Matriz(1, 0, 0, 1, lx, ly).poner(e)
                if rotulo is None:
                    # la regla de posiciones_rotulos supone texto alineado arriba a la izquierda;
                    # algunas plantillas (J310, inductor, diodos) lo traen centrado o a la derecha
                    e.set("HorizontalAlign", "0")
                    e.set("VerticalAlign", "0")
            elif e is variable and rotulo is None:
                vx, vy = etiquetas["CIITSymTextCompValue"]
                Matriz(1, 0, 0, 1, vx, vy + 14 * lineas_valor).poner(e)
                e.set("HorizontalAlign", "0")
                e.set("VerticalAlign", "0")
            else:
                Matriz.de(e).por(coloc).redonda().poner(e)
        for capa in s.iter("CIITAnimationLayerComp"):
            objs = capa.find("Objects")
            if objs is None:
                continue
            for o in objs:
                if len(o):
                    Matriz.de(o[0]).por(coloc).redonda().poner(o[0])
        pines_g = {}
        puertos = {}
        for ps in pines_directos(s):
            nombre = texto(ps.attrib.get("PinName", ""))
            puertos[nombre] = ps.attrib.get("PortID")
            for pc_item in ps.find("Objects"):
                if pc_item.attrib.get("Class") == "CIITPinConnectorComp":
                    pc = pc_item[0]
                    gx, gy = Matriz.de(pc).por(Matriz.de(ps)).punto(float(pc.attrib["ptCenterX"]), float(pc.attrib["ptCenterY"]))
                    pines_g[nombre] = (round(gx), round(gy), pc_item.attrib["ID"])
                    self._conectores[pc_item.attrib["ID"]] = pc
        if red_global:
            for el in s.iter("Element"):
                if texto(el.attrib.get("NetModifier", "")) == "NI_EWB_NET_GLOBAL":
                    for it in el:
                        it.set("Value", cadena(red_global))
                        it.set("Guid", "{%s}" % str(uuid.uuid5(uuid.NAMESPACE_URL, "ms14-red-global/" + red_global)).upper())
        if tecla:
            # el rotulo "Key=A" / "Key = A" del simbolo
            for el in sym.iter():
                out = el.attrib.get("Output")
                if out and "Key" in texto(out):
                    el.set("Output", cadena(re.sub(r"Key(\s*)=(\s*)\w+", lambda m: "Key%s=%s%s" % (m.group(1), m.group(2), tecla), texto(out))))
        self.dis.objetos.append(sym)
        # logica
        for it in logico:
            it.set("CiID", mapa_ci[it.attrib["CiID"]])
            e = it[0]
            for k in ("Component", "Model"):
                if e.attrib.get(k) in mapa_ci:
                    e.set(k, mapa_ci[e.attrib[k]])
            if "Circuit" in e.attrib:
                e.set("Circuit", circ)
            if "Scope" in e.attrib:
                e.set("Scope", circ)
            for lista in ("Ports", "Nodes"):
                l = e.find(lista)
                if l is not None:
                    for i in l:
                        if i.attrib.get("CiID") in mapa_ci:
                            i.set("CiID", mapa_ci[i.attrib["CiID"]])
            if e.tag == "CiComponent":
                if posicion is not None:
                    poner_posicion(e, posicion)
                e.set("LocalName", cadena(refdes))
                e.set("SymCompID", sym_id_nuevo)
                e.set("InstanceID", "{%s}" % str(uuid.uuid4()).upper())
                if valores:
                    poner_parametros(e, plantilla, valores)
                if tecla:
                    poner_tecla(e, tecla)
            self.dis.elementos.append(it)
        if del_modelo:
            for it in logico:
                if it[0].tag == "CiModel":
                    aplicar_modelo(it[0], logico[0][0], plantilla, del_modelo, refdes)
        cc = self.dis.ci[circ]
        for it in logico:
            lista = {"CiComponent": "Components", "CiModel": "Models"}.get(it[0].tag)
            if lista:
                ET.SubElement(cc.find(lista), "Item", {"CiID": it.attrib["CiID"]})
        if plantilla.get("instrumento") and self.dis.instrumentos is not None:
            nodo = ET.fromstring(plantilla["instrumento"])
            nodo.set("CompLongName", cadena("%s#1/%s:" % (refdes, self.nombre)))
            self.dis.instrumentos.append(nodo)
        self.componentes[clave_ref or refdes] = {"pines": pines_g, "caja": caja_g, "plantilla": plantilla,
                                                 "puertos": puertos}
        return {k: (v[0], v[1]) for k, v in pines_g.items()}

    def _rotulos(self, caja, pines, coloc, lineas=1):
        lin = Matriz(coloc.a, coloc.b, coloc.c, coloc.d, 0, 0)
        pg = []
        for p in pines:
            x, y = coloc.punto(p["x"], p["y"])
            dx, dy = lin.punto(*(p.get("dir") or (0, 0)))
            pg.append((x, y, (int(round(dx)), int(round(dy)))))
        return posiciones_rotulos(caja, pg, lineas)

    # uniones y cables
    def union(self, x, y):
        clave = (round(x), round(y))
        if clave in self.uniones:
            return self.uniones[clave]
        jid = self.nuevo_id()
        it = ET.SubElement(self.dis.objetos, "Item", {"ID": jid, "Class": "CODPinComp"})
        atr = dict(Class="CODPinComp", **_ATR_COMUN)
        atr.update({"Text": "", "Internal": "0", "CenterX": str(clave[0]), "CenterY": str(clave[1]),
                    "Mobility": "0", "PenColor": "255", "Pen-Style": "0", "Pen-Width": "1",
                    "Pen-Color": "255", "Hidden": "0"})
        j = ET.SubElement(it, "CODPinComp", atr)
        eo = ET.SubElement(j, "ElectricalObject", {"HiddenName": "0"})
        ET.SubElement(eo, "ModifierInfo")
        ET.SubElement(j, "ConnectList")
        self.uniones[clave] = jid
        self._conectores[jid] = j
        return jid

    def conector_pin(self, refdes, pin):
        c = self.componentes[refdes]
        if pin not in c["pines"]:
            num = [k for k, p in zip(c["plantilla"]["pines"], c["plantilla"]["pines"]) if p["numero"] == pin]
            if num:
                pin = num[0]["nombre"]
        x, y, cid = c["pines"][pin]
        return cid, (x, y)

    def _extremo(self, destino_id, destino_clase, x, y):
        pid = self.nuevo_id()
        it = ET.SubElement(self.dis.referidos, "Item", {"ID": pid, "Class": "CODPinComp"})
        atr = dict(Class="CODPinComp", **_ATR_COMUN)
        atr.update({"Text": "", "Internal": "0", "CenterX": str(round(x)), "CenterY": str(round(y)),
                    "Mobility": "1", "Pen-Style": "5", "Pen-Width": "1", "Pen-Color": "0", "Hidden": "0"})
        p = ET.SubElement(it, "CODPinComp", atr)
        eo = ET.SubElement(p, "ElectricalObject", {"HiddenName": "0"})
        ET.SubElement(eo, "ModifierInfo")
        cl = ET.SubElement(p, "ConnectList")
        ET.SubElement(cl, "Item", {"ID": destino_id, "Class": destino_clase})
        ET.SubElement(self._conectores[destino_id].find("ConnectList"), "Item", {"ID": pid, "Class": "CODPinComp"})
        return pid

    def nodo(self, nombre, pines, plantilla_nodo):
        """Nodo logico (CiNode) de un grupo de pines conectados por cables.

        Multisim lo reconstruye al abrir, pero sin el los cables se dibujan sin color: se
        escribe como lo guarda el propio Multisim (un nodo por grupo; cada masa local es
        un nodo '0'). pines: [(clave_ref, pin)]. Devuelve el CiID del nodo.
        """
        nid = self.nuevo_id()
        circ = self.dis.circuito_id
        it = ET.SubElement(self.dis.elementos, "Item", {"CiID": nid, "Class": "CiNode"})
        n = ET.SubElement(it, "CiNode", {"Class": "CiNode", "LocalName": cadena(str(nombre)), "Circuit": circ})
        n.append(ET.fromstring(plantilla_nodo))
        ps = ET.SubElement(n, "Ports")
        for clave, pin in pines:
            c = self.componentes[clave]
            if pin not in c["puertos"]:
                pin = [q["nombre"] for q in c["plantilla"]["pines"] if q["numero"] == pin][0]
            pid = c["puertos"][pin]
            ET.SubElement(ps, "Item", {"CiID": pid})
            for e in self.dis.elementos:
                if e.attrib.get("CiID") == pid:
                    lista = e[0].find("Nodes")
                    if lista is None:
                        lista = ET.SubElement(e[0], "Nodes")
                    ET.SubElement(lista, "Item", {"CiID": nid})
        ET.SubElement(self.dis.ci[circ].find("Nodes"), "Item", {"CiID": nid})
        return nid

    def cable(self, a, b, puntos, nodo=None, color=None):
        """Cable de `a` a `b` por `puntos` (lista de (x, y), incluye ambos extremos).

        a, b: ("pin", refdes, pin) o ("union", x, y). nodo: CiID del CiNode de su red.
        """
        ids = []
        for extremo, (x, y) in ((a, puntos[0]), (b, puntos[-1])):
            if extremo[0] == "pin":
                cid, pos = self.conector_pin(extremo[1], extremo[2])
                if (round(pos[0]), round(pos[1])) != (round(x), round(y)):
                    raise ValueError("el cable no llega a %s.%s: %s frente a %s" % (extremo[1], extremo[2], (x, y), pos))
                ids.append(self._extremo(cid, "CIITPinConnectorComp", x, y))
            else:
                jid = self.union(extremo[1], extremo[2])
                ids.append(self._extremo(jid, "CODPinComp", x, y))
        lid = self.nuevo_id()
        it = ET.SubElement(self.dis.objetos, "Item", {"ID": lid, "Class": "CIITLinkComp"})
        atr = dict(Class="CIITLinkComp", **_ATR_COMUN)
        atr.update({"ArrowAtSource": "0", "ArrowAtTarget": "0", "LineHidden": "0", "PenColor": "255",
                    "FgColor": "0", "BgColor": "16777215", "Pen-Style": "0", "Pen-Width": "1",
                    "Pen-Color": "255", "Hidden": "0", "ShowWhenNetSet": "0",
                    "Connect1": ids[0], "Connect2": ids[1], "IsElvisHiddenWireFlags": "0"})
        if nodo:
            atr["Node"] = nodo
        if color is not None:
            atr["PenColor"] = atr["Pen-Color"] = str(int(color))
        l = ET.SubElement(it, "CIITLinkComp", atr)
        pts = ET.SubElement(l, "Points")
        for x, y in puntos:
            ET.SubElement(pts, "Item", {"X": str(round(x)), "Y": str(round(y))})
        eo = ET.SubElement(l, "ElectricalObject", {"HiddenName": "0"})
        ET.SubElement(eo, "ModifierInfo")
        self.cables.append((lid, [(round(x), round(y)) for x, y in puntos]))
        return lid

    def tamano_hoja(self, ancho_pulg, alto_pulg):
        self.dis.diagrama.set("PageWidth", repr(float(ancho_pulg)))
        self.dis.diagrama.set("PageHeight", repr(float(alto_pulg)))

    # osciloscopio: parametro UHIN -> clave de sus propiedades en el .ms14 (XSC de 2 canales, XSC4 de 4)
    _OSC = {"XSC": {"base": "NI_EWB_TIMEBASE_SCALE_VALUE", "a": "NI_EWB_A_CHANNEL_SCALE_VALUE",
                    "b": "NI_EWB_B_CHANNEL_SCALE_VALUE", "pa": "NI_EWB_A_CHANNEL_POSITION_VALUE",
                    "pb": "NI_EWB_B_CHANNEL_POSITION_VALUE", "nivel": "NI_EWB_TRIGGERBASE_TRIGGERLEVEL"},
            "XSC4": {"base": "NI_EWB_4CH_SCOPE_TIMEBASE_SCALE_VALUE",
                     "nivel": "NI_EWB_4CH_SCOPE_TRIGGERBASE_TRIGGERLEVEL",
                     "c": "NI_EWB_4CH_SCOPE_CHANNELSCALEVALUE", "p": "NI_EWB_4CH_SCOPE_CHANNELPOSITIONVALUE"}}

    def ajustar_osciloscopio(self, refdes, tipo, osc):
        """Escala de tiempo (s/div), V/div y posicion (div) de cada canal y nivel de disparo (V) del
        osciloscopio `refdes`, para que al simular se vea la onda sin tocar nada.
        osc: {'base': 1e-6, 'a': 2, 'b': 5, 'pa': 0, 'pb': -3, 'nivel': 6} o {'c1': .., 'p1': ..} (XSC4)."""
        nodo = None
        for n in (self.dis.instrumentos if self.dis.instrumentos is not None else []):
            if n.attrib.get("CompLongName") == cadena("%s#1/%s:" % (refdes, self.nombre)):
                nodo = n
        if nodo is None:
            raise ValueError("no encuentro los datos del instrumento %s" % refdes)
        claves = self._OSC[tipo]
        elementos = [e for e in nodo.iter("Element")]

        def poner(clave, valor, ocurrencia=0):
            vistos = 0
            for e in elementos:
                if e.attrib.get("Key") == cadena(clave):
                    if vistos == ocurrencia:
                        e.find("CDataElement").set("Data", "%.6g" % float(valor))
                        return
                    vistos += 1
            raise ValueError("el instrumento %s no tiene %s" % (refdes, clave))
        for k, v in osc.items():
            if k in claves and k not in ("c", "p"):
                poner(claves[k], v)
            elif tipo == "XSC4" and k[:1] in ("c", "p") and k[1:].isdigit():
                poner(claves[k[0]], v, int(k[1:]) - 1)
            else:
                raise ValueError("%s no tiene el ajuste '%s'" % (tipo, k))

    def simulacion(self, tstop, paso, desde_cero=False):
        """Ajustes de la simulacion interactiva (el boton Run) y del analisis transitorio: paso maximo
        `paso` y, con `desde_cero`, condiciones iniciales en cero (un oscilador arranca solo; desde el
        punto de operacion puede quedarse quieto). Sin esto Multisim usa el paso automatico, demasiado
        grande para senales de MHz. La plantilla es la de un ejemplo de NI sin nodos propios."""
        with open(os.path.join(AQUI, "simulacion_base.txt"), encoding="utf-8") as fh:
            s = fh.read()
        ic = "uic" if desde_cero else "auto_ic"

        def ajustar(s, ini, tstop_nuevo=None):
            t = s.index("TRAN:list{", ini)
            a = s.index("ANALYSIS:list{", t)
            nivel, b = 0, a
            for b in range(a, len(s)):                # la llave que cierra ANALYSIS:list{...}
                if s[b] == "{":
                    nivel += 1
                elif s[b] == "}":
                    nivel -= 1
                    if nivel == 0:
                        break
            bloque = s[a:b]
            bloque = bloque.replace("TMAX:string{calculate}", "TMAX:double{%g}" % paso)
            bloque = bloque.replace("IC:string{auto_ic}", "IC:string{%s}" % ic)
            if tstop_nuevo is not None:
                bloque = re.sub(r"TSTOP:double\{[^}]*\}", "TSTOP:double{%g}" % tstop_nuevo, bloque)
            return s[:a] + bloque + s[b:]
        # primero la simulacion interactiva (DEFAULT_INST_SETTINGS), despues el analisis transitorio
        s = ajustar(s, s.index("DEFAULT_INST_SETTINGS:list{"))
        s = ajustar(s, 0, tstop)
        self.dis.diagrama.set("SimState", s)

    def guardar(self, ruta):
        # el titulo de la hoja NO se cambia: Multisim lo usa como clave del circuito en
        # varias tablas del proyecto y, si no coincide, abre el archivo sin componentes
        self.dis.guardar(ruta)


# ---------------------------------------------------------------- valores

_PREFIJOS = {"T": 1e12, "G": 1e9, "M": 1e6, "MEG": 1e6, "k": 1e3, "K": 1e3, "": 1.0, "m": 1e-3,
             "u": 1e-6, "µ": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}


def numero(valor):
    """'91k' -> 91000.0, '10u' -> 1e-05, '600n' -> 6e-07 (unidad final opcional)."""
    m = re.match(r"^\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*([Mm][Ee][Gg]|[TGMkKmuµnpf]?)", str(valor))
    if not m:
        raise ValueError("valor no reconocido: %r" % valor)
    pre = m.group(2)
    return float(m.group(1)) * (1e6 if pre.upper() == "MEG" else _PREFIJOS[pre])   # meg/MEG = mega


_UNIDAD = {"RESISTOR": "Ω", "POTENTIOMETER": "Ω", "CAPACITOR": "F", "CAP_ELECTROLIT": "F",
           "VARIABLE_CAPACITOR": "F", "INDUCTOR": "H", "VARIABLE_INDUCTOR": "H"}


def _bonito(v):
    return str(v).replace("u", "µ")


def rotulo_valor(plantilla, valores, actual=""):
    """Texto del rotulo de valor como lo pone Multisim: '91kΩ', '10µF', '1Vpk 1kHz 0°'."""
    fmt = plantilla.get("rotulo")
    if not fmt:
        return actual
    datos = {k: _bonito(v) for k, v in valores.items()}
    for k in plantilla.get("parametros", {}):
        if k not in datos:
            datos[k] = _bonito(valor_parametro_actual(plantilla, k))
    try:
        txt = fmt.format(**datos)
    except (KeyError, IndexError):
        return actual
    # no repetir la unidad si el usuario ya la escribio (10uF -> 10µF, no 10µFF)
    for u in ("Ω", "F", "H", "V", "A", "Hz"):
        txt = txt.replace(u + u, u)
    return txt


def valor_parametro_actual(plantilla, nombre):
    idx = plantilla.get("parametros", {}).get(nombre)
    if idx is None:
        return ""
    for t in plantilla.get("logico", [])[:1]:
        e = ET.fromstring(t)
        for pl in e.iter("CiaParamList"):
            ps = pl.find("parameters")
            if ps is not None and len(ps) > idx:
                return texto(ps[idx].attrib.get("Value", ""))
            break
    return ""


def _modelo_cristal(texto_modelo, valores):
    """Valores LS CS RS CO del .SUBCKT de un cristal, con los pedidos encima (f fija CS)."""
    actuales = {}
    for k in ("LS", "CS", "RS", "CO"):
        m = re.search(r"(?m)^\s*%s\s+\S+\s+\S+\s+(\S+)" % k, texto_modelo)
        actuales[k] = float(m.group(1)) if m else None
    for k, v in valores.items():
        if k != "f":
            actuales[k.upper()] = numero(sin_unidad(str(v)))
    if "f" in valores:
        import math
        f = numero(sin_unidad(str(valores["f"])))
        actuales["CS"] = 1.0 / ((2 * math.pi * f) ** 2 * actuales["LS"])
    return actuales


def _reescribir_cristal(t, vals, nombre=None):
    for k, v in vals.items():
        t = re.sub(r"(?m)^(\s*%s\s+\S+\s+\S+\s+)\S+" % k, lambda m: m.group(1) + "%.6g" % v, t)
    t = re.sub(r"(?m)^\* LS=.*$", "* LS= %.6g CS= %.6g RS= %.6g CO= %.6g" % (vals["LS"], vals["CS"], vals["RS"], vals["CO"]), t)
    if nombre:
        t = re.sub(r"(?im)^(\.SUBCKT\s+)\S+", lambda m: m.group(1) + nombre, t, count=1)
    return t


def aplicar_modelo(cimodel, cicomp, plantilla, valores, refdes):
    """Reescribe el .SUBCKT del modelo con los parametros pedidos y le da nombre propio."""
    cs = next(cimodel.iter("CiaCString"), None)
    if cs is None:
        raise ValueError("%s no tiene texto de modelo" % plantilla.get("clave"))
    t = texto(cs.attrib.get("String", ""))
    vals = _modelo_cristal(t, valores)
    nombre = re.sub(r"[^A-Za-z0-9_]", "_", "%s_%s" % (texto(cimodel.attrib.get("LocalName", "XTAL")), refdes))
    cs.set("String", cadena(_reescribir_cristal(t, vals, nombre)))
    cimodel.set("LocalName", cadena(nombre))
    # copia del texto que guarda el componente (la de la base de datos) y nombre de la pieza:
    # Multisim rotula el cristal con ese nombre, que ya no es el de la base
    import math
    fs = 1.0 / (2 * math.pi * math.sqrt(vals["LS"] * vals["CS"]))
    for col in cicomp.iter("CiaCollString"):
        cadenas = list(col.find("strings"))
        for it in cadenas:
            v = texto(it.attrib.get("Value", ""))
            if ".SUBCKT" in v.upper() and "LS" in v:
                it.set("Value", cadena(_reescribir_cristal(v, vals)))
        if len(cadenas) > 1:
            cadenas[1].set("Value", cadena("XTAL_%.6gMHz" % (fs / 1e6)))
        break
    return vals


def rotulo_modelo(plantilla, valores):
    """Rotulo de un cristal: su frecuencia serie (de f, o de ls y cs)."""
    import math
    if "f" in valores:
        f = numero(sin_unidad(str(valores["f"])))
    elif "ls" in valores and "cs" in valores:
        f = 1.0 / (2 * math.pi * math.sqrt(numero(sin_unidad(str(valores["ls"]))) * numero(sin_unidad(str(valores["cs"])))))
    else:
        return plantilla.get("valor", "")
    for div, pre in ((1e6, "M"), (1e3, "k"), (1, "")):
        if f >= div:
            return ("%.6g" % (f / div)) + pre + "Hz"
    return "%gHz" % f


_RX_VALOR = re.compile(r"^\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*(MEG|meg|[TGMkKmuµnpf])?"
                       r"(ohm|Ohm|Ω|F|H|Hz|Vpk|Vrms|V|A|s|°)?\s*$")


def sin_unidad(v):
    """'10uF' -> '10u', '500f' -> '500f' (femto), '4.7kOhm' -> '4.7k', '12V' -> '12'.

    La unidad solo se quita si va despues del numero y de su prefijo; un texto que no es
    numero (un parametro del circuito) queda igual."""
    v = v.replace("µ", "u")
    m = _RX_VALOR.match(v)
    if not m:
        return v
    return m.group(1) + (m.group(2) or "")


def poner_posicion(ci, porciento):
    """Posicion inicial del cursor de un potenciometro o capacitor variable: es la linea
    '50.0 VARIABLE setting' del codigo interactivo (y de su copia en el componente)."""
    for e in ci.iter():
        for atr in ("String", "Value"):
            v = e.attrib.get(atr)
            if v and "VARIABLE" in v and "setting" in v:
                t = re.sub(r"(?m)^(\*\s*)[-0-9.]+(\s+VARIABLE\s+setting)",
                           lambda m: m.group(1) + "%.1f" % float(porciento) + m.group(2), texto(v))
                e.set(atr, cadena(t))


def tecla_de(plantilla):
    """Tecla con que se acciona una pieza interactiva (potenciometro, interruptor), o None."""
    for x in (plantilla.get("logico") if isinstance(plantilla.get("logico"), list) else [plantilla.get("logico", "")]):
        m = re.search(r"<CiaParamList[^>]*>\s*<doubles[^>]*?(?:/>|>.*?</doubles>)\s*<strings>\s*<Item Value=\"&amp;ASC([A-Z]|Space)\"",
                      x or "", re.S)
        if m:
            return m.group(1)
    return None


def poner_tecla(ci, tecla):
    """La tecla de una pieza interactiva: primer texto de su CiaParamList y de su dialogo de propiedades."""
    for tag in ("CiaParamList", "CiaProperDlg"):
        for pl in ci.iter(tag):
            ss = pl.find("strings")
            if ss is not None and len(ss) and re.match(r"^([A-Z]|Space)$", texto(ss[0].attrib.get("Value", ""))):
                ss[0].set("Value", cadena(tecla))


def poner_parametros(ci, plantilla, valores):
    """Escribe {parametro: texto} en el CiaParamList del CiComponent (texto y su double)."""
    indices = plantilla.get("parametros", {})
    pl = next(ci.iter("CiaParamList"), None)
    if pl is None:
        return
    ps, ds = pl.find("parameters"), pl.find("doubles")
    viejo = texto(ps[indices["valor"]].attrib.get("Value", "")) if (ps is not None and "valor" in indices
                                                                    and len(ps) > indices["valor"]) else None
    for nombre, idx in plantilla.get("banderas", {}).items():
        if nombre in valores and ps is not None and len(ps) > idx:
            ps[idx].set("Value", cadena("1"))
            if ds is not None and len(ds) > idx:
                ds[idx].set("Value", "1.")
    for nombre, v in valores.items():
        if nombre not in indices:
            raise KeyError("%s no tiene el parametro %s" % (plantilla.get("clave"), nombre))
        idx = indices[nombre]
        limpio = sin_unidad(str(v))
        if ps is not None and len(ps) > idx:
            ps[idx].set("Value", cadena(limpio))
        if ds is not None and len(ds) > idx:
            try:
                ds[idx].set("Value", _num(numero(limpio)) if abs(numero(limpio)) >= 1e-3 or numero(limpio) == 0
                            else repr(numero(limpio)))
            except ValueError:
                pass
    # copias de texto del valor que guarda el dialogo de propiedades ('4.7n', '4.7nF')
    if viejo and "valor" in valores:
        nuevo = sin_unidad(str(valores["valor"]))
        for cs in ci.iter("CiaCString"):
            t = texto(cs.attrib.get("String", ""))
            if t == viejo:
                cs.set("String", cadena(nuevo))
            elif t.startswith(viejo) and len(t) <= len(viejo) + 2 and not t[len(viejo):].isdigit():
                cs.set("String", cadena(_bonito(nuevo) + t[len(viejo):]))
