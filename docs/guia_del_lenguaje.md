# UHIN: circuitos de Multisim escritos en texto

UHIN · © 2026 Manuel Inocencio Pusma Jurado. Todos los derechos reservados.

*Uhin* es "onda" en euskera. Es el lenguaje hermano de PITXIN (circuitos de FluidSIM). Archivos `.uhin`.

## 1. Qué es

UHIN es un lenguaje de pocas líneas para describir circuitos de NI Multisim 14. El
compilador (`uhin.py`) lo convierte en un `.ms14` listo para abrir, con:

- los componentes de la biblioteca de Multisim (plantillas sacadas de diseños reales),
  con su valor, posición en la grilla y orientación;
- **todos los cables trazados por código** con una regla fija: en cada red el cable
  principal va del **primer al último elemento de la serie** y cada elemento intermedio
  **se une a ese cable** (o a una rama ya unida a él) con una unión;
- ningún cable pasa sobre un cuerpo, toca un pin o la patita de otro componente, dobla
  sobre otro cable ni se superpone con otro; los cruces se evitan (cuestan como 150 pasos
  de cable) y se reportan;
- la hoja de tamaño justo (A4, A3...) con el dibujo centrado.

Además, el `.ms14` se **verifica en Multisim sin pantalla** (netlist idéntico al pedido y
valores correctos), se **simula por código** con el motor de Multisim y cada línea `test`
del programa comprueba un resultado (tensión DC, frecuencia de oscilación, Vpp, ganancia
AC, fase, THD) contra lo que dice la teoría. El decompilador (`decompilar_ms.py`) hace el
camino inverso con cualquier `.ms14`, `dibujar.py` dibuja la hoja completa sin abrir
Multisim y **UHIN Studio** (`uhin_studio.py`) junta todo en un editor.

Desde el 2026-10-05 UHIN tiene **motor de simulación propio** (`netlista.py` + `motor.py`):
resuelve el circuito sin abrir Multisim (punto de operación, transitorio y AC) y da las
gráficas de tensión, corriente, potencia y energía de cada pieza (`analisis.py`); con el
mismo circuito linealizado saca su **ecuación** (`ecuacion.py`: H(s), polos, Q, ecuación
diferencial) y propone una **versión más simple** que hace lo mismo (`simplificar.py`).

## 2. Flujo

```bash
python uhin.py circuito.uhin --verificar      # .ms14 + captura .png + netlist comparado
python simular.py circuito.ms14 op              # punto de operación
python simular.py circuito.ms14 tran 100u --paso 2n --nodos 3,5 --empujon C1 --csv ondas.csv
python simular.py circuito.ms14 ac 1k 100M --nodos 5
python decompilar_ms.py existente.ms14 -o existente.uhin   # de un diseño hecho a mano
python dibujar.py circuito.ms14 --recortar --escala 2       # PNG del circuito, sin Multisim
python uhin.py circuito.uhin --normalizar      # Multisim lo vuelve a guardar (ver sección 9)
python uhin_studio.py [circuito.uhin]           # el IDE (sección 8c)
python uhin.py circuito.uhin --simular          # los test con el motor propio (segundos)
python analisis.py circuito.uhin tran 100u 2n --empujon C1 --ver C,"I(Q1.C)" --png ondas.png
python ecuacion.py circuito.uhin SAL ENT        # H(s), polos, Q, ecuacion diferencial
python simplificar.py circuito.uhin             # version mas simple, verificada
```

Salida esperada del compilador:

```
OK circuito.ms14  (hoja A4; 16 componentes, 10 redes, 26 cables, 8 uniones)
avisos 0, solapes 0, cruces 0, sobre cuerpos 0, toques 0, uniones malas 0, sobre rotulos 0
Multisim: netlist identico al pedido, valores correctos (3.5 s)
test linea 28: f0 C = 2.905MHz ±2% tran 100u paso 2n empujon C1  ->  2.894 MHz  OK
```

Si algo no da 0, mueve el componente que estorba (un paso de grilla suele bastar) o fija
la serie con `orden` o el tronco con `por`. **Mira siempre el dibujo** (`dibujar.py`, o la
pestaña Circuito del Studio): es lo que se verá al abrir el archivo. La captura de
Multisim (`--verificar`) es una ventana fija de 1200×900 px desde la esquina de la hoja y en
A3 sale recortada; `dibujar.py` lee el XML y dibuja la hoja entera a cualquier escala.

## 3. Un programa

```
# Oscilador Colpitts con 2N2222A
titulo Colpitts 2N2222A

V1  vdc 12      en 15,40  v
R1  res 91k     en 36,19  v
R3  res 15k     en 36,63  v
R2  res 5.6k    en 68,19  v
Q1  2N2222A     en 65,44
R4  res 1k      en 68,61  v
C3  cape 10u    en 84,68  v
C1  cap 10n     en 93,56  v
L1  ind 600n    en 106,39 h
C2  cap 10n     en 119,56 v
C4  cape 10u    en 97,82  h-

red VCC: V1.1 R1.1 R2.1
red B:   R1.2 R3.1 Q1.B C4.2
red C:   R2.2 Q1.C C1.1 L1.1
red E:   Q1.E R4.1 C3.1
red F:   L1.2 C2.1 C4.1
red 0:   C1.2 C2.2
masa V1.2 R3.2 R4.2 C3.2
```

`#` comenta hasta el fin de línea. Una instrucción por línea; el orden no importa salvo
que cada componente debe estar declarado (en cualquier línea) antes de compilar.

## 4. Componentes

```
REF TIPO [valores] en X,Y [h | v | h- | v- | giro N] [espejo] [ancla PIN] [param=valor ...]
```

