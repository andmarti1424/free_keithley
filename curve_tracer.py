#!/usr/bin/env python3
"""
curve_tracer.py - Trazado manual de curvas de placa con el probador de válvulas y el Keithley 2015.

El programa indica cada punto (posición de S3 = Va, y Vg con RV2). Vos lo ajustás y apretás ENTER,
y el Keithley mide Ia sobre R17 (bornes J1/J2: 1 mV = 1 mA). Controla la disipación de placa antes
y después de cada punto, y al final genera las líneas para valves_data.csv y valves_specs.csv del
loadline_plotter.

Opcionalmente ajusta el modelo de Koren a lo medido y agrega valores extrapolados: por debajo de
la Va más baja medida, por encima de la más alta (hasta VaMax) y hasta Pmax. Todo va a un solo
archivo, NOMBRE_fecha_valves_data.csv, bajo el mismo nombre: primero los valores medidos y después
los extrapolados, cada bloque con su comentario ("ESTOS SON LOS VALORES MEDIDOS" / "...EXTRAPOLADOS").
Al final, como comentario, la línea para valves_specs.csv.
Como una misma curva queda repartida en dos líneas, loadline_plotter tiene que ordenar los puntos de
cada curva por Va (allplotter.py con el cambio del 2026-12-21).
Durante la medición las lecturas se guardan en
NOMBRE_fecha_raw.csv, por si se corta; ese archivo se borra al exportar. Si el Keithley deja de
responder o una lectura da overflow, se exporta lo medido hasta ahí.

Conexiones:
  - Keithley 2015 en J1/J2 (DCV), por RS-232 a 19200 baud, terminador CR (igual que logger.py).
  - S7 cerrado (M1 puenteado) y S10 en APAGADO (sin compensación de M2).
  - Fluke en J9/J10 para ajustar Vg, y en J13/J14 para leer Va cuando el programa la pida.

Uso:  python curve_tracer.py                          medir
      python curve_tracer.py --extrapolar X_valves_data.csv   extrapolar después, desde lo ya medido.
                                 Genera X_extrapolado_valves_data.csv, sin tocar el original
      python curve_tracer.py --exportar X_raw.csv     exportar desde el respaldo de una medición
                                 que se cortó (por ejemplo, si se colgó la PC)
Requisitos: python 3.8+, pyserial (no hace falta con SIM = 1); numpy y scipy solo para extrapolar.
"""

# ---------------------------------------------------------------- ajustes
SIM = 1                # 1: simula la válvula y el Keithley (para probar el programa sin equipos)
DEBUG = 0              # 1: muestra el tráfico del puerto serie
PORT_LINUX = '/dev/ttyUSB0'
PORT_WINDOWS = 'COM3'
SERIAL_TIMEOUT = 2     # s, más un margen según NPLC
COMMAND_WAIT = 0.05    # s después de cada comando sin respuesta (ver logger.py)
NPLC = 10              # integración larga: lectura estable, ~0,2 s por lectura
KEITHLEY_RANGE = 0.1   # V. Rango de 100 mV: hasta 100 mA sobre R17
OVERFLOW = 9e37

# Banco
R17 = 1.0              # ohm, resistencia de cátodo (J1/J2). Ia (mA) = V (mV) / R17
R9 = 100.0             # ohm, resistencia de placa en el zócalo, entre J13 y la placa
R_K_EXTRA = 0.0        # ohm extra en el cátodo (resistencia de M1 si S7 queda abierto; con S7 cerrado, 0)
R_OUT = 50.0           # ohm, resistencia de salida estimada del regulador (R8 + Q1): corrige Va
                       # entre la Ia a la que la mediste y la de cada punto. 0 = sin corrección
IA_MAX = 22.0          # mA. El limitador (Q3) actúa en ~24 mA: arriba de esto la Va ya no es la de S3
IA_ZERO = 0.01         # mA. Por debajo se toma como 0 (corte)
WARN_FRACTION = 0.9    # aviso cuando Pa supera esta fracción de Pmax
STEP_MARGIN = 1.15     # margen sobre la Ia estimada para el próximo punto

# Tensiones de placa: posiciones fijas de S3 (V nominales). Se usan las que no superan VaMax.
VA_POINTS = (52, 82, 100, 120, 150, 175, 201, 248)
# Tensiones extra con S3 en VARIABLE (RV5): completan el codo de las curvas cercanas a Vg = 0.
# Son objetivos para ajustar RV5: en el primer punto de cada una hay que escribir la Va medida en
# J13/J14. El banco llega hasta ~12 V. Vacío = ninguna.
VA_VARIABLE = (20, 35)

# Válvulas: (tipo, Pmax W, VaMax V, mu, gm mA/V, paso Vg, Vg mínima, Va ref, Ia ref, Cga pF, CgAEA pF)
#  - Pmax: disipación máxima de placa por sección. El programa no la deja superar.
#  - mu y gm: de hoja de datos. mu sirve para saltear los puntos en corte y estimar la Ia del
#    próximo punto; gm solo para la simulación.
#  - paso Vg y Vg mínima: las curvas van de Vg mínima a 0 V con ese paso (bias hasta -23,6 V).
#  - Va ref, Ia ref: punto donde se calculan mu, ra y gm para valves_specs.csv.
#  - Cga, CgAEA: capacidades de hoja de datos para valves_specs.csv (None = completarlas a mano).
VALVES = (
    ('ECC81',  2.5,  300,  60,   5.5, 0.5,  -5.0, 248, 8.0,  1.6, 2.3),
    ('ECC82',  2.75, 300,  17,   2.2, 2.0, -20.0, 248, 10.5, 1.5, 1.8),
    ('ECC83',  1.0,  300, 100,   1.6, 0.5,  -3.0, 248, 1.2,  1.6, 1.6),
    ('ECC85',  2.5,  300,  57,   5.9, 0.5,  -5.0, 248, 8.0,  1.5, 3.0),
    ('ECC88',  1.5,  130,  33,  12.5, 0.5,  -4.0, 100, 10.0, 1.4, 3.1),
    ('6N1P',   2.2,  250,  35,  4.35, 1.0,  -8.0, 248, 7.5,  None, None),
    ('6BK7',   2.7,  250,  43,   9.3, 0.5,  -6.0, 150, 12.0, None, None),
    ('6BS8',   2.0,  250,  36,   7.2, 0.5,  -7.0, 150, 10.0, None, None),
    ('12BH7',  3.5,  300, 16.5,  3.1, 2.0, -20.0, 248, 11.5, 2.6, 3.2),
    ('ECC99',  3.5,  400,  22,   9.5, 1.0, -12.0, 150, 12.0, 5.1, 5.8),
    ('6SN7',   5.0,  450,  20,   2.6, 2.0, -16.0, 248, 9.0,  None, None),
    ('6SL7',   1.0,  450,  70,   1.6, 0.5,  -4.0, 248, 2.3,  None, None),
)

