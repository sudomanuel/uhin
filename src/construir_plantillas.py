# -*- coding: utf-8 -*-
"""
construir_plantillas.py - Arma plantillas_ms.json con los componentes de Multisim que usa UHIN.

Cada plantilla se saca de un diseno real (ejemplos de NI, disenos del usuario o archivos
cosechados con multisim_com.cosechar), normalizada a su marco propio: simbolo sin giro,
pines en coordenadas locales, y la parte logica (CiComponent, CiPort, CiModel) sin
conexiones. El catalogo de abajo dice que tipo buscar y donde va cada parametro dentro del
CiaParamList del componente (pares bandera/valor en las fuentes).

    python construir_plantillas.py            # reconstruye plantillas_ms.json
    python construir_plantillas.py --lista    # muestra lo que hay

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import glob
import json
import os
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import msdiseno  # noqa: E402

SALIDA = os.path.join(AQUI, "plantillas_ms.json")
CARPETAS = [
    os.path.join(AQUI, "cosecha"),
    r"C:\Users\Public\Documents\National Instruments\Circuit Design Suite 14.0\samples",
    os.path.expanduser(r"~\Documents\National Instruments\Circuit Design Suite 14.0"),
    os.path.expanduser(r"~\Downloads\LABO DE RADIOCO"),
]

# clave: (grupo, familia, nombre, parametros {nombre: indice}, rotulo, descripcion)
CATALOGO = {
    # pasivos
    "res": ("Basic", "RESISTOR", "RESISTOR_VIRTUAL", {"valor": 1}, "{valor}Ω", "resistencia"),
    "pot": ("Basic", "POTENTIOMETER", "POTENTIOMETER_VIRTUAL", {"valor": 5, "paso": 3}, "{valor}Ω\nKey=A",
            "potenciometro (pines 1, 2 = cursor, 3)"),
    "cap": ("Basic", "CAPACITOR", "CAPACITOR_VIRTUAL", {"valor": 1, "ic": 5}, "{valor}F", "capacitor"),
    "cape": ("Basic", "CAP_ELECTROLIT", "CAP_ELECTROLIT_VIRTUAL", {"valor": 1, "ic": 5}, "{valor}F",
             "capacitor electrolitico (pin 1 = +)"),
    "capv": ("Basic", "VARIABLE_CAPACITOR", "VARIABLE_CAPACITOR_VIRTUAL", {"valor": 5, "paso": 3},
             "{valor}F\nKey=A", "capacitor variable"),     # dos renglones, como los rehace Multisim
    "ind": ("Basic", "INDUCTOR", "INDUCTOR_VIRTUAL", {"valor": 1, "ic": 5}, "{valor}H", "inductor"),
    "trafo": ("Basic", "TRANSFORMER", "1P1S", {}, None, "transformador 1 primario 1 secundario"),
    "trafo_2p": ("Basic", "TRANSFORMER", "2P1S", {}, None, "transformador 2 primarios 1 secundario"),
    "trafo_ct": ("Basic", "TRANSFORMER", "1P2S", {}, None, "transformador con secundario partido"),
    "spst": ("Basic", "SWITCH", "SPST", {}, None, "interruptor simple (tecla en Multisim)"),
    "spdt": ("Basic", "SWITCH", "SPDT", {}, "Key = Space", "conmutador: 2 es el comun; arranca en 1, la otra posicion es 3"),
    "pulsador": ("Electro_Mechanical", "MOMENTARY_SWITCHES", "PB_NO", {}, "Key = Space", "pulsador normalmente abierto"),
    "sw_vc": ("Basic", "SWITCH", "VOLTAGE_CONTROLLED_SPST", {"von": 1, "voff": 3, "ron": 5, "roff": 7}, None,
              "interruptor controlado por tension (inA outA; ctrlp ctrln)"),
    "rele5": ("Basic", "RELAY", "EDR201A05", {}, None, "rele de 5 V (bobina L1 L2, contacto C1 C2)"),
    "rele24": ("Basic", "RELAY", "EDR201A24", {}, None, "rele de 24 V (bobina L1 L2, contacto C1 C2)"),
    # fuentes
    "vdc": ("Sources", "POWER_SOURCES", "DC_POWER", {"valor": 1}, "{valor}V", "fuente DC (pin 1 = +)"),
    "vcc": ("Sources", "POWER_SOURCES", "VCC", {"valor": 0}, "{valor}V", "alimentacion global VCC"),
    "vdd": ("Sources", "POWER_SOURCES", "VDD", {"valor": 0}, "{valor}V", "alimentacion global VDD"),
    "vee": ("Sources", "POWER_SOURCES", "VEE", {"valor": 0}, "{valor}V", "alimentacion global VEE"),
    "gnd": ("Sources", "POWER_SOURCES", "GROUND", {}, None, "masa"),
    "vac": ("Sources", "SIGNAL_VOLTAGE_SOURCES", "AC_VOLTAGE",
            {"amp": 1, "offset": 3, "f": 5, "retardo": 7, "fase": 11, "ac": 13}, "{amp}Vpk {f}Hz {fase}°",
            "fuente senoidal (amplitud pico, frecuencia)"),
    "vacp": ("Sources", "POWER_SOURCES", "AC_POWER", {"vrms": 1, "f": 5, "fase": 11},
             "{vrms}Vrms {f}Hz {fase}°", "fuente de red (valor eficaz)"),
    "vpulso": ("Sources", "SIGNAL_VOLTAGE_SOURCES", "PULSE_VOLTAGE",
               {"v1": 1, "v2": 3, "retardo": 5, "subida": 7, "bajada": 9, "ancho": 11, "periodo": 13},
               "{v1} {v2} {ancho} {periodo}", "fuente de pulsos"),
    "reloj": ("Sources", "SIGNAL_VOLTAGE_SOURCES", "CLOCK_VOLTAGE", {"f": 1, "ciclo": 3, "v": 5},
              "{f}Hz {v}V", "reloj (onda cuadrada)"),
    "idc": ("Sources", "SIGNAL_CURRENT_SOURCES", "DC_CURRENT", {"valor": 1}, "{valor}A", "fuente de corriente"),
    # diodos
    "1N4148": ("Diodes", "SWITCHING_DIODE", "1N4148", {}, None, "diodo de conmutacion"),
    "1N914": ("Diodes", "DIODE", "1N914", {}, None, "diodo de senal"),
    "1N4001": ("Diodes", "DIODE", "1N4001", {}, None, "diodo rectificador"),
    "led": ("Diodes", "LED", "LED_red", {}, None, "LED rojo"),
    "diodo": ("Diodes", "DIODES_VIRTUAL", "DIODE", {}, None, "diodo ideal (virtual)"),
    # cristales (cosechados de la base de Multisim con cosechar.py)
    "cristal": ("Misc", "CRYSTAL", "HC-49/U_5MHz", {}, None,
                "cristal de cuarzo (X1 X2); modelo ls cs rs co o f=frecuencia serie"),
    # transistores
    "J310": ("Transistors", "JFET_N", "J310", {}, None, "JFET N de RF (reemplazo del 3N187)"),
    "2N2222A": ("Transistors", "BJT_NPN", "2N2222A", {}, None, "NPN de senal"),
    "2N2222": ("Transistors", "BJT_NPN", "2N2222", {}, None, "NPN de senal"),
    "2N3904": ("Transistors", "BJT_NPN", "2N3904", {}, None, "NPN de senal"),
    "2N3906": ("Transistors", "BJT_PNP", "2N3906", {}, None, "PNP de senal"),
    "BF517": ("RF", "RF_BJT_NPN", "BF517", {}, None, "NPN de RF"),
    "MRF927T1": ("RF", "RF_BJT_NPN", "MRF927T1", {}, None, "NPN de RF (banda ancha)"),
    "mosn_dep": ("Transistors", "TRANSISTORS_VIRTUAL", "MOS_N_DEP", {}, None, "MOSFET N de empobrecimiento (virtual)"),
    "mosn_4t": ("Transistors", "TRANSISTORS_VIRTUAL", "MOS_N_4T", {}, None, "MOSFET N de 4 terminales (virtual)"),
    "mosp_4t": ("Transistors", "TRANSISTORS_VIRTUAL", "MOS_P_4T", {}, None, "MOSFET P de 4 terminales (virtual)"),
    "IRFD110": ("Transistors", "MOS_ENH_N", "IRFD110", {}, None, "MOSFET N de enriquecimiento"),
    # amplificadores operacionales
    "741": ("Analog", "OPAMP", "741", {}, None, "operacional 741"),
    "UA741CD": ("Analog", "OPAMP", "UA741CD", {}, None, "operacional uA741"),
    "TL071ID": ("Analog", "OPAMP", "TL071ID", {}, None, "operacional JFET TL071"),
    "LF356BN": ("Analog", "OPAMP", "LF356BN", {}, None, "operacional JFET LF356"),
    # multiplicador analogico (cosechado de la base de Multisim con cosechar.py)
    "AD734": ("Analog", "SPECIAL_FUNCTION", "AD734AN", {}, None,
              "multiplicador analogico de 10 MHz: W = (X1-X2)(Y1-Y2)/U + Z, U = 10 V"),
    "AD633": ("Analog", "SPECIAL_FUNCTION", "AD633AN", {}, None,
              "multiplicador analogico de 4 cuadrantes: W = (X1-X2)(Y1-Y2)/10 V + Z"),
    # CMOS (cosechado de la base de Multisim con cosechar.py); en Multisim es digital ideal: el
    # derivado CD40106 le pone un modelo analogico (Schmitt a 12 V)
    "40106": ("CMOS", "CMOS_10V", "40106BP_10V", {}, None, "inversor Schmitt CD40106B (digital de Multisim)"),
    "4070": ("CMOS", "CMOS_10V", "4070BP_10V", {}, None, "XOR CD4070B (digital de Multisim)"),
    "4066": ("CMOS", "CMOS_10V", "4066BP_10V", {}, None, "4 llaves analogicas CD4066B (XSPICE de Multisim)"),
    "4069": ("CMOS", "CMOS_10V", "4069BCP_10V", {}, None, "inversor CD4069 (digital de Multisim)"),
    # instrumentos
    "XSC": ("Instruments", "SCOPE", "scope", {}, None, "osciloscopio de 2 canales (A+ A- B+ B- disparo)"),
    "XSC4": ("Instruments", "SCOPE_4CH", "scope_4ch", {}, None, "osciloscopio de 4 canales"),
    "XFC": ("Instruments", "FREQCOUNTER", "FreqCounter", {}, None, "frecuencimetro"),
    "XFG": ("Instruments", "FGEN", "fgen", {}, None, "generador de funciones (+ comun -)"),
    "XMM": ("Instruments", "MULMETER", "Mulmeter", {}, None, "multimetro"),
    "XBP": ("Instruments", "BODE", "bode", {}, None, "trazador de Bode (entrada +-, salida +-)"),
    "XNA": ("Instruments", "NETAN", "netan", {}, None, "analizador de redes"),
}


# parametros que no estan en el CiaParamList sino en el .SUBCKT del modelo
MODELOS = {
    "cristal": {"ls": "LS", "cs": "CS", "rs": "RS", "co": "CO", "f": None},
}


# piezas que no estan en la base de Multisim 14: se derivan de una que si esta, cambiandole el
# modelo SPICE (solo parametros SPICE3, los que entiende Multisim) y el nombre de la pieza
DERIVADOS = {
    "2N3819": {
        "base": "J310",
        "descripcion": "JFET N de uso general (modelo publico del fabricante, parametros SPICE3)",
        # IDSS = BETA*VTO^2 = 11,7 mA; VGS(off) = -3 V; Cgs 2,4 pF; Cgd 1,6 pF
        "modelo": ".SUBCKT 2N3819__JFET_N__1 10 20 30\n"
                  "J1 10 20 30 2N3819\n"
                  ".MODEL 2N3819 NJF (VTO=-3 BETA=1.304m LAMBDA=2.25m RD=1 RS=1 CGS=2.414p CGD=1.6p\n"
                  "+ PB=1 IS=33.57f FC=0.5)\n"
                  ".ENDS",
    },
    # NMOS Q1 del CD4007UB (par complementario + inversor de la serie 4000): compuerta pin 6, drenador pin 8,
    # fuente pin 7 (VSS, tambien el sustrato). Ley cuadratica como un JFET, pero de enriquecimiento:
    # ID = (BETA/2)(VGS - VT)^2. Nivel 1 ajustado a la hoja de datos (Intersil/TI): VT = 1,5 V (0,7 a 2,8 V),
    # BETA = KP W/L = 0,63 mA/V2 (IOL = 2,6 mA tipico con VDD = 10 V y VO = 0,5 V; minimo 1,4 mA),
    # LAMBDA = 0,018; 3 pF compuerta-fuente, 1 pF compuerta-drenador, 2 pF drenador-fuente y el diodo
    # drenador-sustrato.
    "CD4007N": {
        "base": "IRFD110",
        "descripcion": "NMOS del CD4007UB (Q1: G pin 6, D pin 8, S pin 7): nivel 1, VT 1,5 V, BETA 0,63 mA/V2",
        "modelo": ".SUBCKT CD4007N__MOS_ENH_N__1 1 2 3\n"
                  "M1 1 2 3 3 NCD4007 W=10u L=10u\n"
                  "CGS 2 3 3p\n"
                  "CGD 2 1 1p\n"
                  "CDS 1 3 2p\n"
                  "DSB 3 1 DSB4007\n"
                  ".MODEL NCD4007 NMOS (LEVEL=1 VTO=1.5 KP=0.63m LAMBDA=0.018)\n"
                  ".MODEL DSB4007 D (IS=1e-14)\n"
                  ".ENDS",
    },
    # AD633AN con modelo de comportamiento de su hoja de datos: el macromodelo del fabricante no
    # converge en el transitorio (ni en Multisim 14: "Timestep too small" en sus nodos internos
    # vnc / voos, con cualquier amplitud y paso). Misma pieza, mismos pines, solo cambia el modelo.
    "AD633": {
        "base": "AD633",
        "sub_viejo": "AD633",
        "renombrar": False,
        "descripcion": "multiplicador analogico AD633: W = (X1-X2)(Y1-Y2)/10 V + Z (modelo de la hoja de datos, 1 MHz)",
        "modelo": ".SUBCKT AD633__SPECIAL_FUNCTION__1 1 2 3 4 5 6 7 8\n"
                  "* AD633 de comportamiento (hoja de datos): W = (X1-X2)(Y1-Y2)/10 V + Z\n"
                  "* entradas de 10 Mohm, ancho de banda 1 MHz (un polo), consumo ~4 mA\n"
                  "RX 1 2 10MEG\n"
                  "RY 3 4 10MEG\n"
                  "RZ 6 0 10MEG\n"
                  "EXY 40 0 POLY(2) (1,2) (3,4) 0 0 0 0 0.1\n"
                  "RF 40 41 1k\n"
                  "CF 41 0 159.15p\n"
                  "EW 7 0 POLY(2) (41,0) (6,0) 0 1 1\n"
                  "RDC 8 5 6k\n"
                  ".ENDS",
    },
    # AD734AN (10 MHz) con modelo de comportamiento de su hoja de datos: el macromodelo del fabricante
    # deja la matriz singular en el transitorio del motor propio y Multisim se cae al abrirlo por la API.
    # Como el chip real, es un amplificador de error: W = A [(X1-X2)(Y1-Y2)/U - (Z1 - Z2)], A = 1e4 con
    # un polo en 1 kHz (10 MHz de ganancia por ancho de banda), U = 10 V fija (U0 U1 U2 ER DD sin uso).
    # Como multiplicador se une W con Z1 (hoja de datos): W = (X1-X2)(Y1-Y2)/10 V + Z2.
    # Pines del .SUBCKT en el orden del DIP-14: X1 X2 U0 U1 U2 Y1 Y2 VN ER Z2 Z1 W DD VP.
    "AD734": {
        "base": "AD734",
        "sub_viejo": "AD734/AD",
        "renombrar": False,
        "descripcion": "multiplicador analogico AD734 de 10 MHz: W = (X1-X2)(Y1-Y2)/10 V + Z2 con W unido a Z1"
                       " (modelo de la hoja de datos)",
        "modelo": ".SUBCKT AD734/AD__SPECIAL_FUNCTION__1 1 2 3 4 5 6 7 8 9 10 11 12 13 14\n"
                  "RX 1 2 50k\n"
                  "RY 6 7 50k\n"
                  "RZ 11 10 50k\n"
                  "EXY 40 0 POLY(2) (1,2) (6,7) 0 0 0 0 0.1\n"
                  "EE 41 0 POLY(3) (40,0) (11,0) (10,0) 0 1 -1 1\n"
                  "GA 0 42 41 0 1m\n"
                  "RA 42 0 10MEG\n"
                  "CA 42 0 15.9p\n"
                  "EW 12 0 42 0 1\n"
                  "RDC 14 8 3k\n"
                  "R3 3 0 1G\n"
                  "R4 4 0 1G\n"
                  "R5 5 0 1G\n"
                  "R9 9 0 1G\n"
                  "R13 13 0 1G\n"
                  ".ENDS",
    },
    # CD40106B (una de sus 6 compuertas) alimentado con 12 V. En Multisim es un d_inverter ideal (sin
    # histeresis ni umbrales): un oscilador RC no tendria la frecuencia del chip real. Aqui va un
    # modelo analogico de la hoja de datos (TI, CD40106B), interpolando entre 10 y 15 V:
    #   VT+ = 7,0 V, VT- = 4,7 V (histeresis 2,3 V), salida 0 / 12 V por ~250 ohm, retardo de
    #   propagacion ~140 ns por flanco (tipico de la hoja de datos entre 10 V y 15 V: 140 y 100 ns),
    #   medido en un oscilador RC: filtro de 1 k y 30 pF en la entrada, 50 pF en el nodo de estado y
    #   100 pF en la salida (flancos de ~50 ns). Con CB 60p, C7 200p y CO 200p da ~230 ns: el chip
    #   lento (maximo de la hoja de datos), para revisar que el rango de un potenciometro alcance.
    # Pines: 1I (entrada) y 1O (salida); VDD (pin 14) y VSS (pin 7) van a 12 V y a masa en el montaje
    # y en el modelo quedan dentro (fuente de 12 V interna), como en el simbolo de Multisim.
    "CD40106": {
        "base": "40106",
        "renombrar": True,
        "descripcion": "inversor Schmitt CD40106B a 12 V (1I entrada, 1O salida; modelo analogico de la hoja"
                       " de datos)",
        # el modelo cambia de nombre (CD40106B_12V): con el de la base, Multisim 14 rehace la plantilla
        # digital de la pieza; {modelo:N} pone el modelo de abajo con el .SUBCKT llamado N
        "reemplazos": [
            (r'String="&amp;ASCa%p_a  %t1I\?%t:d%t;1I %t1O\?%t:d%t;1O %m&#10;"',
             'String="&amp;ASCx%p %t1I %t1O %m&#10;"'),
            (r'String="&amp;ASCx%p %t[12] %t[12] %tVDD %tVSS %m&#10;"', 'String=""'),
            (r'String="&amp;ASC\.MODEL 40106B_10__CMOS_10V__1 d_inverter [^"]*"',
             'String="{modelo:CD40106B_12V__CMOS_10V__1}"'),
            (r'Value="&amp;ASC\.MODEL 40106B_10 d_inverter [^"]*"', 'Value="{modelo:CD40106B_12V}"'),
            (r'LocalName="&amp;ASC40106B_10__CMOS_10V__1"', 'LocalName="&amp;ASCCD40106B_12V__CMOS_10V__1"'),
            (r'Value="&amp;ASC40106B_10"', 'Value="&amp;ASCCD40106B_12V"'),
            (r'Value="&amp;ASCa%p_a  %t1I\?%t:d%t;1I %t1O\?%t:d%t;1O %m"', 'Value="&amp;ASCx%p %t1I %t1O %m"'),
            (r'Value="&amp;ASCx%p %t[12] %t[12] %tVDD %tVSS %m"', 'Value=""'),
        ],
        # Interruptores de transicion suave (vswitch) y la histeresis por realimentacion positiva desde
        # un nodo de estado interno (7, sin carga), como el Schmitt del chip: el control es
        # vc = Vin + 1,15 - 0,19167 V7, que cruza 5,85 V con Vin = 7,0 V (V7 = 12) o 4,7 V (V7 = 0).
        # Con interruptores de histeresis (SW) Multisim no halla el punto de operacion de un oscilador.
        "modelo": ".SUBCKT {nombre} 1 2\n"
                  "RIN 1 0 1G\n"
                  "CIN 1 0 5p\n"
                  "EC 3 0 POLY(2) (1,0) (7,0) 1.15 1 -0.191667\n"
                  "RB 3 4 1k\n"
                  "CB 4 0 30p\n"
                  "EN 6 0 4 0 -1\n"
                  "VDDI 5 0 DC 12\n"
                  "S1 5 7 6 0 SW40106U\n"
                  "S2 7 0 4 0 SW40106D\n"
                  "C7 7 0 50p\n"
                  "S3 5 2 6 0 SW40106U\n"
                  "S4 2 0 4 0 SW40106D\n"
                  "CO 2 0 100p\n"
                  ".MODEL SW40106U vswitch(Ron=250 Roff=1e6 Von=-5.75 Voff=-5.95)\n"
                  ".MODEL SW40106D vswitch(Ron=250 Roff=1e6 Von=5.95 Voff=5.75)\n"
                  ".ENDS",
    },
    # CD4070B (una de sus 4 compuertas XOR) a 12 V. En Multisim es un d_xor ideal. Modelo analogico:
    # cada entrada pasa por un comparador en VDD/2 = 6 V (estado logico 0/1 en los nodos 5 y 6), la XOR
    # es a + b - 2ab (POLY), un retardo de ~70 ns (tipico de la hoja de datos a 10 V: 65 ns) y la misma
    # etapa de salida que el CD40106 (0 / 12 V por ~250 ohm, flancos de ~50 ns).
    # Pines: 1A 1B (entradas) y 1Y (salida); VDD (pin 14) a 12 V y VSS (pin 7) a masa en el montaje.
    "CD4070": {
        "base": "4070",
        "renombrar": True,
        "descripcion": "XOR CD4070B a 12 V (1A 1B entradas, 1Y salida; modelo analogico de la hoja de datos)",
        "reemplazos": [
            (r'String="&amp;ASCa%p_a  \[%t1A\?%t:d%t;1A %t1B\?%t:d%t;1B\]&#10;\+          %t1Y\?%t:d%t;1Y  %m&#10;"',
             'String="&amp;ASCx%p %t1A %t1B %t1Y %m&#10;"'),
            (r'Value="&amp;ASCa%p_a  \[%t1A\?%t:d%t;1A %t1B\?%t:d%t;1B\]&#10;\+          %t1Y\?%t:d%t;1Y  %m"',
             'Value="&amp;ASCx%p %t1A %t1B %t1Y %m"'),
            (r'String="&amp;ASCx%p %t[12] %t[12] %tVDD %tVSS %m&#10;"', 'String=""'),
            (r'Value="&amp;ASCx%p %t[12] %t[12] %tVDD %tVSS %m"', 'Value=""'),
            (r'String="&amp;ASC\.MODEL 4030B_10__CMOS_10V__1 d_xor [^"]*"',
             'String="{modelo:CD4070B_12V__CMOS_10V__1}"'),
            (r'Value="&amp;ASC\.MODEL 4030B_10 d_xor [^"]*"', 'Value="{modelo:CD4070B_12V}"'),
            (r'LocalName="&amp;ASC4030B_10__CMOS_10V__1"', 'LocalName="&amp;ASCCD4070B_12V__CMOS_10V__1"'),
            (r'Value="&amp;ASC4030B_10"', 'Value="&amp;ASCCD4070B_12V"'),
        ],
        "modelo": ".SUBCKT {nombre} 1 2 3\n"
                  "RA 1 0 1G\n"
                  "CA 1 0 5p\n"
                  "RB 2 0 1G\n"
                  "CB 2 0 5p\n"
                  "VL 4 0 DC 1\n"
                  "S1 4 5 1 0 SWXH\n"
                  "S2 5 0 0 1 SWXL\n"
                  "C5 5 0 20p\n"
                  "S3 4 6 2 0 SWXH\n"
                  "S4 6 0 0 2 SWXL\n"
                  "C6 6 0 20p\n"
                  "EX 7 0 POLY(2) (5,0) (6,0) 0 1 1 0 -2 0\n"
                  "RD 7 8 1k\n"
                  "CD 8 0 40p\n"
                  "VDDI 9 0 DC 12\n"
                  "S5 9 3 8 0 SWOH\n"
                  "S6 3 0 0 8 SWOL\n"
                  "CO 3 0 100p\n"
                  "DAV 1 9 DP4070\n"
                  "DAM 0 1 DP4070\n"
                  "DBV 2 9 DP4070\n"
                  "DBM 0 2 DP4070\n"
                  ".MODEL DP4070 D (IS=1e-14 RS=50)\n"
                  ".MODEL SWXH vswitch(Ron=1k Roff=1e6 Von=6.1 Voff=5.9)\n"
                  ".MODEL SWXL vswitch(Ron=1k Roff=1e6 Von=-5.9 Voff=-6.1)\n"
                  ".MODEL SWOH vswitch(Ron=250 Roff=1e6 Von=0.6 Voff=0.4)\n"
                  ".MODEL SWOL vswitch(Ron=250 Roff=1e6 Von=-0.4 Voff=-0.6)\n"
                  ".ENDS",
    },
    # CD4069UB (una de sus 6 compuertas, sin buffer) a 12 V. En Multisim es un d_inverter ideal; un
    # oscilador Pierce (cristal o LC) necesita el inversor en su zona lineal. Modelo: el par CMOS de la
    # compuerta (NMOS y PMOS nivel 1, VT = 1,5 V, KP = 0,63 mA/V2: 2,6 mA con VO = 0,5 V a 10 V, como
    # la hoja de datos de TI; LAMBDA = 0,018: ganancia ~25 polarizado en VDD/2, tipico de un UB) con
    # 5 pF de entrada, 1 pF entre entrada y salida, 5 pF de salida y los diodos de proteccion de la
    # entrada a VDD y a masa (recortan la entrada a -0,6...12,6 V).
    "CD4069UB": {
        "base": "4069",
        "renombrar": True,
        "descripcion": "inversor CD4069UB (sin buffer) a 12 V: par CMOS nivel 1 (I1 entrada, O1 salida)",
        "reemplazos": [
            (r'String="&amp;ASCa%p_a  %tI1\?%t:d%t;I1 %tO1\?%t:d%t;O1 %m&#10;"', 'String="&amp;ASCx%p %tI1 %tO1 %m&#10;"'),
            (r'Value="&amp;ASCa%p_a  %tI1\?%t:d%t;I1 %tO1\?%t:d%t;O1 %m"', 'Value="&amp;ASCx%p %tI1 %tO1 %m"'),
            (r'String="&amp;ASCx%p %t[12] %t[12] %tVDD %tVSS %m&#10;"', 'String=""'),
            (r'Value="&amp;ASCx%p %t[12] %t[12] %tVDD %tVSS %m"', 'Value=""'),
            (r'String="&amp;ASC\.MODEL 4009B_10__CMOS_10V__1 d_inverter [^"]*"',
             'String="{modelo:CD4069UB_12V__CMOS_10V__1}"'),
            (r'Value="&amp;ASC\.MODEL 4009B_10 d_inverter [^"]*"', 'Value="{modelo:CD4069UB_12V}"'),
            (r'LocalName="&amp;ASC4009B_10__CMOS_10V__1"', 'LocalName="&amp;ASCCD4069UB_12V__CMOS_10V__1"'),
            (r'Value="&amp;ASC4009B_10"', 'Value="&amp;ASCCD4069UB_12V"'),
        ],
        "modelo": ".SUBCKT {nombre} 1 2\n"
                  "VDDI 3 0 DC 12\n"
                  "MP 2 1 3 3 PM4069 W=10u L=10u\n"
                  "MN 2 1 0 0 NM4069 W=10u L=10u\n"
                  "CG 1 0 5p\n"
                  "CM 1 2 1p\n"
                  "CO 2 0 5p\n"
                  "DPV 1 3 DP4069\n"
                  "DPM 0 1 DP4069\n"
                  ".MODEL DP4069 D (IS=1e-14 RS=50)\n"
                  ".MODEL NM4069 NMOS (LEVEL=1 VTO=1.5 KP=0.63m LAMBDA=0.018)\n"
                  ".MODEL PM4069 PMOS (LEVEL=1 VTO=-1.5 KP=0.63m LAMBDA=0.018)\n"
                  ".ENDS",
    },
    # Par inversor del CD4007UB (pares 1 y 2 cableados como inversor: drenadores unidos, fuente P a VDD y
    # fuente N a VSS). Es la misma compuerta sin buffer que la del CD4069UB (mismo proceso y misma hoja de
    # datos): par CMOS nivel 1 con los diodos de proteccion de la entrada.
    "CD4007INV": {
        "base": "4069",
        "renombrar": True,
        "descripcion": "par del CD4007UB cableado como inversor a 12 V: par CMOS nivel 1 (I1 entrada, O1 salida)",
        "reemplazos": [
            (r'String="&amp;ASCa%p_a  %tI1\?%t:d%t;I1 %tO1\?%t:d%t;O1 %m&#10;"', 'String="&amp;ASCx%p %tI1 %tO1 %m&#10;"'),
            (r'Value="&amp;ASCa%p_a  %tI1\?%t:d%t;I1 %tO1\?%t:d%t;O1 %m"', 'Value="&amp;ASCx%p %tI1 %tO1 %m"'),
            (r'String="&amp;ASCx%p %t[12] %t[12] %tVDD %tVSS %m&#10;"', 'String=""'),
            (r'Value="&amp;ASCx%p %t[12] %t[12] %tVDD %tVSS %m"', 'Value=""'),
            (r'String="&amp;ASC\.MODEL 4009B_10__CMOS_10V__1 d_inverter [^"]*"',
             'String="{modelo:CD4007INV_12V__CMOS_10V__1}"'),
            (r'Value="&amp;ASC\.MODEL 4009B_10 d_inverter [^"]*"', 'Value="{modelo:CD4007INV_12V}"'),
            (r'LocalName="&amp;ASC4009B_10__CMOS_10V__1"', 'LocalName="&amp;ASCCD4007INV_12V__CMOS_10V__1"'),
            (r'Value="&amp;ASC4009B_10"', 'Value="&amp;ASCCD4007INV_12V"'),
        ],
        "modelo": ".SUBCKT {nombre} 1 2\n"
                  "VDDI 3 0 DC 12\n"
                  "MP 2 1 3 3 PM4007 W=10u L=10u\n"
                  "MN 2 1 0 0 NM4007 W=10u L=10u\n"
                  "CG 1 0 5p\n"
                  "CM 1 2 1p\n"
                  "CO 2 0 5p\n"
                  "DPV 1 3 DP4007\n"
                  "DPM 0 1 DP4007\n"
                  ".MODEL DP4007 D (IS=1e-14 RS=50)\n"
                  ".MODEL NM4007 NMOS (LEVEL=1 VTO=1.5 KP=0.63m LAMBDA=0.018)\n"
                  ".MODEL PM4007 PMOS (LEVEL=1 VTO=-1.5 KP=0.63m LAMBDA=0.018)\n"
                  ".ENDS",
    },
    # PMOS del CD4007UB con su sustrato (pin SUB = VDD, pin 14, en el chip): Q3 P (compuerta pin 10, fuente
    # pin 11, drenador pin 12) se usa con la fuente libre. Nivel 1 como el NMOS: VT = -1,5 V, BETA = 0,63 mA/V2
    # (con el W/Leff de la plantilla, 75u/4,8u: KP = 40,3 uA/V2), LAMBDA 0,018 y efecto de cuerpo
    # GAMMA = 0,5 V^0,5 (la fuente por debajo de VDD sube |VT|, como en el chip).
    "CD4007P": {
        "base": "mosp_4t",
        "renombrar": False,
        "descripcion": "PMOS del CD4007UB con sustrato (Q3: G pin 10, S pin 11, D pin 12, SUB = VDD pin 14)",
        "reemplazos": [
            (r"Level=1 VTO=-1 KP=1\.01563e-005 GAMMA=0\.65 PHI=0\.65 LAMBDA=0\.03",
             "Level=1 VTO=-1.5 KP=4.03e-005 GAMMA=0.5 PHI=0.65 LAMBDA=0.018"),
        ],
        "modelo": "",
    },
    # CD4066B (4 llaves analogicas). En Multisim son interruptores XSPICE (aswitch) que el motor propio no
    # entiende: aqui son vswitch con el control respecto de VSS (cierra con IN > 7 V, abre con IN < 5 V,
    # a 12 V), resistencia cerrada de 150 ohm (hoja de datos: 125 ohm tipico a 10 V, mas con la senal a
    # media tension) y 1 Gohm abierta. Pines como el chip: D1 S1 IN1 ... VDD VSS.
    "CD4066": {
        "base": "4066",
        "renombrar": True,
        "descripcion": "4 llaves analogicas CD4066B a 12 V (Dn Sn INn, VDD VSS; modelo de la hoja de datos)",
        "reemplazos": [
            (r'String="&amp;ASC\.SUBCKT 4066B_10__CMOS_10V__1 [^"]*"', 'String="{modelo:CD4066B_12V__CMOS_10V__1}"'),
            (r'Value="&amp;ASC\.SUBCKT 4066B_10 [^"]*"', 'Value="{modelo:CD4066B_12V}"'),
            (r'LocalName="&amp;ASC4066B_10__CMOS_10V__1"', 'LocalName="&amp;ASCCD4066B_12V__CMOS_10V__1"'),
            (r'Value="&amp;ASC4066B_10"', 'Value="&amp;ASCCD4066B_12V"'),
        ],
        "modelo": ".SUBCKT {nombre} S1 D1 IN1 S2 D2 IN2 S3 D3 IN3 S4 D4 IN4 VDD VSS\n"
                  "SW1 D1 S1 IN1 VSS SW4066\n"
                  "SW2 D2 S2 IN2 VSS SW4066\n"
                  "SW3 D3 S3 IN3 VSS SW4066\n"
                  "SW4 D4 S4 IN4 VSS SW4066\n"
                  "RDD VDD VSS 100k\n"
                  ".MODEL SW4066 vswitch(Ron=150 Roff=1e9 Von=7 Voff=5)\n"
                  ".ENDS",
    },
}


def _xml(t):
    return (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
            .replace("\n", "&#10;"))


def derivar(hechas):
    """Plantillas de DERIVADOS a partir de su pieza base (ya construida)."""
    import copy
    import re
    out = {}
    for k, d in DERIVADOS.items():
        base = hechas.get(d["base"])
        if base is None:
            continue
        p = copy.deepcopy(base)
        viejo = base["nombre"]
        sub = d.get("sub_viejo", viejo)                 # nombre del .SUBCKT (puede no ser el de la pieza)
        renombrar = d.get("renombrar", True)            # False: misma pieza, solo cambia el modelo
        nuevo_sub = "%s__%s__1" % (k if renombrar else sub, base["familia"])
        cuerpo = "&amp;ASC" + _xml(d["modelo"])

        def cambiar(x):
            if "reemplazos" in d:
                # cambios directos sobre el XML (plantilla SPICE, modelo); None = el modelo nuevo
                for viejo_re, nuevo in d["reemplazos"]:
                    nuevo = re.sub(r"\{modelo:([^}]+)\}",
                                   lambda m: "&amp;ASC" + _xml(d["modelo"].replace("{nombre}", m.group(1))), nuevo)
                    x = re.sub(viejo_re, lambda m, nuevo=nuevo: nuevo, x)
                if renombrar:
                    x = x.replace('&amp;ASC%s"' % viejo, '&amp;ASC%s"' % k)
                return x
            # el .SUBCKT completo (en el CiModel y en la copia de la base de datos)
            # (los comentarios que el fabricante pone antes del .SUBCKT van dentro del mismo valor)
            # cada copia conserva su nombre: la de la base de datos se llama como el modelo (p. ej.
            # "AD633") y la del circuito "<modelo>__<familia>__1"
            def reemplazo(m):
                if ".SUBCKT %s__" % sub in m.group(0) or renombrar:
                    return cuerpo
                return cuerpo.replace(nuevo_sub, sub)
            x = re.sub(r"&amp;ASC(?:(?!&amp;ASC|\").)*?\.SUBCKT %s(?:__\w+)? .*?\.ENDS(?: %s\w*)?"
                       % (re.escape(sub), re.escape(sub)), reemplazo, x, flags=re.S)
            x = x.replace("%s__%s__1" % (sub, base["familia"]), nuevo_sub)
            if renombrar:
                x = x.replace('&amp;ASC%s"' % viejo, '&amp;ASC%s"' % k)
            return x.replace('Value="&amp;ASCPhilips"', 'Value=""')     # el fabricante del J310 no aplica
        p["logico"] = [cambiar(x) for x in p["logico"]] if isinstance(p["logico"], list) else cambiar(p["logico"])
        if renombrar:
            p["simbolo"] = p["simbolo"].replace('&amp;ASC%s"' % viejo, '&amp;ASC%s"' % k)
            p.update({"nombre": k, "valor": k})
        p.update({"clave": k, "descripcion": d["descripcion"], "origen": "derivado de %s" % d["base"]})
        out[k] = p
    return out


def archivos():
    vistos = set()
    for c in CARPETAS:
        for r in sorted(glob.glob(os.path.join(c, "**", "*.ms14"), recursive=True)):
            if "generados" in r.lower() or r in vistos:
                continue
            vistos.add(r)
            yield r


def construir(claves=None, verbose=True):
    pendientes = {k: v for k, v in CATALOGO.items() if claves is None or k in claves}
    hechas = {}
    if os.path.exists(SALIDA) and claves is not None:
        with open(SALIDA, encoding="utf-8") as fh:
            hechas = json.load(fh)
    candidatos = {}
    for ruta in archivos():
        if not pendientes:
            break
        try:
            d = msdiseno.Diseno(ruta)
            comps = d.componentes()
        except Exception as e:  # archivos de otras versiones o subcircuitos raros
            if verbose:
                print("  (no se pudo leer %s: %s)" % (os.path.basename(ruta), e))
            continue
        for k, (grupo, familia, nombre, params, rotulo, desc) in list(pendientes.items()):
            elegidos = [c for c in comps if (c.familia, c.nombre) == (familia, nombre) and c.refdes]
            if not elegidos:
                continue
            # preferir una instancia limpia: sin condicion inicial y sin giro
            elegidos.sort(key=lambda c: ("IC=" in c.valor, c.orientacion != 0, c.refdes))
            if "IC=" in elegidos[0].valor:
                continue
            c = elegidos[0]
            try:
                p = msdiseno.extraer_plantilla_comp(d, c)
            except Exception as e:
                if verbose:
                    print("  %s: no se pudo extraer de %s (%s)" % (k, os.path.basename(ruta), e))
                continue
            p.update({"clave": k, "parametros": params, "rotulo": rotulo, "descripcion": desc,
                      "origen": os.path.basename(ruta)})
            if "ic" in params:
                p["banderas"] = {"ic": params["ic"] - 1}   # el indice anterior activa la condicion
            if k in MODELOS:
                p["modelo"] = MODELOS[k]
            hechas[k] = p
            del pendientes[k]
            if verbose:
                print("  %-9s <- %-40s %s  pines %s" % (k, os.path.basename(ruta), c.refdes,
                                                     " ".join("%s(%d,%d)" % (q["nombre"], q["x"], q["y"]) for q in p["pines"])))
    hechas.update(derivar(hechas))
    hechas.update(plantillas_nodo())
    with open(SALIDA, "w", encoding="utf-8") as fh:
        json.dump(hechas, fh, ensure_ascii=False, indent=0)
    if pendientes and verbose:
        print("sin fuente:", ", ".join(sorted(pendientes)))
    return hechas


def plantillas_nodo():
    """Atributos de CiNode (red comun y masa) tomados de un diseno guardado por Multisim."""
    import xml.etree.ElementTree as ET
    out = {}
    for ruta in archivos():
        try:
            d = msdiseno.Diseno(ruta)
        except Exception:
            continue
        for it in d.elementos:
            if it.attrib.get("Class") != "CiNode":
                continue
            n = it[0]
            clave = "__nodo0__" if msdiseno.texto(n.attrib.get("LocalName")) == "0" else "__nodo__"
            if clave not in out:
                out[clave] = {"atributos": ET.tostring(n.find("Attributes"), encoding="unicode"),
                              "origen": os.path.basename(ruta), "pines": []}
        if len(out) == 2:
            break
    return out


def cargar():
    with open(SALIDA, encoding="utf-8") as fh:
        return json.load(fh)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if "--lista" in sys.argv:
        for k, p in sorted(cargar().items()):
            if k.startswith("__"):
                continue
            print("%-9s %-50s %s" % (k, p["descripcion"], " ".join(q["nombre"] for q in p["pines"])))
    else:
        construir()