- **REF**: nombre que tendrá en Multisim (`R1`, `Q1`, `C4`...). Las masas se llaman `0`
  en Multisim aunque en UHIN tengan otro nombre (`GND1`).
- **TIPO**: una clave de la tabla de la sección 8.
- **valores**: en orden, según el tipo: `res/cap/ind/vdc 10k`, `vac 1 1k` (amplitud pico y
  frecuencia), `reloj 1k 5`, `vpulso 0 5 1u 2u`. Prefijos SPICE: `p n u m k M` (`MEG`
  también); la unidad es opcional (`10u`, `10uF`).
- **en X,Y**: posición del **pin ancla** en pasos de grilla (1 paso = 9 unidades de
  Multisim; X crece a la derecha, Y hacia abajo). El ancla por defecto es el pin `1`, o `B`
  en transistores bipolares, `G` en FET, `IN+` en operacionales. `ancla PIN` la cambia.
- **Orientación** de piezas de dos pines: `v` = pin 1 arriba y pin 2 abajo; `h` = pin 1 a
  la izquierda; `v-` y `h-` al revés. Para las demás: `giro 90|180|270` (horario) y
  `espejo` (horizontal). Sin nada, la orientación natural del símbolo (transistor con
  colector arriba, base a la izquierda y emisor abajo).
- **Parámetros con nombre**: `ic=6.5` (condición inicial de capacitores e inductores; activa
  la casilla de Multisim), `fase=90` (fuentes), `paso=5` (incremento de potenciómetros)... la
  tabla de la sección 8 dice cuáles tiene cada tipo.
- **`pos=N`** (solo `pot` y `capv`): posición inicial del cursor en %, la que Multisim muestra
  al abrir y la que usan los `test` (pot: R(1-2) = N % de R; capv: C = N % de C).
- **`global=NOMBRE`** (solo `vcc`, `vdd`, `vee`): nombre de la red global si no es el
  del símbolo.

Para que el dibujo sea simétrico, pon en la misma X los elementos de una rama vertical y en
la misma Y los de una fila; deja al menos 3 a 4 pasos entre componentes vecinos para que
pasen los cables.

## 5. Redes y cables

```
red NOMBRE: A.pin B.pin C.pin ...  [orden] [por x=N | por y=N] [color=azul]
masa A.pin B.pin ...
cable A.pin B.pin [por X,Y X,Y ...]
```

- **red**: los pines que van unidos. El compilador traza el **cable principal entre los
  extremos de la serie** (prueba los pares de pines más separados y se queda con el que,
  sumadas las tomas, cuesta menos) y **une cada elemento intermedio a ese cable**, o a una
  rama ya unida, con una unión. Un pin recibe un solo cable.
- **orden**: la serie es la escrita: el primer y el último pin son los extremos del cable
  principal y los demás se unen en ese orden. Úsalo cuando quieras decidir tú qué elemento
  "recibe el cable".
- **color=NOMBRE**: color de los cables de la red en Multisim (rojo, azul, verde, naranja, morado, magenta,
  cian, negro, marron). El osciloscopio de Multisim dibuja cada canal del color del cable que le llega:
  `osciloscopio.py` pinta azul el canal A (1), verde el B (2), naranja el 3 y morado el 4.
- **por y=N** / **por x=N**: tronco recto horizontal en la fila N o vertical en la columna N,
  del primer al último brazo (útil para rieles de alimentación).
- **Red `0` o `GND`**: masa. Si la red no tiene un símbolo de masa, el compilador lo cuelga
  del tramo horizontal más bajo.
- **masa A.pin ...**: un símbolo de masa propio bajo cada pin (masa local, como se dibuja a
  mano). Es lo más limpio para los pines que van a tierra: evita rieles largos y cruces.
  En un chip con los pines a masa intercalados entre pines con señal (el AD633: X1 X2 Y1 Y2 en
  el mismo lado), el símbolo bajo un pin choca con el cable del siguiente y la masa puede quedar
  **sin cable** (aviso "la red 0 no tiene camino libre": esos pines quedan sueltos y el circuito
  no hace nada). Ahí va mejor una red trazada, `red GND: U1.X2 U1.Y2 V1.2 ...`, y `masa` solo
  para los pines libres.
- **cable**: un cable con recorrido fijo (puntos en pasos de grilla, tramos horizontales o
  verticales) entre dos pines que no están en otra red.
- El nombre de la red es para ti; Multisim numera los nodos 1, 2, 3... en el orden en que
  se declaran las redes (las masas son `0`). `simular.nodos_de_uhin()` da la traducción.
- **Pines en el mismo punto** (una pieza apoyada sobre otra, frecuente en diseños hechos a
  mano): se unen con un cable de largo cero, como lo guarda Multisim, y el resto de la red se
  traza como si fueran un solo pin.

## 5b. Pruebas de comportamiento: `test`

Como en PITXIN, el programa dice qué debe hacer el circuito y el compilador lo comprueba
(con `--verificar`, simulando en Multisim). Los valores esperados salen de la **teoría**,
nunca de la propia simulación: si no coinciden, el test cumplió su función (en el ejemplo
03 reveló que el modelo del 2N2222A tiene VAF = 10 V y su ro no es despreciable).

```
test op RED = VALOR [±TOL]                     # tension DC de la red (o de un pin REF.PIN)
test f0 RED = VALOR [±TOL] tran T [paso P] [empujon REF] [desde T0]   # frecuencia
test vpp RED = VALOR [±TOL] tran T ...         # pico a pico (tambien vmax, vmin, media)
test ganancia SAL/ENT = VALOR dB [±TOL] @ F    # 20 log |V(SAL)/V(ENT)| a la frecuencia F
test fase SAL/ENT = GRADOS [±TOL] @ F          # fase de V(SAL)/V(ENT) (ejemplos 04 y 05)
test thd RED = VALOR% [±TOL] tran T ...        # distorsion armonica (armonicos 2 a 5)
```