# Extrapolación (opcional, se pregunta al final): ajusta el modelo de triodo de Koren a los puntos
# medidos y agrega valores extrapolados, bajo el mismo nombre: por
# debajo de la Va más baja medida, por encima de la más alta (hasta VaMax) y hasta Pmax.
EXTRAPOLATE = 1        # 1: ofrecerla al final; 0: no
MARK_MEASURED = '# ==== ESTOS SON LOS VALORES MEDIDOS'
MARK_EXTRAPOLATED = '# ==== ESTOS SON LOS VALORES EXTRAPOLADOS con el modelo de Koren'
EXT_PMAX = 1.0         # las curvas extrapoladas llegan hasta Pa = EXT_PMAX x Pmax
EXT_STEP_LOW = 10      # V, paso de los puntos extrapolados por debajo de la Va medida más baja
EXT_STEP_HIGH = 25     # V, paso por encima de la más alta
EXT_MIN_POINTS = 10    # puntos medidos con corriente necesarios para el ajuste
EXT_MAX_RMS = 5.0      # %, por encima se avisa que el ajuste es pobre

# Archivos del loadline_plotter (opcional). Si existen, al final se ofrece agregar las líneas.
VALVES_DATA_CSV = '../loadline_plotter/valves_data.csv'
VALVES_SPECS_CSV = '../loadline_plotter/valves_specs.csv'

# ---------------------------------------------------------------- programa
import csv
import datetime
import math
import os
import random
import re
import sys
import time
import traceback

PORT = PORT_WINDOWS if sys.platform == 'win32' else PORT_LINUX


class KeithleyTimeout(Exception):
    pass


class Quit(Exception):
    """El usuario pidió terminar: se exporta lo medido"""


class NextVa(Exception):
    """El usuario pidió pasar a la siguiente Va"""


class Keithley:
    """Mínimo necesario para medir Vdc con el 2015 por RS-232, como en logger.py"""

    def __init__(self):
        import serial
        self.serial = serial
        self.ser = serial.Serial()

    def open(self):
        s = self.ser
        s.port = PORT
        s.baudrate = 19200
        s.timeout = SERIAL_TIMEOUT
        s.parity = self.serial.PARITY_NONE
        s.stopbits = self.serial.STOPBITS_ONE
        s.bytesize = self.serial.EIGHTBITS
        s.xonxoff = False
        s.open()
        self.cmd('*RST')
        self.cmd(':INITiate:CONTinuous OFF;:ABORt')
        self.cmd('*OPC?')
        idn = self.cmd('*IDN?')
        for _ in range(2):  # un comando perdido no da error: se envían dos veces
            self.cmd(":SENS:FUNC 'VOLT:DC'")
            self.cmd(':SENS:VOLT:DC:RANG %g' % KEITHLEY_RANGE)
            self.cmd(':SENS:VOLT:DC:NPLC %g' % NPLC)
            self.cmd(':SYST:AZER:STAT ON')
            self.cmd(':SENS:VOLT:DC:AVER:STAT OFF')
            self.cmd(':TRIG:COUN 1')
            self.cmd('DISP:ENAB ON')
        return idn

    def close(self):
        if self.ser.is_open:
            try:
                self.cmd('DISP:ENAB ON')
            finally:
                self.ser.close()

    def cmd(self, c):
        if '?' in c:
            self.ser.reset_input_buffer()
        if DEBUG:
            print('TX >>', c)
        self.ser.write((c + '\r').encode())
        self.ser.flush()
        if c.startswith(':SENS:VOLT:DC:NPLC '):
            self.ser.timeout = SERIAL_TIMEOUT + 0.4 * float(c.split()[1])
        if '?' not in c:
            time.sleep(COMMAND_WAIT)
            return None
        raw = self.ser.read_until(b'\r')
        if not raw.endswith(b'\r'):
            raise KeithleyTimeout('Sin respuesta completa en %s s. Recibido: %r' % (self.ser.timeout, raw))
        r = raw.decode('ascii').strip()
        if DEBUG:
            print('RX <<', repr(r))
        return r

    def read_volts(self):
        v = float(self.cmd(':READ?'))
        return float('nan') if abs(v) >= OVERFLOW else v


class SimKeithley:
    """Válvula simulada con la ley de los 3/2, para probar el programa"""

    def __init__(self, valve):
        self.v = valve
        self.va = 0.0
        self.vg = 0.0
        mu, gm = valve['mu'], valve['gm']
        # Ia = K (Vg + Va/mu)^1.5, con gm = 1.5 K x^0.5 = gm_hoja en Ia_ref
        x = 1.5 * valve['ia_ref'] / gm
        self.k = valve['ia_ref'] / x ** 1.5

    def open(self):
        return 'SIMULACION'

    def close(self):
        pass

    def read_volts(self):
        time.sleep(0.02)
        x = self.vg + self.va / self.v['mu']
        ia = self.k * x ** 1.5 if x > 0 else 0.0
        ia = min(ia, 24.0)
        ia *= 1 + random.gauss(0, 0.0005)
        return ia * R17 / 1000 + random.gauss(0, 2e-7)


