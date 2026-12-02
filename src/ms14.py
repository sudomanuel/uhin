# -*- coding: utf-8 -*-
"""
ms14.py - Lectura y escritura del formato de diseno de NI Multisim 14 (.ms14).

Contenedor (ingenieria inversa, verificada con disenos reales):

    b"MSMCompressedElectronicsWorkbenchXML"    firma de 36 bytes
    u64  tamano total del XML sin comprimir
    repetir hasta completar:
        u32  tamano de este bloque sin comprimir (<= 900000)
        u32  tamano comprimido
        ...  bloque comprimido con PKWARE DCL "implode"

PKWARE DCL implode (el compresor de library.dll de Multisim): cabecera de dos
bytes (tipo de literales 0 = binario / 1 = ASCII, tamano de diccionario 4, 5 o
6 -> 1024, 2048 o 4096 bytes) y luego un flujo de bits LSB primero con
literales y pares longitud/distancia en codigos de Huffman fijos e invertidos.
El descompresor sigue blast.c (Mark Adler, zlib/contrib/blast); el compresor
es propio y escribe literales binarios con coincidencias LZ77, que el
descompresor de Multisim acepta igual que los ASCII.

    xml = leer("diseno.ms14")              # str con el XML del diseno
    escribir("nuevo.ms14", xml)            # comprime y guarda

(c) 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.
"""

import struct
import sys

FIRMA = b"MSMCompressedElectronicsWorkbenchXML"
BLOQUE = 900000
MAXBITS = 13

# tablas compactas de blast.c: cada byte = (longitud & 15) + ((repeticiones - 1) << 4)
_LITLEN = [11, 124, 8, 7, 28, 7, 188, 13, 76, 4, 10, 8, 12, 10, 12, 10, 8, 23, 8,
           9, 7, 6, 7, 8, 7, 6, 55, 8, 23, 24, 12, 11, 7, 9, 11, 12, 6, 7, 22, 5,
           7, 24, 6, 11, 9, 6, 7, 22, 7, 11, 38, 7, 9, 8, 25, 11, 8, 11, 9, 12,
           8, 12, 5, 38, 5, 38, 5, 11, 7, 5, 6, 21, 6, 10, 53, 8, 7, 24, 10, 27,
           44, 253, 253, 253, 252, 252, 252, 13, 12, 45, 12, 45, 12, 61, 12, 45,
           44, 173]
_LENLEN = [2, 35, 36, 53, 38, 23]
_DISTLEN = [2, 20, 53, 230, 247, 151, 248]
_BASE = [3, 2, 4, 5, 6, 7, 8, 9, 10, 12, 16, 24, 40, 72, 136, 264]
_EXTRA = [0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8]


def _longitudes(rep):
    out = []
    for b in rep:
        out.extend([b & 15] * ((b >> 4) + 1))
    return out


def _canonico(longs):
    """{(longitud, codigo): simbolo} y [simbolo] -> (codigo, longitud), como construct() de blast."""
    cuenta = [0] * (MAXBITS + 1)
    for l in longs:
        cuenta[l] += 1
    cuenta[0] = 0
    codigo, primero = 0, [0] * (MAXBITS + 2)
    for l in range(1, MAXBITS + 1):
        codigo = (codigo + cuenta[l - 1]) << 1
        primero[l] = codigo
    dec, enc = {}, [None] * len(longs)
    sig = list(primero)
    for s, l in enumerate(longs):
        if l:
            enc[s] = (sig[l], l)
            dec[(l, sig[l])] = s
            sig[l] += 1
    return dec, enc


_LIT_DEC, _LIT_ENC = _canonico(_longitudes(_LITLEN))
_LEN_DEC, _LEN_ENC = _canonico(_longitudes(_LENLEN))
_DIST_DEC, _DIST_ENC = _canonico(_longitudes(_DISTLEN))


class _Bits(object):
    def __init__(self, datos):
        self.d, self.p, self.buf, self.n = datos, 0, 0, 0

    def bits(self, k):
        while self.n < k:
            if self.p >= len(self.d):
                raise ValueError("flujo implode truncado")
            self.buf |= self.d[self.p] << self.n
            self.p += 1
            self.n += 8
        v = self.buf & ((1 << k) - 1)
        self.buf >>= k
        self.n -= k
        return v

    def huff(self, tabla):
        codigo = 0
        for l in range(1, MAXBITS + 1):
            codigo = (codigo << 1) | (self.bits(1) ^ 1)
            s = tabla.get((l, codigo))
            if s is not None:
                return s
        raise ValueError("codigo de Huffman invalido")