- `±5%` es relativa; `±0.3` es absoluta (en V, Hz, dB, grados o puntos de THD). Por
  defecto ±5 % (±1 dB en ganancias, ±2° en fases, ±1 punto en THD). La fase se compara
  dando la vuelta (180° y −180° son lo mismo).
- `con S1` al final de un test lo corre con ese interruptor en su otra posición (en los dos
  motores): así un mismo archivo prueba los dos modos de un circuito con conmutador
  (ejemplo 12: `test polo D = 4.9361MHz ±0.01% con S1`).
- `test polo SAL/ENT = F` y `test q SAL/ENT = Q` miden el par de polos dominante de
  H(SAL/ENT) (sin `/`, de todos los modos del circuito: sirve para un oscilador) **sin
  transitorio**: son instantáneos. En un oscilador, `polo` da la frecuencia de arranque y
  avisa si el par crece (el circuito arranca). Si no hay par complejo, `polo` da el polo real
  dominante (un RC) y `q` no se define.

**Análisis a mostrar: `sim`** (no es un test, es lo que el Studio y `analisis.py` simulan
por defecto):

```
sim op
sim tran 100u paso 2n empujon C1 [desde 50u]
sim ac 10 1meg [puntos 30]
```
- `tran` es la duración del transitorio y `desde` el inicio de la ventana que se mide (por
  defecto el 70 % final). `empujon C1` arranca un oscilador con un pulso de 10 ns.
- Las redes se citan por su nombre de `red` (o `REF.PIN`); la masa es `0`.
- Todas las pruebas de un archivo comparten un solo netlist; las de punto de operación van
  en una corrida y las de transitorio, en una por cada `tran/paso/empujon`.

## 6. Revisión automática

| Aviso | Qué es | Qué hacer |
|---|---|---|
| solapes | dos cables comparten un tramo | separar componentes |
| cruces | cables de redes distintas se cruzan sin unión | mover un componente, `orden`, `por` o `masa` |
| sobre cuerpos | un cable pasa sobre un componente | mover el componente |
| toques | un cable pasa por un pin o la patita de un pin ajeno | mover un paso |
| uniones malas | una unión con menos de 3 cables | avisar (es un error del compilador) |
| sobre rotulos | un cable pasa sobre el nombre o el valor de un componente | mover un paso |

Los rótulos se colocan con una regla fija (`msdiseno.posiciones_rotulos`): se prueba a la
derecha, encima, debajo y a la izquierda (una pieza horizontal de dos pines empieza por
encima) y gana el primer lado donde el texto no tapa la salida de ningún pin. El trazador
además evita pasar sobre el texto (cada paso encima cuesta como 6 pasos de cable). Los
rótulos se escriben alineados arriba a la izquierda (algunas plantillas, como el J310, el
inductor o los diodos, los traían centrados o a la derecha y quedaban sobre el símbolo) y
el texto del cursor de `pot`/`capv` ("50 %") va debajo del valor, que Multisim rehace en dos
renglones ("100kΩ" / "Key=A").

Después de compilar, el trazador arranca y vuelve a trazar las redes con cruces o choques
con todas las demás ya puestas, hasta 3 vueltas, y se queda con lo mejor.

`--verificar` abre el archivo en una instancia oculta de Multisim (no toca la que esté
abierta), saca el reporte de netlist y lo compara red por red con lo pedido (las masas
juntas; los instrumentos no salen en ese reporte), compara los valores R, L, C y guarda la
captura del esquema.

## 7. Simulación por código

`simular.py` usa el motor de Multisim por su API COM, igual que el ejemplo oficial *SPICE
Command Line* de NI:

1. abre el circuito, lo carga en XSPICE y el comando `listing` devuelve el **netlist SPICE
   exacto** que arma Multisim (con los modelos de los transistores);
2. ejecuta en un documento nuevo un archivo de comandos nutmeg (`source`, `save`, `tran` o
   `ac`, `write-and-destroy-iplot`) y **espera** a que termine (DoCommandLine es asíncrono);
3. lee las ondas y mide f0 (cruces interpolados), Vpp, valor medio y THD (armónicos 2 a 5).

**Osciladores**: desde el punto de operación exacto un oscilador puede no arrancar. Con
`--empujon C1` se agrega un pulso de corriente de 10 ns en paralelo con C1: conserva el
punto de operación (corrientes de choques incluidas) y el arranque es reproducible.
Comprobado con el oscilador Colpitts del ejemplo 02: 2894,30 kHz, 5,83 Vpp en el colector y THD
1,35 %, lo mismo que la simulación hecha a mano en la interfaz (2894,29 kHz, 5,83 Vpp, 1,3 %).

## 7b. Motor propio (`netlista.py`, `motor.py`, `analisis.py`)

Para simular no hace falta Multisim:

1. `netlista.py` arma el netlist SPICE del `.ms14` con las mismas plantillas que usa
   Multisim (cada componente guarda la suya: `%t` nodo de un pin, `#N` parámetro, modelos
   `.MODEL`/`.SUBCKT`). Sale igual al `listing` de Multisim, con los nodos nombrados como las
   redes del programa; el potenciómetro y el capacitor variable ya van con su posición.
2. `motor.py` lo resuelve como SPICE: análisis nodal modificado, Newton-Raphson con
   limitación de juntura (y pasos de gmin y de fuentes si no converge), regla trapezoidal en
   el transitorio (Euler en el primer paso y en cada quiebre de una fuente de pulsos) y AC
   linealizado. Modelos: diodo, BJT de Gummel-Poon con cargas de juntura y de difusión,
   JFET, MOSFET nivel 1, fuentes controladas (POLY y `value={...}`), interruptores con y sin
   histéresis, transformadores, subcircuitos con parámetros.