# ---------------------------------------------------------------- utilidades
def ask(prompt, default=None):
    """input() con valor por defecto. 'q' termina y exporta lo medido"""
    try:
        s = input(prompt).strip()
    except EOFError:
        raise Quit()
    if s.lower() == 'q':
        raise Quit()
    return s if s else default


def num(s):
    return float(s.replace(',', '.'))


def fmt(x, nd=3):
    s = ('%.' + str(nd) + 'f') % x
    s = s.rstrip('0').rstrip('.') if '.' in s else s
    return s if s not in ('-0', '') else '0'


def grid_values(v):
    n = int(round(-v['vg_min'] / v['vg_step']))
    return [round(-i * v['vg_step'], 3) for i in range(n, -1, -1)]   # de la más negativa a 0


def safe_filename(s):
    return re.sub(r'[^A-Za-z0-9._-]+', '_', s).strip('_') or 'valvula'


def measure_ia(meter):
    """Lee hasta que tres lecturas seguidas coincidan; devuelve Ia en mA (promedio de las tres)"""
    vals = []
    t0 = time.time()
    while True:
        v = meter.read_volts()
        if math.isnan(v):
            raise ValueError('el Keithley está fuera de rango (más de 100 mA en J1/J2?)')
        vals.append(v * 1000 / R17)
        last = vals[-3:]
        if len(last) == 3:
            spread = max(last) - min(last)
            if spread <= max(0.003 * abs(sum(last) / 3), 0.002):
                return sum(last) / 3, True
        if time.time() - t0 > 15:
            return sum(last) / len(last), False


def predict_ia(points, vg_next, va, mu):
    """Ia esperada en vg_next con la ley de los 3/2, desde el último punto medido a esta Va"""
    if not points:
        return None
    vg_l, ia_l = points[-1]
    x_l = vg_l + va / mu
    x_n = vg_next + va / mu
    if ia_l < 0.05 or x_l <= 0.2:
        return None   # cerca del corte la ley no sirve; la corriente es chica igual
    return ia_l * (max(x_n, 0) / x_l) ** 1.5 * STEP_MARGIN


def plate_voltage(va_j13, ia):
    """Va real entre placa y cátodo: lo medido en J13/J14 menos R9 y lo que cae en el cátodo"""
    return va_j13 - ia * (R9 + R17 + R_K_EXTRA) / 1000


# ---------------------------------------------------------------- medición
def choose_valve():
    print('\nVálvulas configuradas:')
    for i, t in enumerate(VALVES, 1):
        print('  %2d) %-6s  Pmax %.2f W   VaMax %d V' % (i, t[0], t[1], t[2]))
    while True:
        s = ask('Número de válvula: ')
        try:
            t = VALVES[int(s) - 1]
            break
        except (TypeError, ValueError, IndexError):
            print('  Elegí un número de la lista.')
    keys = ('type', 'pmax', 'vamax', 'mu', 'gm', 'vg_step', 'vg_min', 'va_ref', 'ia_ref', 'cga', 'cgaea')
    return dict(zip(keys, t))


def existing_names(path):
    names = set()
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            for line in f:
                if line.strip() and not line.lstrip().startswith('#'):
                    names.add(line.split(',')[0].strip())
    return names


def run():
    print('=' * 70)
    print(' Trazado de curvas de placa' + ('   (SIMULACIÓN: SIM = 1)' if SIM else ''))
    print('=' * 70)
    print("En cualquier pregunta, 'q' termina y exporta lo medido hasta ahí.")
    valve = choose_valve()

    used = existing_names(VALVES_DATA_CSV)
    while True:
        name = ask('Título (nombre en el CSV, ej. ECC88-MATSUSHITA): ', valve['type'])
        name = name.replace(',', ' ').strip()
        if name in used:
            print('  "%s" ya está en valves_data.csv: elegí otro nombre.' % name)
            continue
        break
    section = ask('Sección medida (1/2) [1]: ', '1')
    notes = ask('Notas (opcional, ej. número de serie): ', '')

    vas = sorted(set([v for v in VA_POINTS if v <= valve['vamax']] +
                     [v for v in VA_VARIABLE if v <= valve['vamax']]))
    vgs = grid_values(valve)
    print('\nPlan: Va = %s V' % ', '.join(fmt(v) for v in vas))
    print('      Vg = %s V' % ', '.join(fmt(v) for v in vgs))
    print('      Pmax %.2f W, Ia máxima %.0f mA. Se saltean los puntos en corte y los que superarían Pmax.'
          % (valve['pmax'], IA_MAX))
    print('\nAntes de empezar: filamento caliente (2 min o más), S7 cerrado, S10 en APAGADO,')
    print('Keithley en J1/J2, RV2 al máximo negativo y alta tensión aplicada (S2).')

    meter = SimKeithley(valve) if SIM else Keithley()
    print('Keithley: %s' % meter.open())

    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M')
    base = '%s_%s' % (safe_filename(name), stamp)
    raw_path = base + '_raw.csv'
    raw = open(raw_path, 'w', newline='', encoding='utf-8')
    raw.write('# valve=%s;name=%s;section=%s;notes=%s\n' % (valve['type'], name, section, notes.replace(';', ',')))
    rw = csv.writer(raw)
    rw.writerow(['va_nominal', 'va_j13', 'vg', 'ia_mA', 'va_plate', 'pa_W', 'stable'])

    data = []          # (va_nominal, vg, va_plate, ia)
    try:
        for va in vas:
            try:
                measure_va(meter, valve, va, vgs, data, rw, raw)
            except NextVa:
                pass
    except (Quit, KeyboardInterrupt):
        print('\nTerminado por el usuario.')
    except KeithleyTimeout as e:
        print('\nEl Keithley dejó de responder: %s\nSe exporta lo medido hasta ahí.' % e)
    except ValueError as e:
        print('\nLectura inválida: %s\nSe exporta lo medido hasta ahí.' % e)
    except Exception as e:
        if type(e).__module__.startswith('serial') or isinstance(e, OSError):
            print('\nError del puerto %s: %s\nSe exporta lo medido hasta ahí.' % (PORT, e))
        else:
            traceback.print_exc()
            print('\nError inesperado. Se exporta lo medido hasta ahí.')
    finally:
        raw.close()
        print('\nLlevá RV2 al máximo negativo y abrí S2.')
        try:
            meter.close()
        except Exception as e:
            print('No se pudo cerrar el Keithley:', e)
    return valve, name, section, notes, data, base, raw_path