def explode(datos):
    """Descomprime un bloque PKWARE DCL implode."""
    b = _Bits(datos)
    lit = b.bits(8)
    dic = b.bits(8)
    if lit > 1 or not 4 <= dic <= 6:
        raise ValueError("cabecera implode invalida: %d %d" % (lit, dic))
    out = bytearray()
    while True:
        if b.bits(1):
            s = b.huff(_LEN_DEC)
            largo = _BASE[s] + b.bits(_EXTRA[s])
            if largo == 519:
                break
            corr = 2 if largo == 2 else dic
            dist = (b.huff(_DIST_DEC) << corr) + b.bits(corr) + 1
            if dist > len(out):
                raise ValueError("distancia fuera del diccionario")
            ini = len(out) - dist
            for k in range(largo):
                out.append(out[ini + k])
        else:
            out.append(b.huff(_LIT_DEC) if lit else b.bits(8))
    return bytes(out)


class _Escritor(object):
    def __init__(self):
        self.out, self.buf, self.n = bytearray(), 0, 0

    def bits(self, v, k):
        self.buf |= v << self.n
        self.n += k
        while self.n >= 8:
            self.out.append(self.buf & 0xFF)
            self.buf >>= 8
            self.n -= 8

    def huff(self, cod_long):
        codigo, l = cod_long
        for i in range(l - 1, -1, -1):
            self.bits(((codigo >> i) & 1) ^ 1, 1)

    def cerrar(self):
        if self.n:
            self.out.append(self.buf & 0xFF)
        return bytes(self.out)


def _simbolo_largo(largo):
    for s in range(16):
        if _BASE[s] <= largo < _BASE[s] + (1 << _EXTRA[s]):
            return s
    raise ValueError(largo)


def implode(datos, dic=6):
    """Comprime con literales binarios y coincidencias LZ77 (ventana 1 << (6 + dic))."""
    ventana = 1 << (6 + dic)
    w = _Escritor()
    w.bits(0, 8)          # literales binarios
    w.bits(dic, 8)
    n, i = len(datos), 0
    cadenas = {}
    while i < n:
        mejor_l, mejor_d = 0, 0
        if i + 3 <= n:
            clave = datos[i:i + 3]
            cand = cadenas.get(clave, ())
            tope = min(518, n - i)
            for j in reversed(cand[-64:]):
                d = i - j
                if d > ventana:
                    break
                l = 3
                while l < tope and datos[j + l] == datos[i + l]:
                    l += 1
                if l > mejor_l:
                    mejor_l, mejor_d = l, d
                    if l == tope:
                        break
        if mejor_l >= 3:
            s = _simbolo_largo(mejor_l)
            w.bits(1, 1)
            w.huff(_LEN_ENC[s])
            if _EXTRA[s]:
                w.bits(mejor_l - _BASE[s], _EXTRA[s])
            d = mejor_d - 1
            w.huff(_DIST_ENC[d >> dic])
            w.bits(d & ((1 << dic) - 1), dic)
            paso = mejor_l
        else:
            w.bits(0, 1)
            w.bits(datos[i], 8)
            paso = 1
        for k in range(i, min(i + paso, n - 2)):
            cadenas.setdefault(datos[k:k + 3], []).append(k)
        i += paso
    w.bits(1, 1)          # fin: longitud 519
    w.huff(_LEN_ENC[15])
    w.bits(255, 8)
    return w.cerrar()


def leer_bytes(ruta):
    with open(ruta, "rb") as fh:
        d = fh.read()
    if not d.startswith(FIRMA):
        raise ValueError("%s no es un .ms14 comprimido de Multisim" % ruta)
    p = len(FIRMA)
    total = struct.unpack_from("<Q", d, p)[0]
    p += 8
    out = bytearray()
    while len(out) < total:
        crudo, comp = struct.unpack_from("<II", d, p)
        p += 8
        bloque = explode(d[p:p + comp])
        if len(bloque) != crudo:
            raise ValueError("bloque de %d bytes, se esperaban %d" % (len(bloque), crudo))
        out += bloque
        p += comp
    return bytes(out)


def leer(ruta):
    return leer_bytes(ruta).decode("utf-8", errors="replace")


def escribir_bytes(ruta, xml):
    partes = [FIRMA, struct.pack("<Q", len(xml))]
    for i in range(0, len(xml), BLOQUE):
        crudo = xml[i:i + BLOQUE]
        comp = implode(crudo)
        partes.append(struct.pack("<II", len(crudo), len(comp)))
        partes.append(comp)
    with open(ruta, "wb") as fh:
        fh.write(b"".join(partes))


def escribir(ruta, xml):
    escribir_bytes(ruta, xml.encode("utf-8") if isinstance(xml, str) else xml)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "xml":
        sys.stdout.reconfigure(encoding="utf-8")
        print(leer(sys.argv[2]))
    else:
        print("uso: python ms14.py xml diseno.ms14 > diseno.xml")