3. `analisis.py` lo traduce a UHIN: `V(RED)`, `V(R1)`, `I(R1)`, `I(Q1.C)` (corriente que
   entra por el pin), `P(R1)` (potencia que absorbe: negativa en las fuentes), `Q(C1)`/`E(C1)`
   (carga y energía) y `F(L1)`/`E(L1)` (flujo y energía); tabla del punto de operación,
   gráficas (`--png`) y datos (`--csv`).

**Validado contra Multisim** (workflow, 10 ejemplos): todos los test pasan con los dos
motores; el punto de operación coincide nodo por nodo (diferencia máxima 87 µV); el Colpitts
da 2894,30 kHz, 5,83 Vpp y THD 1,35 % en los dos; el oscilador a cristal, 4,001640 MHz en
los dos con el mismo paso. Un transitorio largo tarda algo más que en Multisim (unos 10 s
para 120 000 pasos) pero no abre ningún programa.

**El paso del transitorio fija la frecuencia**: la regla trapezoidal (la de SPICE y la de
Multisim) baja la frecuencia de una oscilación en (ωh)²/12. Con 4 MHz y 2,5 ns son 330 ppm;
con 0,5 ns, 13 ppm. Para un test de frecuencia fino, paso pequeño o `test polo`.

## 7c. La ecuación del circuito (`ecuacion.py`, pestaña Ecuación)

Todo circuito cumple G x + C dx/dt = u (las piezas no lineales, linealizadas en su punto de
operación). De ahí, para una salida y una entrada: H(s) = N(s)/D(s) con sus polos (f0, ζ, Q
de cada par), ceros, ganancia en DC, la **ecuación diferencial**
a_n y⁽ⁿ⁾ + … + a_0 y = b_m u⁽ᵐ⁾ + … + b_0 u y, si el circuito es chico, **H(s) simbólica**
en los nombres de las piezas (el tanque del ejemplo 05:
`L1·RP·s / (C1·L1·R1·RP·s² + L1·(R1 + RP)·s + R1·RP)`).

Los polos salen de los autovalores generalizados de (G, −C) (`ecuacion.polos_de`). Un par casi
sobre el eje jω —un cristal: σ de cientos frente a ω de 3·10⁷— sale de ahí con un error de
cientos en σ, justo lo que decide si el oscilador arranca (el ejemplo 12 daba +653 1/s y son
+170): cada par con ζ < 0,01 se rehace por desplazamiento e inversión (los autovalores de
(G + s₀C)⁻¹C son −1/(s − s₀)), verificado con la resistencia negativa que ve el cristal. Los
modos naturales dejan fuera los polos reales con τ > 100 s (`sin_fugas`): son capacitores que
se cargan por gmin o por un interruptor abierto, y con G casi singular su signo sale al azar.

La **forma reducida en la banda** quita los polos y ceros muy por encima (su efecto es una
constante), pasa al origen los muy por debajo y cancela los pares cercanos: el emisor común
del ejemplo 03 pasa de orden 6 (polos de 1 Hz a 6500 GHz) a orden 2 —pasa-altos en 69 Hz por
pasa-bajos en 20 MHz, 39,8 dB— con 0,00 dB de error en 100 Hz–1 MHz. Dos circuitos con la
misma H reducida hacen lo mismo en esa banda.

## 7d. Simplificador (`simplificar.py`, Ctrl+M en el Studio)

Dos modos:

- **Menos componentes**: junta piezas en serie y en paralelo (R, L, C), quita las que no
  hacen nada (pata suelta, las dos patas en la misma red) y prueba abrir o puentear cada
  pieza pasiva.
- **Menos dificultad**: valores comerciales (E12; si el circuito no lo admite, E24), piezas
  fáciles de conseguir (`BF517` → `2N2222A`, operacionales raros → `741`/`TL071ID`, diodos de
  uso general) y menos valores distintos.

Cada cambio se acepta solo si el circuito sigue haciendo lo mismo, con el motor propio sobre
una **huella**: el punto de operación de cada red (2 % o 20 mV), H(jω) de cada par de los
test en su banda (0,5 dB y 5°) y, en un oscilador, el polo que arranca (0,5 %). Sin test de
frecuencia se usa la respuesta de cada red a la fuente `vac`; sin nada que mire la
frecuencia, solo se admiten los cambios exactos y los de resistencias. En un oscilador la
tolerancia de la frecuencia es la mitad de la más estricta de sus test (un cristal con
±0,02 % se compara a ±0,01 %).

**Reglas de estructura** (desde el 2026-10-06, tras un caso real: en el oscilador a cristal
se aceptó "abrir C2" porque la frecuencia no cambiaba, y la salida SAL desapareció con R3
colgando): una red con nombre solo puede desaparecer si era el nodo del medio de dos piezas
juntadas en serie; al puentear, las dos redes unidas tienen que conservar su tensión; y
ninguna pieza puede quedar con menos pines conectados que antes. El compilador avisa
además de toda pieza que quede colgando ("R3 queda colgando (pin 2, pin 3 sin conectar)"). Al cambiar una pieza
por otra se acepta si cumple todos los test que el original cumplía. **Red de seguridad**: al
final se compila de verdad y se corren todos los test; si alguno falla, se busca el cambio
que lo rompe, se prohíbe y se vuelve a simplificar sin él.

Ejemplo 11 (un RC "como viene en una guía"): 8 → 4 componentes —R1 y R2 en serie, C1 y C2 en
paralelo, RX despreciable, RS de 1 Ω puenteada, valores 6,8 k / 16 n / 100 k— y sus 3 test
siguen pasando. En el Colpitts (ejemplo 02) prueba quitar C3, la huella lo admite (la
frecuencia de arranque solo cambia 0,26 %) pero el test de Vpp lo rechaza: el circuito ya es
mínimo.