def measure_va(meter, valve, va, vgs, data, rw, raw):
    """Todos los puntos de una tensión de placa, de la Vg más negativa hacia 0 V"""
    print('\n' + '-' * 70)
    print('RV2 al máximo negativo.')
    if va not in VA_POINTS:
        print('S3 en VARIABLE y RV5 hasta que el multímetro en J13/J14 marque unos %s V.' % fmt(va))
    else:
        print('S3 en %s V.' % fmt(va))
    cutoff = -va / valve['mu']
    todo = [g for g in vgs if g >= cutoff * 1.25 - valve['vg_step']]   # una por debajo del corte estimado
    points = []        # (vg, ia) a esta Va
    va_ref = None      # (Va leída en J13/J14, Ia en ese momento)
    for vg in todo:
        pred = predict_ia(points, vg, va, valve['mu'])
        if pred is not None:
            va_est = va if va_ref is None else va_ref[0]
            if pred > IA_MAX:
                print('  Fin de esta Va: en Vg = %s V la Ia estimada (%.1f mA) supera %.0f mA.'
                      % (fmt(vg), pred, IA_MAX))
                return
            if va_est * pred / 1000 > valve['pmax']:
                print('  Fin de esta Va: en Vg = %s V se estiman %.2f W, más que Pmax (%.2f W).'
                      % (fmt(vg), va_est * pred / 1000, valve['pmax']))
                return
        while True:
            variable = va not in VA_POINTS
            if variable:
                setting = 'Va ≈ %s V con S3 en VARIABLE + RV5' % fmt(va)
            else:
                setting = 'Va = %s V con S3' % fmt(va)
            if variable and va_ref is None:
                enter_help = ('    ENTER:  no disponible en el primer punto de VARIABLE: escribí la Va medida\n')
            else:
                enter_help = ('    ENTER:  medir Ia con el Keithley (usa la Va nominal o la última que escribiste)\n')
            prompt = ('\n  Configurar: %s, Vg = %s V con RV2.\n' % (setting, fmt(vg))
                      + '    Número: valor exacto de Va medido en J13/J14 con el multímetro externo, y mide\n'
                      + enter_help
                      + '    s:      saltear este punto (sigue con la próxima Vg, misma Va)\n'
                      + '    n:      saltear los puntos que faltan a esta Va (pasa a la próxima Va)\n'
                      + '    q:      interrumpir la medición (exporta lo medido)\n'
                      + '  > ')
            s = ask(prompt, '')
            va_typed = None
            if s.lower() == 's':
                break
            if s.lower() == 'n':
                raise NextVa()
            if not s and variable and va_ref is None:
                print('    En la posición VARIABLE, escribí la Va que marca el multímetro en J13/J14 '
                      '(por ejemplo %s).' % fmt(va + 0.4, 1))
                continue
            if s:
                try:
                    va_typed = num(s)
                except ValueError:
                    print('    No entendí "%s".' % s)
                    continue
                if abs(va_typed - va) > 0.15 * va + 5:
                    r = ask('    %s V está lejos de los %s V de esta posición. ¿Es correcta? (s/N): '
                            % (fmt(va_typed), fmt(va)), 'n')
                    if not r.lower().startswith('s'):
                        continue
            if SIM:
                meter.va, meter.vg = va, vg
            ia, stable = measure_ia(meter)
            if ia < -0.05:
                print('    Lectura negativa (%.3f mA): ¿están invertidas las puntas en J1/J2?' % ia)
                continue
            ia = 0.0 if ia < IA_ZERO else ia
            if va_typed is not None:
                va_ref = (va_typed, ia)
            elif va_ref is None:
                va_ref = (float(va), ia)     # sin Va escrita: la nominal de esta posición
            va_j13 = va_ref[0] - (ia - va_ref[1]) * R_OUT / 1000
            va_p = plate_voltage(va_j13, ia)
            pa = va_p * ia / 1000
            print('    Ia = %.3f mA   Va placa = %.1f V   Pa = %.2f W (%.0f %% de Pmax)%s'
                  % (ia, va_p, pa, 100 * pa / valve['pmax'], '' if stable else '  (lectura inestable)'))
            rw.writerow([fmt(va), fmt(va_j13, 2), fmt(vg), fmt(ia, 4), fmt(va_p, 2), fmt(pa, 3), int(stable)])
            raw.flush()
            if not stable and ask('    ¿Repetir la medición? (s/N): ', 'n').lower().startswith('s'):
                continue
            data.append((va, vg, va_p, ia))
            points.append((vg, ia))
            if pa > valve['pmax'] or ia > IA_MAX:
                print('  ¡ATENCIÓN! Superó Pmax o la Ia máxima: llevá RV2 al máximo negativo YA.')
                return
            if pa > WARN_FRACTION * valve['pmax']:
                print('  Cerca de Pmax: es el último punto a esta Va.')
                return
            break