## 8. Tipos disponibles

| Tipo | Qué es | Pines | Parámetros |
|---|---|---|---|
| `res` | resistencia | 1 2 | valor |
| `pot` | potenciómetro | 1 2 (cursor) 3 | valor paso pos |
| `cap` | capacitor | 1 2 | valor ic |
| `cape` | capacitor electrolítico (pin 1 = +) | 1 2 | valor ic |
| `capv` | capacitor variable | 1 2 | valor paso pos |
| `ind` | inductor | 1 2 | valor ic |
| `trafo` | transformador 1 primario 1 secundario | p1pos p1neg s1pos s1neg | — |
| `trafo_2p` | transformador 2 primarios 1 secundario | p1pos p1neg p2pos p2neg s1pos s1neg | — |
| `trafo_ct` | transformador con secundario partido | p1pos p1neg s1pos s1neg s2pos s2neg | — |
| `cristal` | cristal de cuarzo (de la base de Multisim) | X1 X2 | ls cs rs co, o f (frecuencia serie) |
| `spst` | interruptor simple (abierto al abrir el archivo) | 1 2 | — |
| `spdt` | conmutador (común 2; arranca en el 1) | 1 2 3 | — |
| `pulsador` | pulsador normalmente abierto | 1 2 | — |
| `sw_vc` | interruptor controlado por tensión | inA outA ctrlp ctrln | von voff ron roff |
| `rele5` `rele24` | relé (bobina L1-L2, contacto C1-C2) | L1 L2 C1 C2 | — |
| `vdc` | fuente DC (pin 1 = +) | 1 2 | valor |
| `vcc` `vdd` `vee` | alimentación global (un solo pin) | VCC / VDD / VEE | valor |
| `gnd` | masa | 1 | — |
| `vac` | fuente senoidal | 1 2 | amp f offset fase retardo ac |
| `vacp` | fuente de red (valor eficaz) | 1 2 | vrms f fase |
| `vpulso` | fuente de pulsos | 1 2 | v1 v2 ancho periodo retardo subida bajada |
| `reloj` | onda cuadrada | 1 2 | f v ciclo |
| `idc` | fuente de corriente | 1 2 | valor |
| `1N4148` `1N914` `1N4001` `led` `diodo` | diodos | A K | — |
| `2N2222A` `2N2222` `2N3904` | NPN | C B E | — |
| `2N3906` | PNP | C B E | — |
| `BF517` `MRF927T1` | NPN de RF | C B E | — |
| `mosn_dep` | MOSFET N de empobrecimiento (virtual) | D G S | — |
| `mosn_4t` `mosp_4t` | MOSFET de 4 terminales (virtual) | D G S SUB | — |
| `IRFD110` | MOSFET N de enriquecimiento | D G S | — |
| `J310` | JFET N de RF (reemplazo del 3N187) | D G S | — |
| `2N3819` | JFET N de uso general (no está en la base de Multisim 14: derivado del J310 con el modelo SPICE3 del fabricante, IDSS 11,7 mA, VP −3 V) | D G S | — |
| `741` `UA741CD` `TL071ID` `LF356BN` | operacionales | IN+ IN- OUT VS+ VS- BAL1 BAL2 | — |
| `AD633` | multiplicador analógico AD633AN (modelo de la hoja de datos: ver "Agregar un tipo" más abajo) | X1 X2 Y1 Y2 VS- Z W VS+ | — |
| `AD734` | multiplicador analógico AD734AN de 10 MHz (modelo de la hoja de datos; como multiplicador se une W con Z1 y U0 U1 U2 van a masa) | X1 X2 Y1 Y2 Z1 Z2 U0 U1 U2 W ER DD VS+ VS- | — |
| `CD40106` | una compuerta del inversor Schmitt CD40106B a 12 V (modelo analógico de la hoja de datos; VDD y VSS ocultos, como en Multisim) | 1I 1O | — |
| `CD4070` | una compuerta XOR del CD4070B a 12 V (modelo analógico) | 1A 1B 1Y | — |
| `CD4069UB` | una compuerta del inversor sin buffer CD4069UB a 12 V (par CMOS nivel 1: sirve en zona lineal, osciladores Pierce) | I1 O1 | — |
| `CD4007N` | el NMOS Q1 del CD4007UB (compuerta pin 6, drenador pin 8, fuente pin 7; nivel 1, VT 1,5 V, BETA 0,63 mA/V2) | D G S | — |
| `CD4007P` | el PMOS del CD4007UB con su sustrato (pin SUB = VDD; nivel 1, VT -1,5 V, BETA 0,63 mA/V2, GAMMA 0,5) | D G S SUB | — |
| `CD4007INV` | un par del CD4007UB cableado como inversor a 12 V (el mismo modelo que el CD4069UB) | I1 O1 | — |
| `CD4066` | las 4 llaves analógicas del CD4066B (vswitch, control respecto de VSS) | D1 S1 IN1 ... D4 S4 IN4 VDD VSS | — |
| `XSC` | osciloscopio 2 canales | 1 = A+, 4 = A−, 2 = B+, 5 = B−, 3 y 6 = disparo | — |
| `XSC4` | osciloscopio 4 canales | 1 2 3 4 (canales), 5 6 | — |
| `XFC` | frecuencímetro | 1 | — |
| `XFG` | generador de funciones | 1 = +, 2 = común, 3 = − | — |
| `XMM` | multímetro | 1 2 | — |
| `XBP` | trazador de Bode | 1 2 (entrada), 3 4 (salida) | — |
| `XNA` | analizador de redes | 1 2 | — |

`python construir_plantillas.py --lista` muestra la tabla actual.

**Cristal**: `X1 cristal f=4M ls=0.1 rs=40 co=5p en X,Y h` reescribe el modelo de la pieza
(`.SUBCKT` con Ls, Cs, Rs y C0) con esos valores (`f` fija Cs a partir de Ls) y le da un
nombre propio; el rótulo muestra la frecuencia (`XTAL_4MHz`). Sin parámetros queda el
HC-49/U de 5 MHz de la base (Ls 0,08 H, Cs 13 fF, Rs 50 Ω, C0 4,5 pF). Ejemplo 08.

**Piezas interactivas**: interruptores, pulsadores y potenciómetros cambian con una tecla
cuando se simula en la interfaz. En la simulación por código los interruptores quedan en
su posición inicial (spst abierto, spdt en el 1, pulsador abierto); el relé sí se simula
de verdad (bobina de 27 mH y 500 Ω, cierra con 7,5 mA: ejemplo 10). El potenciómetro y el
capacitor variable se simulan con su valor y el cursor al 50 % (o `pos=N`): en el netlist
Multisim deja marcadores (dos resistencias de 1 mΩ; 50 pF) que fija la interfaz, y `uhin.py`
los reemplaza por los valores reales antes de simular. Para conmutar por código usar `sw_vc`
con una fuente de control (ejemplo 09).

**Agregar un tipo**: añádelo a `CATALOGO` en `construir_plantillas.py` con su grupo,
familia y nombre de Multisim y los índices de sus parámetros en el `CiaParamList`; el
constructor lo busca en `tools/cosecha/`, en los ejemplos de NI y en los diseños del
usuario. Si ningún diseño lo tiene, tráelo de la base de Multisim con
`python cosechar.py GRUPO FAMILIA NOMBRE` (p. ej. `Misc CRYSTAL "HC-49/U_3MHz"`,
`Transistors JFET_N J310`) y vuelve a correr `python construir_plantillas.py`. Si la pieza
**no está en la base** (como el 2N3819 en Multisim 14), se agrega a `DERIVADOS` en
`construir_plantillas.py`: se copia una pieza parecida que sí está (el J310) y se le cambia el
`.MODEL` (solo parámetros SPICE3, los que entiende Multisim) y el nombre. Con `"renombrar":
False` y `"sub_viejo"` (el nombre del `.SUBCKT`, que puede no ser el de la pieza) se cambia solo
el modelo de una pieza que sí está: así va el **AD633** (`AD633AN`, multiplicador analógico,
pines `X1 X2 Y1 Y2 VS- Z W VS+`). Su macromodelo de Analog Devices no converge en el transitorio
(ni en el motor de Multisim: "Timestep too small" en sus nodos internos `vnc`/`voos`, con
cualquier amplitud y paso), así que lleva el modelo de su hoja de datos: `W = (X1-X2)(Y1-Y2)/10 V
+ Z`, entradas de 10 MΩ y un polo en 1 MHz. Comprobado contra la teoría y contra el motor de
Multisim (duplicador: 2,0000 MHz, 1,118 Vpp, 1,250 V en los dos). Con el AD633 la API de 32 bits a
veces se cae al abrir el archivo de UHIN y abre bien el que Multisim ya guardó: `--verificar`
lo normaliza antes (`NORMALIZAR_ANTES` en `uhin.py`) y `multisim_com.revisar` reintenta; aun así
puede fallar, y entonces vale la corrida directa con `simular.py` sobre el `.ms14` normalizado.
`motor.parche_ad633` deja el macromodelo original simulable si alguien vuelve a usarlo (quita la
red de un cero en 20 MHz y la fuente del consumo), pero no basta para que converja.

**Chips CMOS (CD40106, CD4070, CD4069UB, CD4066)**: en Multisim son piezas digitales ideales
(`d_inverter`, `d_xor` sin umbrales ni histéresis) o XSPICE (`aswitch`) que el motor propio no
entiende. `DERIVADOS` les pone un modelo analógico de la hoja de datos a 12 V con `"reemplazos"`
(cambios directos sobre el XML: la plantilla `a%p_a ...` pasa a `x%p ...`, se vacían las plantillas
de los puentes A/D de cada pin y el `.MODEL` digital se cambia por un `.SUBCKT`; `{modelo:N}` pone el
modelo con el `.SUBCKT` llamado N). **Hay que renombrar la pieza y su modelo** (`CD40106B_12V`...):
con el nombre de la base, Multisim 14 rehace la plantilla digital al abrir el archivo. Las
alimentaciones quedan dentro del modelo (fuente de 12 V interna; los pines VDD/VSS ocultos no se
usan) salvo en el CD4066, que las tiene visibles. Los Schmitt usan interruptores de transición suave
(`vswitch`) con la histéresis por realimentación positiva desde un nodo de estado: con interruptores
de histéresis (`SW`) Multisim no halla el punto de operación de un oscilador RC. Comprobados contra
Multisim (oscilador RC del CD40106: 118,30 kHz en los dos). Las piezas de varias secciones salen en el
reporte de Multisim como `U1A`: `--verificar` las lee como `U1` e ignora los pines ocultos VDD/VSS.

**Motor propio con estos chips** (2026-10-12): el punto de operación de un oscilador con Schmitt es
inestable y Newton salta alrededor; si nada converge, prueba Newton amortiguado (pasos de 0,2 V a
0,5 mV) con pasos de gmin. En el transitorio, mientras un `vswitch` está a medio camino se usa Euler
implícito (la regla trapezoidal oscila y, en el lazo regenerativo, crece) y un paso que mueve un nodo
más de 5 V (`DV_MAX`) se repite con un cuarto del paso (Newton caía en soluciones espurias). Con
pasos acortados, `tran` entrega igual la grilla uniforme de `paso` (interpolada), la que suponen los
análisis por FFT. `test polo` con varios osciladores en el mismo circuito toma el par más cercano a la
frecuencia esperada. Límite conocido: el transitorio de paso fijo no sigue el crecimiento muy lento
de un oscilador a cristal (sigma/omega ~ 1e-4): se estanca en una amplitud chica que depende del
paso; el arranque se comprueba con `test polo` y la amplitud de régimen, con `--verificar` (Multisim,
paso adaptativo).