# ---------------------------------------------------------------- exportación
def build_curves(data):
    """Agrupa por Vg y deja cada curva creciente en V y mA, como pide loadline_plotter"""
    curves = {}
    for va, vg, va_p, ia in data:
        curves.setdefault(vg, []).append((va_p, ia))
    out = {}
    warnings = []
    for vg, pts in curves.items():
        pts.sort()
        clean = []
        for va_p, ia in pts:
            if ia == 0.0:
                clean = [(va_p, 0.0)]      # de los puntos en corte queda solo el último
                continue
            if clean and (ia <= clean[-1][1] or va_p <= clean[-1][0]):
                warnings.append('Vg %s V: descarto (%.1f V, %.3f mA), no crece' % (fmt(vg), va_p, ia))
                continue
            clean.append((va_p, ia))
        if len(clean) >= 2:
            out[vg] = clean
        else:
            warnings.append('Vg %s V: menos de 2 puntos, no se exporta' % fmt(vg))
    return dict(sorted(out.items(), reverse=True)), warnings


def interp(x, xs, ys):
    for i in range(len(xs) - 1):
        if xs[i] <= x <= xs[i + 1] and xs[i + 1] != xs[i]:
            return ys[i] + (ys[i + 1] - ys[i]) * (x - xs[i]) / (xs[i + 1] - xs[i])
    return None


def parameters(valve, data):
    """gm, ra y mu aproximados por diferencias entre puntos medidos, lo más cerca posible de
    (Va ref, Ia ref). Si a esa Va no se llegó a Ia ref (por Pmax), usa la mayor Ia medida o la Va
    siguiente más cercana"""
    vas = sorted(set(d[0] for d in data))

    def at(va):
        pts = sorted((d[1], d[3], d[2]) for d in data if d[0] == va)   # (vg, ia, va_p)
        return [p[0] for p in pts], [p[1] for p in pts], [p[2] for p in pts]

    for va1 in sorted(vas, key=lambda v: abs(v - valve['va_ref'])):
        lower = [v for v in vas if v < va1]
        if not lower:
            continue
        g1, i1, v1 = at(va1)
        if len(i1) < 2 or max(i1) <= 0:
            continue
        ia_ref = min(valve['ia_ref'], 0.8 * max(i1))
        for k in range(len(i1) - 1):
            if i1[k] <= ia_ref <= i1[k + 1] and i1[k + 1] > i1[k]:
                f = (ia_ref - i1[k]) / (i1[k + 1] - i1[k])
                vg_ref = g1[k] + f * (g1[k + 1] - g1[k])
                gm = (i1[k + 1] - i1[k]) / (g1[k + 1] - g1[k])
                vp1 = v1[k] + f * (v1[k + 1] - v1[k])
                break
        else:
            continue
        # mu a corriente constante: a la Va de abajo, la Vg que da la misma Ia (mu casi no
        # depende de la corriente, así que es más exacto que ra por diferencias)
        g0, i0, v0 = at(lower[-1])
        vg0 = interp(ia_ref, i0, g0)
        vp0 = interp(ia_ref, i0, v0)
        if vg0 is None or vp0 is None or vg0 <= vg_ref:
            continue
        mu = (vp1 - vp0) / (vg0 - vg_ref)
        return {'va': va1, 'ia': ia_ref, 'vg': vg_ref, 'gm': gm, 'ra': mu / gm * 1000, 'mu': mu}
    return None


def nice_ceiling(x, step):
    return int(math.ceil(x / step) * step)


def specs_line(name, valve, mu, ra, xmax, ymax):
    cga, cgaea = valve['cga'], valve['cgaea']
    return '%s, %g, %g, %s, %s, %s, %s, %d, %d' % (
        name, valve['pmax'], valve['vamax'], fmt(mu, 1), fmt(ra, 0),
        fmt(cga, 2) if cga is not None else 'COMPLETAR_Cga',
        fmt(cgaea, 2) if cgaea is not None else 'COMPLETAR_CgAEA', xmax, ymax)


def pmax_line(name, pmax, xmax, ymax):
    """Línea Pmax del plotter, desde donde la corriente es ~1,5 veces la escala hasta xmax"""
    va_start = max(25, nice_ceiling(1000 * pmax / (ymax * 1.5), 25))
    return '%s, Pmax, %s' % (name, ', '.join('%s, %s' % (va, fmt(1000 * pmax / va, 3))
                                            for va in range(va_start, xmax + 1, 25)))


def curve_line(name, vg, pts):
    return '%s, %s, %s' % (name, fmt(vg), ', '.join('%s, %s' % (fmt(va, 1), fmt(ia, 3)) for va, ia in pts))


# ---------------------------------------------------------------- extrapolación
def koren_ia(p, va, vg):
    """Modelo de triodo de Koren. p = (mu, ex, kg1, kp, kvb). Devuelve Ia en mA"""
    import numpy as np
    mu, ex, kg1, kp, kvb = p
    va = np.asarray(va, dtype=float)
    x = kp * (1 / mu + vg / np.sqrt(kvb + va ** 2))
    e1 = va / kp * np.logaddexp(0, x)
    return np.where(e1 > 0, 2000 * np.abs(e1) ** ex / kg1, 0.0)


def fit_koren(valve, data):
    """Ajusta el modelo de Koren a los puntos medidos. Devuelve (parámetros, error rms %, error máx %)"""
    import numpy as np
    from scipy.optimize import least_squares
    va = np.array([d[2] for d in data])
    vg = np.array([d[1] for d in data], dtype=float)
    ia = np.array([d[3] for d in data])
    imax = ia.max()
    floor = 0.05 * imax

    def unpack(x):
        return (math.exp(x[0]), x[1], math.exp(x[2]), math.exp(x[3]), math.exp(x[4]))

    def resid(x):
        return (koren_ia(unpack(x), va, vg) - ia) / (ia + floor)

    best = None
    mu0 = valve['mu']
    k = int(np.argmax(ia))
    for kp0 in (100, 300, 600, 1200):
        for ex0 in (1.3, 1.5):
            e1 = va[k] / kp0 * np.logaddexp(0, kp0 * (1 / mu0 + vg[k] / np.sqrt(300 + va[k] ** 2)))
            kg10 = 2000 * e1 ** ex0 / ia[k]
            x0 = [math.log(mu0), ex0, math.log(kg10), math.log(kp0), math.log(300)]
            lo = [math.log(mu0 / 2), 1.05, math.log(kg10 / 1e3), math.log(5), math.log(1)]
            hi = [math.log(mu0 * 2), 2.5, math.log(kg10 * 1e3), math.log(1e4), math.log(1e5)]
            try:
                r = least_squares(resid, x0, bounds=(lo, hi), x_scale='jac', max_nfev=5000)
            except ValueError:
                continue
            if best is None or r.cost < best.cost:
                best = r
    p = unpack(best.x)
    on = ia > 0.1 * imax
    err = (koren_ia(p, va[on], vg[on]) - ia[on]) / ia[on] * 100
    return p, float(np.sqrt(np.mean(err ** 2))), float(np.max(np.abs(err)))