**Cambiar una pieza de un circuito ya hecho** por otra de la base de Multisim (aunque no
tenga plantilla): `python cosechar.py --en circuito.ms14 U1 Analog OPAMP LF356BN`. El
archivo se vuelve a guardar primero por Multisim (`ReplaceComponent` falla sobre un `.ms14`
que Multisim nunca guardó) y el resultado sale en `circuito_U1.ms14`. La pieza reemplazada
no puede ser R, L ni C (limitación de la API).

## 8a. Osciloscopios y ondas de las dos plataformas

- **Ajustes del osciloscopio en la linea del instrumento** (lo que se ve al pulsar Run, sin tocar nada):
  `XSC1 XSC en X,Y base=500n a=2 pa=0 b=2 pb=-3 nivel=0` con `base` en s/div, `a`/`b` en V/div,
  `pa`/`pb` la posicion de cada canal en divisiones (de -3 a 3) y `nivel` el disparo en voltios; en el XSC4,
  `c1`..`c4` y `p1`..`p4`. Sin ellos Multisim deja los de la plantilla (5 ms/div y 1 V/div en el XSC, que con
  una senal de MHz se ve como una franja; el XSC4 traia un canal en 5000 V/div).
  `validacion/ajustar_osciloscopios.py` los calcula de la validacion (algunos ciclos en pantalla, la onda
  entera y centrada con acoplamiento DC, disparo en la media del canal A).
- **Simulacion interactiva (boton Run)**: el `.ms14` sale con el paso maximo de la linea `sim tran ... paso P`
  (en la simulacion interactiva y en el analisis transitorio) y, si esa linea tiene `empujon` (un
  oscilador), con condiciones iniciales en cero, para que arranque como al encender la fuente (desde el punto
  de operacion un oscilador puede quedarse quieto en Multisim). Sin esto Multisim usa el paso automatico y
  deforma las senales de MHz (el duplicador de 2 MHz salia con 13,6 Vpp en vez de 11,3). La plantilla de
  esos ajustes es `simulacion_base.txt` (de un ejemplo de NI, sin nodos propios).

- `python osciloscopio.py x.uhin XSC 1=SAL 2=ENT` pone el osciloscopio (XSC de 2 canales o XSC4 de 4) en el
  lugar del dibujo sin cruces ni cables sobre rotulos (prueba posiciones arriba del circuito y abajo,
  girado, con el compilador; `--espejo` prueba tambien el instrumento reflejado, util con 3 o 4 canales),
  conecta el borne + de cada canal a su red (el - queda abierto: Multisim lo refiere a masa) y le pone a esa
  red el color del canal. Si no hay lugar arriba, baja todo el circuito. Volver a correrlo lo reemplaza.
- `python ondas.py vistas.json [--solo propio|multisim]` simula cada parte de la guia (las redes del
  osciloscopio, el transitorio, los cambios al generador y los interruptores) con el motor propio y con
  Multisim y deja una figura por parte con las dos ondas lado a lado, la frecuencia, el Vpp, la media y, en
  AM, la envolvente y m; los valores y las diferencias van a `valores.json`. Con un cristal, el motor propio
  da la frecuencia por los polos (no sigue su crecimiento lento) y Multisim la onda de regimen.

## 8b. Ejemplos y workflow

`tools/ejemplos/` (cada uno con sus `test` sacados de la teoría):

| Archivo | Qué muestra |
|---|---|
| `01_divisor_de_tension` | lo mínimo: fuente, dos resistencias, masas locales |
| `02_colpitts` | oscilador Colpitts con punto Q, f0 y Vpp comprobados |
| `03_emisor_comun` | amplificador con divisor de base, emisor desacoplado y ganancia AC |
| `04_inversor_741` | operacional reflejado, realimentación por arriba, VCC/VEE globales |
| `05_tanque_rlc` | selectividad de un tanque LC con pérdidas |
| `06_instrumentos` | osciloscopio y frecuencímetro conectados |
| `07_rieles_cable_y_orden` | `por y=N`, `cable` con recorrido fijo, LED |
| `08_oscilador_cristal_pierce` | oscilador Pierce: J310 y cristal de 4 MHz, f0 a ±0,02 %; R3 como resistencia variable (cursor unido a un extremo) |
| `09_interruptores` | spdt y spst en su posición inicial y modulador ASK con `sw_vc` |
| `10_rele_y_pulsador` | relé de 5 V que cierra su contacto (simulado de verdad) y pulsador abierto |
| `11_filtro_para_simplificar` | un RC con piezas de más y valores raros: el simplificador lo deja en 4 piezas |
| `12_colpitts_y_cristal_2n3819` | dos osciladores en uno: Pierce con 2N3819, S1 elige inductor de 1 mH (Colpitts, 0,91 MHz) o cristal HC-49/U (4,936 MHz); R3 de 100 k por CO como carga de la salida (tabla de la guía) |

**Workflow** (`python prueba.py`): entorno (Multisim, API COM, base, numpy), biblioteca de
plantillas, cada ejemplo compilado, verificado en Multisim y con sus `test` **en los dos
motores** (Multisim y el propio) más la comparación del punto de operación nodo por nodo;
luego la ecuación de cada ejemplo con test de frecuencia (forma reducida con error < 0,5 dB)
y el simplificador sobre el ejemplo 11; al final lo que falla y los pendientes de la sección 10. `--rapido` omite Multisim (4 s); `--banco`
agrega la ida y vuelta sobre los diseños reales del corpus (unos 15 min). Córrelo después
de tocar cualquier herramienta: todo debe salir OK (también "sobre rotulos 0").