def bisect(f, a, b, n=60):
    fa = f(a)
    for _ in range(n):
        m = (a + b) / 2
        if (f(m) > 0) == (fa > 0):
            a, fa = m, f(m)
        else:
            b = m
    return (a + b) / 2


def model_parameters(p, va, ia):
    """gm, ra y mu del modelo en (va, ia)"""
    f = lambda v, g: float(koren_ia(p, v, g))
    if f(va, 0) <= ia:
        return None
    vg = bisect(lambda g: f(va, g) - ia, -va / p[0] * 2 - 5, 0)
    gm = (f(va, vg + 0.05) - f(va, vg - 0.05)) / 0.1
    ra = 2 / (f(va + 1, vg) - f(va - 1, vg)) * 1000
    return {'vg': vg, 'gm': gm, 'ra': ra, 'mu': gm * ra / 1000}


def extrapolate(valve, name, curves, data):
    """Valores extrapolados con el modelo (solo fuera de lo medido). Devuelve
    (líneas, filas de puntos con su origen, parámetros del modelo, rms, máx, máximos para el gráfico)"""
    p, rms, emax = fit_koren(valve, data)
    f = lambda v, g: float(koren_ia(p, v, g))
    vamax = valve['vamax']
    cap = valve['pmax'] * EXT_PMAX
    step = valve['vg_step']
    # grillas: las medidas y otras más negativas, hasta el corte a VaMax
    vgs = sorted(set(d[1] for d in data), reverse=True)
    g = vgs[-1] - step
    while f(vamax, g) >= IA_ZERO and g > -100:
        vgs.append(round(g, 3))
        g -= step
    lines, rows = [], []
    for vg in vgs:
        meas = curves.get(vg, [])
        pts = [(va, ia, 'medido') for va, ia in meas]
        # corte: Va donde el modelo da IA_ZERO
        if f(vamax, vg) < IA_ZERO and not meas:
            continue
        va_cut = 0.0 if f(0.5, vg) >= IA_ZERO else bisect(lambda v: f(v, vg) - IA_ZERO, 0.5, vamax * 2)
        if va_cut < 2:
            va_cut = 0.0
        ext = []
        first = meas[0] if meas else None
        if first is None or first[1] > 0:                      # por debajo de lo medido
            top = first[0] if first else vamax
            ext.append((va_cut, 0.0))
            v = (math.floor(va_cut / EXT_STEP_LOW) + 1) * EXT_STEP_LOW
            if v - va_cut < EXT_STEP_LOW / 2:
                v += EXT_STEP_LOW
            while v < top - EXT_STEP_LOW / 2:
                ext.append((v, f(v, vg)))
                v += EXT_STEP_LOW
        start = meas[-1][0] if meas else (ext[-1][0] if ext else va_cut)
        last_p = (meas[-1][0] * meas[-1][1] / 1000) if meas else 0
        if last_p < cap:                                       # por encima, hasta VaMax o Pmax
            prev = start
            v = (math.floor(start / EXT_STEP_HIGH) + 1) * EXT_STEP_HIGH
            if v - start < EXT_STEP_HIGH / 2:
                v += EXT_STEP_HIGH
            while prev < vamax:
                v = min(v, vamax)
                ia = f(v, vg)
                if v * ia / 1000 >= cap:
                    vp = bisect(lambda x: x * f(x, vg) / 1000 - cap, prev, v)
                    if vp > prev + 0.5:
                        ext.append((vp, f(vp, vg)))
                    break
                if v > prev + 0.5 and (v - start >= EXT_STEP_HIGH / 2 or v == vamax):
                    ext.append((v, ia))
                prev = v
                v += EXT_STEP_HIGH
        pts += [(va, ia, 'extrapolado') for va, ia in ext]
        pts.sort(key=lambda t: t[0])
        # creciente en V y mA; ante un conflicto gana el punto medido
        clean = []
        for va, ia, origin in pts:
            if ia == 0.0:
                if clean and clean[-1][1] > 0:
                    continue
                clean = [(va, ia, origin)]
                continue
            if clean and (ia <= clean[-1][1] or va <= clean[-1][0]):
                if origin == 'medido' and clean[-1][2] == 'extrapolado':
                    while clean and (ia <= clean[-1][1] or va <= clean[-1][0]) and clean[-1][2] == 'extrapolado':
                        clean.pop()
                    if clean and (ia <= clean[-1][1] or va <= clean[-1][0]):
                        continue
                else:
                    continue
            clean.append((va, ia, origin))
        if len(clean) < 2:
            continue
        only_ext = [(va, ia) for va, ia, origin in clean if origin == 'extrapolado']
        if only_ext:
            lines.append(curve_line(name, vg, only_ext))
        rows += [(name, vg, va, ia, origin) for va, ia, origin in clean]
    xmax = nice_ceiling(max(r[2] for r in rows) * 1.1, 50)
    ymax = nice_ceiling(max(r[3] for r in rows) * 1.15, 5)
    return lines, rows, p, rms, emax, xmax, ymax