## 8c. UHIN Studio

`python uhin_studio.py [archivo.uhin | archivo.ms14]` abre el IDE (mismo patrón que PITXIN
Studio):

| Tecla | Qué hace |
|---|---|
| F5 | compila, dibuja el circuito y corre los `test` con el motor propio (sin Multisim) |
| F6 | compila, verifica el netlist en Multisim oculto y corre los `test` en Multisim |
| F7 | abre el `.ms14` en Multisim |
| F8 | simula (punto de operación, transitorio o AC) y grafica (pestaña Simulación) |
| F9 | ecuación del circuito: H(s), polos, Q, ecuación diferencial, Bode (pestaña Ecuación) |
| Ctrl+M | simplifica: la versión simple se abre en una pestaña nueva |
| Ctrl+D | decompila un `.ms14` (también al abrir uno con Ctrl+O) |
| F1 | esta guía |
| Ctrl+S / Ctrl+N / Ctrl+W / Ctrl+F / Ctrl+K | guardar, nuevo, cerrar, buscar, comentar |

Abajo: **Consola** (cada "linea N" es un enlace a esa línea), **Circuito** (el dibujo de
`dibujar.py`; zoom con Ctrl+rueda, "Hoja completa" muestra la hoja con grilla y marco; un
clic sobre un componente lleva a su línea), **Tests** (doble clic: ir a la línea),
**Simulación** (análisis y sus datos arriba —se llenan con los `sim` o los `test` del
programa—; si el circuito tiene interruptores, una casilla por cada uno: marcada = en su
otra posición, y la pestaña Ecuación usa la misma; en un `sim` se escribe `con S1` y en
`analisis.py`, `--con S1`; señales a la izquierda: tensiones de red y, por componente, corrientes por pin,
potencia, carga y energía; gráficas con zoom a la derecha, o la tabla del punto de operación;
el título de la gráfica y el nombre que propone al guardarla dicen cómo estaba cada interruptor
por lo que conecta —`S1 en L1`, `S1 en X1`, `S2 cerrado`—, igual que el título por defecto de
`analisis.py --png`, que se cambia con `--titulo`)
y **Ecuación** (salida, entrada y banda; texto con H(s) y la forma reducida, Bode exacto y
reducido). El menú
*Archivos de prueba* abre los ejemplos. Autoprueba sin ventana:
`python uhin_studio.py --prueba salida.txt` (compila, dibuja y decompila cada ejemplo).

## 9. Lo que se sabe de Multisim (no volver a dudar)

- Manda el dibujo: Multisim reconstruye los nodos al abrir. Aun así el compilador escribe
  un `CiNode` por red, como el propio Multisim. (Los "cables negros" que parecían verse en
  algunas capturas eran un efecto de mirar la imagen reducida: los píxeles son rojos puros.)
- El título de la hoja no se cambia (es la clave del circuito en varias tablas del
  proyecto; si no coincide, el archivo abre sin componentes).
- Los saltos de línea dentro de atributos (modelos SPICE de varias líneas) se conservan
  literales al escribir; si se pierden, el netlist sale bien pero **el simulador falla**
  ("Unexpected simulation error"). Por eso `--verificar` no basta para dar un circuito por
  bueno: hay que simularlo.
- `ReplaceComponent` (API COM) solo funciona sobre un archivo que Multisim ya guardó una vez
  y solo desde VBScript de 32 bits; `multisim_com.normalizar()` (o `uhin.py --normalizar`)
  lo vuelve a guardar por Multisim y desde ahí funciona.
- `GetCircuitImage` captura una ventana fija de 1200×900 px desde el origen de la hoja; el
  zoom de la API no la cambia. Para ver la hoja entera: `dibujar.py`.
- Dos pines en el mismo punto se unen con un cable de largo cero (así los guarda Multisim).
- Un refdes repetido o vacío lo renumera Multisim al abrir con el siguiente número libre de
  su prefijo; el decompilador hace lo mismo y lo anota en un comentario.
- En SPICE `M` es mili y mega es `meg` (Multisim escribe así su netlist); en UHIN `M` es mega
  como en las guías y `meg` también se entiende.
- El "empujón" de arranque se inserta antes del `.end` final: un reemplazo ingenuo de
  `\n.end` también entraba en cada `.ends` y metía otro pulso dentro de un subcircuito (el del
  potenciómetro); corregido el 2026-10-05.
- Los símbolos animados (interruptores, relés) guardan una copia de sus pines y su dibujo por
  cada posición; en `Objects` va el dibujo de la posición actual y el compilador lo deja en la
  posición inicial para que el esquema no contradiga al circuito.

## 10. Pendiente

- Diseños del corpus con piezas sin plantilla (unos 124: digitales, motores,
  microcontroladores): fuera del catálogo actual; se agregan cuando un circuito los necesite.
- En la ida y vuelta del banco cada diseño conserva la posición original de sus piezas;
  donde estaban muy juntas quedan algunos cruces (son de la colocación, no del trazador).
- Motor propio: el transitorio es de paso fijo (con acortes): un oscilador a cristal no llega a su
  amplitud de régimen (ver "Chips CMOS" en la sección 8); haría falta control de paso por error de
  truncamiento local.
- Motor propio: el MOSFET es nivel 1 (sin BSIM) y no hay ruido ni distorsión por análisis
  (la THD sale del transitorio). El simplificador junta, quita y cambia valores o piezas;
  todavía no sintetiza una topología nueva desde H(s) (por ejemplo Cauer o Foster).