# ---------------------------------------------------------------- exportación
def export(valve, name, section, notes, data, base, raw_path, force_ext=False, date=None, suffix=''):
    """date: fecha de la medición (hoy si es None). suffix: se agrega al nombre del archivo"""
    if not data:
        print('No hay puntos medidos: no se genera nada.')
        if raw_path and os.path.exists(raw_path):
            os.remove(raw_path)     # solo tiene los encabezados
        return
    curves, warnings = build_curves(data)
    for w in warnings:
        print('  ' + w)
    if len(curves) < 2:
        print('Hacen falta al menos 2 curvas para loadline_plotter.%s'
              % (' Las lecturas quedan en %s' % raw_path if raw_path else ''))
        return

    today = date or datetime.date.today().isoformat()
    xmax = nice_ceiling(max(p[0] for c in curves.values() for p in c) * 1.2, 50)
    ymax = nice_ceiling(max(p[1] for c in curves.values() for p in c) * 1.25, 5)
    lines = ['# %s: válvula %s, medida con el probador de válvulas el %s, sección %s%s.'
             % (name, valve['type'], today, section, (' (' + notes + ')') if notes else ''),
             '# %s: Va corregida por R9 (%g ohm) y cátodo (%g ohm); Ia del Keithley sobre R17.'
             % (name, R9, R17 + R_K_EXTRA),
             MARK_MEASURED]
    for vg, pts in curves.items():
        lines.append(curve_line(name, vg, pts))

    par = parameters(valve, data)
    if par:
        print('\nAlrededor de Va %s V e Ia %.1f mA (Vg ≈ %.2f V): gm ≈ %.2f mA/V, ra ≈ %.0f ohm, mu ≈ %.1f'
              % (fmt(par['va']), par['ia'], par['vg'], par['gm'], par['ra'], par['mu']))
        print('(aproximados: salen de diferencias entre puntos de la grilla, no de escalones de 0,1 V)')
        mu, ra = par['mu'], par['ra']
    else:
        print('\nNo alcanzan los puntos para calcular mu y ra en el punto de referencia: '
              'uso los de hoja de datos.')
        mu, ra = valve['mu'], valve['mu'] / valve['gm'] * 1000

    # extrapolación opcional
    n_on = sum(1 for d in data if d[3] > 0)
    if (EXTRAPOLATE or force_ext) and n_on >= EXT_MIN_POINTS:
        if force_ext:
            r = 's'
        else:
            try:
                r = input('\n¿Agregar valores extrapolados con el modelo de Koren? (s/N): ')
            except EOFError:
                r = 'n'
        if r.strip().lower().startswith('s'):
            try:
                e_lines, e_rows, p, rms, emax, e_xmax, e_ymax = extrapolate(valve, name, curves, data)
            except ImportError:
                print('Para extrapolar hacen falta numpy y scipy (pip install numpy scipy).')
                e_lines = None
            if e_lines:
                print('\nModelo de Koren: MU=%.2f EX=%.3f KG1=%.1f KP=%.1f KVB=%.1f' % p)
                print('Error contra lo medido (puntos con más del 10 %% de la Ia máxima): rms %.1f %%, máximo %.1f %%'
                      % (rms, emax))
                if rms > EXT_MAX_RMS:
                    print('ATENCIÓN: el ajuste es pobre. Revisá las lecturas (puntos inestables, Va mal escrita) '
                          'antes de usar los valores extrapolados.')
                lines += ['', MARK_EXTRAPOLATED,
                          '# MU=%.2f EX=%.3f KG1=%.1f KP=%.1f KVB=%.1f; error contra lo medido: rms %.1f %%, máx %.1f %%.'
                          % (tuple(p) + (rms, emax)),
                          '# Llegan hasta VaMax %g V y Pa = %g W.' % (valve['vamax'], valve['pmax'] * EXT_PMAX)]
                lines += e_lines
                xmax, ymax = max(e_xmax, xmax), max(e_ymax, ymax)
                mp = model_parameters(p, valve['va_ref'], valve['ia_ref'])
                if mp:
                    print('Modelo en Va %s V e Ia %s mA (Vg ≈ %.2f V): gm %.2f mA/V, ra %.0f ohm, mu %.1f'
                          % (fmt(valve['va_ref']), fmt(valve['ia_ref']), mp['vg'], mp['gm'], mp['ra'], mp['mu']))
                    mu, ra = mp['mu'], mp['ra']
    elif EXTRAPOLATE and n_on < EXT_MIN_POINTS:
        print('\nPocos puntos medidos (%d) para extrapolar: hacen falta %d.' % (n_on, EXT_MIN_POINTS))

    lines += ['', '# ==== Línea de Pmax (solo para el gráfico)', pmax_line(name, valve['pmax'], xmax, ymax)]
    specs = [specs_line(name, valve, mu, ra, xmax, ymax)]
    data_path = base + suffix + '_valves_data.csv'
    with open(data_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
        f.write('\n# ==== Línea para valves_specs.csv (copiala sin el "# " del principio)\n')
        f.write(''.join('# %s\n' % sp for sp in specs))
    print('\nArchivo: %s' % data_path)
    if raw_path and os.path.exists(raw_path):
        os.remove(raw_path)     # el respaldo de las lecturas ya no hace falta

    # agregar a los archivos del loadline_plotter, si están y el usuario quiere
    missing = valve['cga'] is None or valve['cgaea'] is None
    if missing:
        print('\nFaltan Cga y CgAEA: completalas en las líneas de especificación al final de %s '
              'antes de copiarlas a valves_specs.csv.' % data_path)
    if os.path.exists(VALVES_DATA_CSV) and os.path.exists(VALVES_SPECS_CSV):
        try:
            r = input('\n¿Agregar las curvas a %s%s? (s/N): ' % (
                VALVES_DATA_CSV, '' if missing else ' y las especificaciones a valves_specs.csv'))
        except EOFError:
            r = 'n'
        if r.strip().lower().startswith('s'):
            append_lines(VALVES_DATA_CSV, lines)
            msg = 'Agregadas a %s' % VALVES_DATA_CSV
            if not missing:
                append_lines(VALVES_SPECS_CSV, specs)
                msg += ' y %s' % VALVES_SPECS_CSV
            print(msg + '.')


def append_lines(path, lines):
    """Agrega líneas al final de un archivo con el mismo fin de línea que ya usa (CRLF o LF), y
    agrega antes el salto de línea que falte si la última línea no lo tiene"""
    with open(path, 'rb') as f:
        content = f.read()
    eol = b'\r\n' if b'\r\n' in content else b'\n'
    out = b''
    if content and not content.endswith(b'\n'):
        out += eol
    out += eol.join(l.encode('utf-8') for l in lines) + eol
    with open(path, 'ab') as f:
        f.write(out)


def load_curves(path):
    """Vuelve a armar una medición desde el bloque de valores medidos de un archivo generado antes"""
    name = vtype = date = None
    section, notes = '?', ''
    data = []
    block = None
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            m = re.match(r'# (.+?): válvula (\S+), medida .*?, sección (\S+?)(?: \((.*)\))?\.$', line)
            if m and name is None:
                name, vtype, section, notes = m.group(1), m.group(2), m.group(3), m.group(4) or ''
                d = re.search(r' el (\d{4}-\d{2}-\d{2}), sección', line)
                date = d.group(1) if d else None     # se conserva la fecha de la medición
                continue
            if line.startswith(MARK_MEASURED):
                block = 'medido'
            elif line.startswith('# ===='):
                block = None
            if block != 'medido' or not line or line.startswith('#') or name is None:
                continue
            f_ = [x.strip() for x in line.split(',')]
            if f_[0] != name or f_[1] == 'Pmax':
                continue
            vg = float(f_[1])
            vals = [float(x) for x in f_[2:]]
            for va_p, ia in zip(vals[::2], vals[1::2]):
                near = min(VA_POINTS, key=lambda v: abs(v - va_p))
                va_nom = near if abs(near - va_p) < 10 else round(va_p)
                data.append((va_nom, vg, va_p, ia))
    if name is None or not data:
        print('No encuentro los valores medidos en %s.' % path)
        sys.exit(1)
    return valve_of(vtype), name, section, notes, data, base_of(path, '_valves_data.csv'), date


def valve_of(vtype):
    types = {t[0]: t for t in VALVES}
    if vtype not in types:
        print('La válvula %s no está en VALVES. Elegila:' % vtype)
        valve = choose_valve()
    else:
        keys = ('type', 'pmax', 'vamax', 'mu', 'gm', 'vg_step', 'vg_min', 'va_ref', 'ia_ref', 'cga', 'cgaea')
        valve = dict(zip(keys, types[vtype]))
    return valve


def base_of(path, end):
    return path[:-len(end)] if path.endswith(end) else os.path.splitext(path)[0]


def load_raw(path):
    """Vuelve a armar una medición desde el respaldo NOMBRE_fecha_raw.csv. Si un punto se repitió
    (lectura inestable), queda la última lectura"""
    with open(path, encoding='utf-8') as f:
        first = f.readline().strip()
        info = dict(x.split('=', 1) for x in first.lstrip('# ').split(';') if '=' in x)
        rows = list(csv.DictReader(f))
    if 'valve' not in info or 'name' not in info:
        print('%s no es un respaldo de curve_tracer.py.' % path)
        sys.exit(1)
    points = {}
    for r in rows:
        try:
            va, vg, va_p, ia = num(r['va_nominal']), num(r['vg']), num(r['va_plate']), num(r['ia_mA'])
        except (KeyError, ValueError, AttributeError):
            continue    # línea incompleta: la medición se cortó mientras se escribía
        points[(va, vg)] = (va, vg, va_p, ia)
    data = list(points.values())
    if not data:
        print('No hay lecturas en %s.' % path)
        sys.exit(1)
    m = re.search(r'_(\d{4})(\d{2})(\d{2})-\d{4}_raw\.csv$', path)
    date = '%s-%s-%s' % m.groups() if m else None
    return (valve_of(info['valve']), info['name'], info.get('section', '?'), info.get('notes', ''), data,
            base_of(path, '_raw.csv'), path, date)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--extrapolar':
        valve, name, section, notes, data, base, date = load_curves(sys.argv[2])
        # en un archivo nuevo: el original queda como estaba
        export(valve, name, section, notes, data, base, None, force_ext=True, date=date, suffix='_extrapolado')
        return
    if len(sys.argv) == 3 and sys.argv[1] == '--exportar':
        valve, name, section, notes, data, base, raw_path, date = load_raw(sys.argv[2])
        export(valve, name, section, notes, data, base, raw_path, date=date)
        return
    try:
        result = run()
    except KeithleyTimeout as e:
        print('\nEl Keithley no responde: verificá que esté encendido, en RS-232, 19200 baud y terminador CR.\n%s' % e)
        return
    except Exception as e:
        if not SIM and type(e).__module__.startswith('serial'):
            print('\nError del puerto %s: %s' % (PORT, e))
            return
        raise
    export(*result)


if __name__ == '__main__':
    main()


# CAMBIOS - 2026-12-24
# - Si el Keithley deja de responder, una lectura da overflow o falla el puerto durante la medición,
#   se exporta lo medido hasta ahí. Antes el programa terminaba y los puntos quedaban solo en el _raw.csv.
# - Nuevo: --exportar NOMBRE_fecha_raw.csv arma el archivo desde el respaldo de una medición que se
#   cortó. De un punto repetido queda la última lectura.
# - --extrapolar genera NOMBRE_fecha_extrapolado_valves_data.csv y no toca el original, y conserva la
#   fecha de la medición. Antes pisaba el archivo y ponía la fecha del día.
# - Si se termina sin medir ningún punto, se borra el _raw.csv vacío.
