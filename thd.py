#SOURCE:
#https://download.tek.com/manual/2015-900-01(F-Aug2003)(User).pdf

#to avoid the need of start serial with sudo
#stat /dev/ttyUSB0
#sudo usermod -a -G uucp mongo
#sudo reboot

# Some settings
PORT_LINUX = '/dev/ttyUSB0'
PORT_WINDOWS = 'COM3' # see the number in the Device Manager, Ports (COM & LPT)
SIM = 0 # do not interact with equipment, just sim data
DEBUG = 0 # print debug data on terminal
DISPLAY = 0 # display on or off
DEFAULT_QTY_HARM = 8 # default number of harmonics to measure and plot
DEFAULT_SIGGEN_FREQ = 1000 # in Hz
DEFAULT_SIGGEN_AMP = 0.3 # in Vrms. Low and safe: raise it up to just under clipping (see thd_vs_power.py)
DEFAULT_DUMMY_RESISTANCE = 8 # in ohms
BOTTOM_DB = -100 # bottom of the plot, in dB. It goes lower if a harmonic does not fit
Y_PERCENT = 0 # default of the check "Y in %": 1, the Y axis in %, 0 in dB
Y_LOG = 1 # default of the check "log", only with Y in %: 1, logarithmic, 0 linear
MIN_HARM, MAX_HARM = 2, 64 # harmonics the meter can measure
MAX_HARM_FREQ = 50000 # in Hz. The meter measures the harmonics up to 50 kHz
MIN_FREQ, MAX_FREQ = 10, 20000 # in Hz, range of the generator of the meter
MAX_VIN = 2 # in Vrms. Safety limit for the output of the generator
VPP_PER_VRMS = 2 * 2 ** 0.5 # only for a sine wave
OVERFLOW = 9e37 # the meter sends 9.9e37 when it has no valid value
SIM_INTERVAL = 0.5 # in seconds, time between simulated measurements. Only used on sim.
POLL_TIME = 50 # in ms. How often the window looks for new results
COMMAND_WAIT = 0.05 # in seconds, after each command that has no answer, so the meter does not lose the next one
TIMEOUT_CONNECT = 5 # in seconds, without any answer of the meter
TIMEOUT = 15 # a reading at a low frequency takes some seconds

import numpy as np
import pandas as pd
import serial
from serial.tools import list_ports
import time
import sys
import os
import errno
import queue
import threading
import traceback
from tkinter import *
from tkinter import messagebox, filedialog
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.ticker import NullFormatter

PORT = PORT_WINDOWS if sys.platform == 'win32' else PORT_LINUX
TYPES = ["THD", "THDN", "SINAD"] # the names that the meter uses
COLUMNS = ['harmonic', 'freq', 'db', 'percent', 'vrms', 'type', 'distortion_percent', 'distortion_db',
           'fundamental_freq', 'output_vrms', 'load_ohms', 'power_w', 'generator', 'harmonics']

HELP_TEXT = """\
KEITHLEY 2015 - THD MEASUREMENT
===============================
Measures the distortion of an amplifier again and again, and shows the
level of each harmonic.

CONNECTIONS
-----------
- Generator output of the meter to the input of the amplifier (or an
  external generator, unchecking "use internal SIG-GEN").
- Output of the amplifier, with its load resistor, to the input of the meter.

FIELDS
------
- Measure: THD (harmonics only), THDN (harmonics and noise) or SINAD (in dB,
  the signal over noise and distortion: more is better).
- harmonics: highest harmonic measured, from 2 to 64. The meter measures up
  to 50 kHz: with the internal generator, if the frequency is high they are
  reduced (to 6 at 8 kHz) and a message says so. With an external generator
  they are reduced after the first reading.
- use internal SIG-GEN, frequency and amplitude: the generator of the meter,
  from 10 Hz to 20 kHz and up to 2 Vrms (5.657 Vpp), in Vrms or Vpp as chosen
  to its right. Changing the unit converts the value. Comma or dot.
  0.3 Vrms by default, low and safe. To study the amplifier at its maximum,
  find where it clips with thd_vs_power.py and set the amplitude just under
  it. The generator is on all the time while measuring, so the amplifier
  and the load work at that power.
- calculate power, load resistance: power in the load, from the output
  voltage: Vrms^2 / R.

RESULTS
-------
- frequency: of the fundamental, measured by the meter.
- output: Vrms at the input of the meter, the whole signal (fundamental,
  harmonics and noise).
- THD (or THDN) in % and in dB, of the same reading. SINAD only in dB.
- power: in W, if "calculate power" is checked.

PLOT
----
- A bar for each harmonic, in dB under the fundamental (h1, at 0 dB).
- Move the mouse over a bar to see its frequency, dB, % and Vrms. The Vrms
  (with ~) is approximate: from the output, without the harmonics.
- The harmonics above 50 kHz, or that the meter could not measure, have no
  bar.
- The bottom is -100 dB. It goes lower if a harmonic does not fit.
- "Y in %", at the bottom right: the Y axis in % of the fundamental
  instead of dB.
- "log", next to it, only with "Y in %": logarithmic (100, 10, 1, 0.1 %...),
  where the small harmonics are seen as in dB. Unchecked, linear, from 0
  to a little more than the highest harmonic: the differences between the
  big ones are clearer, the small ones are not seen (-100 dB is 0.001 %),
  and the fundamental, at 100 %, goes out of the top.
  Both can be changed at any moment, also while measuring.

BUTTONS
-------
- START: measures again and again. STOP stops, turns the generator off and
  keeps the last measurement on screen.
- QUIT: exits. While measuring, it first stops and turns the generator off.
- EXPORT: saves the measurement on screen to a CSV file, one line per
  harmonic: harmonic, freq, db, percent and vrms, and in each line the
  results: type, distortion_percent, distortion_db, fundamental_freq,
  output_vrms, load_ohms, power_w, generator and harmonics. A value that the
  meter could not measure is empty.
- IMPORT: shows a measurement saved with EXPORT, to see it again or compare
  it. START replaces it.

MESSAGES
--------
- "The generator could not be turned off": the meter did not confirm it.
  Turn it off on the meter before touching the amplifier.
- "No answer from the meter": nothing arrived in 15 seconds.

CHECKS ON THE BOTTOM RIGHT
--------------------------
- debug: prints on the terminal what is sent to and received from the meter.
- VFD display: turns the display of the meter on or off. It is always
  turned back on when exiting.
- Y in % and log: see PLOT.

SETTINGS
--------
At the top of the program: serial port (PORT_LINUX and PORT_WINDOWS),
default values, BOTTOM_DB, and SIM = 1 to try the program without the
meter, with a simulated amplifier. Then the title shows
SIMULATION in red.
"""


class KeithleyTimeout(Exception):
    """The meter did not answer in time"""

class Stopped(Exception):
    """STOP was clicked during a measurement"""


class mclass:
    def __init__(self,  window):
        self.ser = serial.Serial()
        self.window = window
        self.result = None              # measurement on screen: dict of the results, see measure_once
        self.source = ""                # where it came from: "" for a measurement, the name of an imported file
        self.help_window = None
        self.vin_unit = 'Vrms'

        self.running = False            # measuring
        self.closing = False            # the window was closed while measuring
        self.connected = False
        self.worker = None              # measuring thread, the only one that uses the port while running
        self.stop_event = threading.Event()
        self.abortable = False          # True while STOP can interrupt the communication
        self.results = queue.Queue()    # thread -> window: measurements and messages
        self.cmd_queue = queue.Queue()  # window -> thread: commands to send between measurements
        self.worker_error = None        # (title, message) if the thread ended because of an error
        self.siggen_maybe_on = False    # the generator could not be turned off

        #setup UI
        bg = self.window['bg']
        small = window.winfo_screenheight() < 900
        size = 16 if small else 18
        font = ('Courier New', size)
        self.font = font
        pady = 2 if small else 6

        self.lbl_title = Label(window, text='Keithley 2015 - THD measurement', fg='#1C5AAC', font=('Courier New', 24, 'bold'), background=bg)
        self.lbl_title.pack(ipady=6 if small else 15, expand=False, side=TOP)
        if SIM: # so simulated data is not taken as real
            Label(window, text="SIMULATION", fg='red', font=('Courier New', 24, 'bold'), background=bg).place(in_=self.lbl_title, relx=1, x=20, rely=0.5, anchor='w')

        # footer: buttons on the left, checks on the right. It is packed before the plot, so it is always visible
        footer = Frame(window, background=bg)
        footer.pack(side=BOTTOM, fill=X, padx=10, pady=10)
        # fields and results on the left, and the plot uses the rest
        panel = self.panel = Frame(window, background=bg)
        panel.pack(side=LEFT, fill=Y, padx=(30, 0))
        row = 0
        def label(text, r, column=0, **kw):
            l = Label(panel, text=text, font=font, background=bg, **kw)
            l.grid(row=r, column=column, sticky='w', pady=pady)
            return l

        # TYPE OF MEASUREMENT radio button
        label("Measure", row)
        frame = Frame(panel, background=bg)
        frame.grid(row=row, column=1, columnspan=2, sticky='w')
        self.rad_var = IntVar(value=0)
        self.rads = []
        for i, text in enumerate(TYPES):
            r = Radiobutton(frame, variable=self.rad_var, text=text, value=i, font=font, command=self.change_measurement_type, background=bg)
            r.pack(side=LEFT)
            self.rads.append(r)
        row += 1
        label("harmonics", row)
        self.str_harm_qty = StringVar(value=DEFAULT_QTY_HARM)
        self.etr_harm_qty = Entry(panel, textvariable=self.str_harm_qty, font=font, width=6)
        self.etr_harm_qty.grid(row=row, column=1, sticky='w', padx=8)
        row += 1
        # internal generator
        label("use internal SIG-GEN", row)
        self.chk_SIGGEN_var = IntVar(value=1)
        self.chk_SIGGEN = Checkbutton(panel, variable=self.chk_SIGGEN_var, command=self.internal_SIGGEN_click, background=bg)
        self.chk_SIGGEN.grid(row=row, column=1, sticky='w', padx=4)
        row += 1
        self.lbl_SIGGEN_freq = label("  frequency", row)
        self.str_SIGGEN_freq = StringVar(value=DEFAULT_SIGGEN_FREQ)
        self.etr_SIGGEN_freq = Entry(panel, textvariable=self.str_SIGGEN_freq, font=font, width=6)
        self.etr_SIGGEN_freq.grid(row=row, column=1, sticky='w', padx=8)
        label("Hz", row, 2)
        row += 1
        self.lbl_SIGGEN_amp = label("  amplitude", row)
        self.str_SIGGEN_amp = StringVar(value=DEFAULT_SIGGEN_AMP)
        self.etr_SIGGEN_amp = Entry(panel, textvariable=self.str_SIGGEN_amp, font=font, width=6)
        self.etr_SIGGEN_amp.grid(row=row, column=1, sticky='w', padx=8)
        # unit of the amplitude: the meter works in Vrms, and the entry is converted when the unit changes
        self.str_vin_unit = StringVar(value=self.vin_unit)
        self.opt_vin_unit = OptionMenu(panel, self.str_vin_unit, 'Vrms', 'Vpp', command=self.change_vin_unit)
        self.opt_vin_unit.config(font=font, width=4, background=bg, highlightthickness=0)
        self.opt_vin_unit['menu'].config(font=font)
        self.opt_vin_unit.grid(row=row, column=2, sticky='w')
        row += 1
        # power
        label("calculate power", row)
        self.chk_power_var = IntVar(value=1)
        self.chk_power = Checkbutton(panel, variable=self.chk_power_var, command=self.chk_power_click, background=bg)
        self.chk_power.grid(row=row, column=1, sticky='w', padx=4)
        row += 1
        self.lbl_resistance = label("  load resistance", row)
        self.str_resistance = StringVar(value=DEFAULT_DUMMY_RESISTANCE)
        self.etr_resistance = Entry(panel, textvariable=self.str_resistance, font=font, width=6)
        self.etr_resistance.grid(row=row, column=1, sticky='w', padx=8)
        label("ohms", row, 2)
        row += 1

        # measurement results
        Frame(panel, height=2, background='slategray').grid(row=row, column=0, columnspan=3, sticky='we', pady=(10, 6))
        row += 1
        self.str_results = {}
        self.lbl_results = {}
        for name, text, unit in (('freq', "frequency", "Hz"), ('vrms', "output", "Vrms"), ('perc', "THD", "%"),
                                 ('db', "THD", "dB"), ('power', "power", "W")):
            self.lbl_results[name] = label(text, row)
            self.str_results[name] = StringVar()
            Label(panel, textvariable=self.str_results[name], font=font + ('bold',), foreground='#1C5AAC', background=bg,
                  width=11, anchor='e').grid(row=row, column=1, sticky='e')
            self.lbl_results[name + '_unit'] = label(unit, row, 2)
            row += 1

        # details: state, warnings
        self.str_details = StringVar()
        Label(panel, textvariable=self.str_details, font=('Courier New', size - 2), wraplength=460, justify='left',
              background=bg).grid(row=row, column=0, columnspan=3, sticky='w', pady=(10, 0))

        # harmonic details under the mouse
        self.str_harm_details = StringVar()
        Label(window, textvariable=self.str_harm_details, font=('Courier New', size), justify='left', anchor='w',
              background=bg).pack(side=BOTTOM, fill=X, padx=(20, 10))

        # checks on the right
        fm = Frame(footer, background=bg)
        # VFD display
        self.lbl_display = Label(fm, text="VFD display", font=('Courier New', 12), background=bg)
        self.chk_display_var = IntVar()
        self.chk_display = Checkbutton(fm, variable=self.chk_display_var, onvalue = 1, offvalue = 0, command=self.chk_display_click, background=bg)
        if DISPLAY: self.chk_display.select()
        self.chk_display.pack(side=RIGHT)
        self.lbl_display.pack(side=RIGHT)
        # debug check
        self.lbl_debug = Label(fm, text="debug", font=('Courier New', 12), background=bg)
        self.chk_debug_var = IntVar()
        self.chk_debug = Checkbutton(fm, variable=self.chk_debug_var, onvalue = 1, offvalue = 0, command=self.chk_debug_click, background=bg)
        if DEBUG: self.chk_debug.select()
        self.chk_debug.pack(side=RIGHT)
        self.lbl_debug.pack(side=RIGHT)
        # Y axis in % or in dB, and with %, logarithmic or linear. They only change the plot, so they can be changed at
        # any moment
        self.lbl_log = Label(fm, text="log", font=('Courier New', 12), background=bg)
        self.chk_log_var = IntVar(value=Y_LOG)
        self.chk_log = Checkbutton(fm, variable=self.chk_log_var, onvalue = 1, offvalue = 0, command=self.replot, background=bg)
        self.chk_log.pack(side=RIGHT, padx=(0, 15))
        self.lbl_log.pack(side=RIGHT)
        self.lbl_perc = Label(fm, text="Y in %", font=('Courier New', 12), background=bg)
        self.chk_perc_var = IntVar(value=Y_PERCENT)
        self.chk_perc = Checkbutton(fm, variable=self.chk_perc_var, onvalue = 1, offvalue = 0, command=self.replot, background=bg)
        self.chk_perc.pack(side=RIGHT)
        self.lbl_perc.pack(side=RIGHT)
        fm.pack(side=RIGHT)

        # buttons
        for name, text, command in (('quit', "QUIT", self.quit), ('start', "START", self.change_state),
                                    ('export', "EXPORT", self.export), ('import', "IMPORT", self.import_csv)):
            button = Button(footer, text=text, command=command, font=('Courier New', 18))
            button.pack(side=LEFT, padx=(0, 15))
            setattr(self, 'but_' + name, button)
        self.but_help = Canvas(footer, width=36, height=36, highlightthickness=0, cursor='hand2', background=bg)
        self.but_help.create_oval(2, 2, 34, 34, fill='#1C5AAC', outline='')
        self.but_help.create_text(18, 18, text='?', fill='white', font=('Courier New', 18, 'bold'))
        self.but_help.bind('<Button-1>', self.show_help)
        self.but_help.pack(side=LEFT)

        self.change_measurement_type()
        self.internal_SIGGEN_click()
        self.chk_power_click()
        self.plot()
        self.etr_harm_qty.focus_set()
        #END UI

        if SIM:
            np.random.seed(42) # for data sim

    def show_help(self, event=None):
        if self.help_window and self.help_window.winfo_exists():
            self.help_window.lift()
            return
        self.help_window = Toplevel(self.window)
        self.help_window.title("Help - Keithley 2015 THD measurement")
        self.help_window.transient(self.window)
        txt = Text(self.help_window, font=('Courier New', 12), width=78, height=40, padx=15, pady=15)
        txt.insert('1.0', HELP_TEXT)
        txt.config(state='disabled')
        Button(self.help_window, text="CLOSE", command=self.help_window.destroy, font=('Courier New', 14)).pack(side=BOTTOM, pady=10)
        bar = Scrollbar(self.help_window, command=txt.yview)
        bar.pack(side=RIGHT, fill=Y)
        txt.config(yscrollcommand=bar.set)
        txt.pack(side=LEFT, fill=BOTH, expand=True)

    #### serial port. While measuring, only the thread uses it
    def start_serial(self):
        """Open the port and prepare the meter. Returns True if everything went well"""
        if self.connected: return True
        try:
            self.ser.port=PORT
            self.ser.baudrate=19200
            self.ser.timeout=0.1 # read() adds the real limit, see TIMEOUT
            self.ser.parity=serial.PARITY_NONE
            self.ser.stopbits=serial.STOPBITS_ONE
            self.ser.bytesize=serial.EIGHTBITS
            self.ser.xonxoff=False
            self.ser.open()
            self.send_cmd(self.display_cmd())
            self.send_cmd('*RST')
            self.send_cmd(':INITiate:CONTinuous OFF;:ABORt')
            self.send_cmd('*OPC?', TIMEOUT_CONNECT)
            resp = self.send_cmd('*IDN?', TIMEOUT_CONNECT)
            if DEBUG:
                print('version: {}'.format(repr(resp)))
            self.connected = True
            return True
        except KeithleyTimeout as e:
            title = "No answer from the meter"
            msg = ("Port %s was opened, but the meter does not answer.\n\nCheck that it is on, that RS-232 is "
                   "selected, that it is set to 19200 baud and that its terminator is CR.\n\n%s" % (PORT, e))
        except serial.SerialException as e:
            title = "Serial port error"
            # on Windows pyserial leaves errno empty and only gives the cause in the text
            if e.errno == errno.ENOENT or 'FileNotFoundError' in str(e):
                ports = ', '.join(p.device for p in list_ports.comports()) or 'none'
                msg = ("Port %s does not exist.\n\nCheck that the USB-serial adapter is plugged in, and the "
                       "port set at the top of the program.\n\nPorts found: %s" % (PORT, ports))
            elif 'PermissionError' in str(e) or e.errno == errno.EBUSY:
                msg = "Port %s is being used by another program." % PORT
            elif e.errno == errno.EACCES:
                msg = ("No permission to use %s.\n\nAdd your user to the group that owns the port "
                       "(uucp on Arch, dialout on Debian/Ubuntu) and log in again." % PORT)
            else:
                msg = "Port %s failed. Was the adapter unplugged?\n\n%s" % (PORT, e)
        except: # anything else, such as an unreadable answer because of a wrong baud rate
            title = "Connection error"
            msg = "%s: %s" % sys.exc_info()[:2]
        self.close_serial()
        print("ERROR: %s: %s" % (title, msg))
        messagebox.showerror(title, msg)
        return False

    def close_serial(self):
        """Turn the VFD display back on and close the port"""
        self.connected = False
        if not self.ser.is_open: return
        try:
            self.send_cmd('DISP:ENAB ON')
        except (serial.SerialException, OSError) as e:
            print("Could not turn the display back on:", e)
        finally:
            self.ser.close()

    def display_cmd(self):
        return 'DISP:ENAB ON' if self.chk_display_var.get() else 'DISP:ENAB OFF'

    def chk_display_click(self):
        if SIM or not self.connected: return # if not connected, it is applied when connecting
        if self.running:
            self.cmd_queue.put(self.display_cmd()) # only the thread uses the port while measuring
            return
        try:
            self.send_cmd(self.display_cmd())
        except (serial.SerialException, OSError) as e:
            self.close_serial()
            messagebox.showerror("Serial error", "Connection lost.\n\n%s" % e)

    def chk_debug_click(self):
        global DEBUG
        DEBUG = not DEBUG

    def write(self, s, term = '\r'):
        if DEBUG: print('TX >> ', s)
        self.ser.write(str.encode(s + term))
        self.ser.flush()

    def check_stop(self):
        if self.abortable and self.stop_event.is_set(): raise Stopped()

    def read(self, timeout):
        """Read one answer. The limit is the time without receiving anything, not the total time"""
        buf = bytearray()
        last = time.monotonic()
        while not buf.endswith(b'\r'):
            self.check_stop()
            # up to the end of the answer, or what arrives in 0.1 seconds
            data = self.ser.read_until(b'\r', 256)
            if data:
                buf += data
                last = time.monotonic()
            elif time.monotonic() - last > timeout:
                raise KeithleyTimeout("Nothing received in %s seconds." % timeout)
        s = buf.decode('ascii')
        if DEBUG: print("RX << ", repr(s))
        return s.strip()

    def send_cmd(self, cmd, timeout=TIMEOUT):
        self.check_stop()
        if '?' in cmd: self.ser.reset_input_buffer() # drop any late answer
        self.write(cmd)

        if '?' in cmd: # no wait here: the answer already means that the meter is ready
            response = self.read(timeout)

            if ',' in response:
                response = response.split(',')

            return response
        else:
            time.sleep(COMMAND_WAIT)
            return None

    #### meter commands. Same order as before: the generator first, and then the function of the meter
    def short(self, value):
        """Number without zeros at the end: 0.2, 1000, 21.54"""
        return ('%.4f' % value).rstrip('0').rstrip('.')

    def enable_siggen(self, p):
        if DEBUG: print("Setting up internal SIGGEN")
        self.send_cmd(':OUTP:FREQ ' + self.short(p['freq'])) #;set frequency in Hz
        self.send_cmd(':OUTP:IMP HIZ') #;set high impedance source
        self.send_cmd(':OUTP:AMPL ' + self.short(p['amplitude'])) #;set amplitude in Vrms
        self.send_cmd(':OUTP:CHAN2 ISINE') #;select inverted sine
        self.send_cmd(':OUTP ON') #;turn on source

    def setup_thd_measurement(self, p, harm):
        if DEBUG: print("setup THD measurement")
        self.send_cmd(':SENS:FUNC \'DIST\'')
        self.send_cmd(':SENS:DIST:TYPE ' + p['type'])
        self.send_cmd(':SENS:DIST:HARM %02d' % harm)
        self.send_cmd(':UNIT:DIST PERC')
        self.send_cmd(':SENS:DIST:SFIL NONE')
        self.send_cmd(':SENS:DIST:RANG:AUTO ON')
        self.send_cmd(':SENS:DIST:FREQ:AUTO ON')

    def number(self, text):
        """Value of an answer. The meter sends 9.9e37 when it has no valid value: None"""
        value = float(text)
        return None if abs(value) >= OVERFLOW else value

    def measure_once(self, p, harm):
        """One reading in dB, and of that same reading: amplitude, frequency and each harmonic. The % is
        calculated from the dB, so both are of the same reading"""
        self.send_cmd(':UNIT:DIST DB')
        dist_db = self.number(self.send_cmd(':READ?'))
        rms = self.number(self.send_cmd(':SENS:DIST:RMS?')) # the whole signal
        freq = self.number(self.send_cmd(':SENS:DIST:FREQ:SET?'))
        harmonics = []
        for h in range(2, harm + 1):
            if freq and h * freq > MAX_HARM_FREQ * 1.01: # it was reduced, see measure_loop
                harmonics.append((h, None))
                continue
            harmonics.append((h, self.number(self.send_cmd(':SENS:DIST:HARM:MAGN? %02d,%02d' % (h, h)))))
        return self.result_of(p, dist_db, rms, freq, harmonics)

    def result_of(self, p, dist_db, rms, freq, harmonics):
        """Everything that is shown and exported"""
        sinad = p['type'] == 'SINAD'
        perc = None if sinad or dist_db is None else 100 * 10 ** (dist_db / 20)
        # fundamental, approximately: the whole signal without the harmonics (noise is not counted)
        ratio = sum(10 ** (db / 10) for h, db in harmonics if db is not None)
        fundamental = rms / (1 + ratio) ** 0.5 if rms is not None else None
        return {'type': p['type'], 'db': dist_db, 'perc': perc, 'rms': rms, 'freq': freq, 'harmonics': harmonics,
                'fundamental': fundamental, 'load': p['load'],
                'power': rms ** 2 / p['load'] if p['load'] and rms is not None else None,
                'generator': ('internal, %s Hz, %s Vrms' % (self.short(p['freq']), self.short(p['amplitude']))
                              if p['siggen'] else 'external'),
                'harm': p['harm']}

    def sim_measure(self, p, harm):
        """Simulated amplifier: gain of 8, harmonics that change a little from one reading to the next"""
        if self.stop_event.wait(SIM_INTERVAL): raise Stopped()
        freq = p['freq'] if p['siggen'] else 1000.0
        levels = [-55, -62, -78, -85, -88, -95, -97, -102]
        harmonics = []
        for h in range(2, harm + 1):
            if h * freq > MAX_HARM_FREQ * 1.01:
                harmonics.append((h, None))
            else:
                harmonics.append((h, levels[h - 2] + np.random.uniform(-2, 2) if h - 2 < len(levels) else -105 + np.random.uniform(-2, 2)))
        ratio = sum(10 ** (db / 10) for h, db in harmonics if db is not None)
        noise = 10 ** (-80 / 10)
        dist = ratio + (noise if p['type'] != 'THD' else 0)
        dist_db = 10 * np.log10(dist)
        if p['type'] == 'SINAD': dist_db = -10 * np.log10(dist / (1 + dist))
        rms = (p['amplitude'] if p['siggen'] else 0.3) * 8 * np.random.uniform(0.999, 1.001)
        return self.result_of(p, dist_db, rms, freq * np.random.uniform(0.9999, 1.0001), harmonics)

    #### window
    def number_of(self, text):
        return float(text.replace(',', '.'))

    def change_vin_unit(self, unit=None):
        """Convert the entry, so the real amplitude does not change with the unit"""
        unit = self.str_vin_unit.get()
        if unit == self.vin_unit: return
        try:
            value = self.number_of(self.str_SIGGEN_amp.get())
            value = value * VPP_PER_VRMS if unit == 'Vpp' else value / VPP_PER_VRMS
            self.str_SIGGEN_amp.set('%g' % round(value, 3))
        except ValueError:
            pass # not a number: START will report it
        self.vin_unit = unit

    def vin_vrms(self, text):
        """Amplitude of the entry in Vrms. Raises ValueError if it is not valid"""
        value = self.number_of(text)
        if self.vin_unit == 'Vpp': value /= VPP_PER_VRMS
        value = round(value, 3)
        if not 0 < value <= MAX_VIN: raise ValueError("out of limits")
        return value

    def read_params(self):
        """Check and collect what the measurement needs, because the thread must not touch the window.
        Returns None if something is not valid, before sending anything to the meter"""
        p = {'type': TYPES[self.rad_var.get()], 'siggen': self.chk_SIGGEN_var.get() == 1,
             'power': self.chk_power_var.get() == 1, 'freq': None, 'amplitude': None, 'load': None}
        fields = [('harm', "Harmonics", self.etr_harm_qty, int, lambda v: MIN_HARM <= v <= MAX_HARM,
                   "a whole number between %d and %d" % (MIN_HARM, MAX_HARM))]
        if p['siggen']:
            fields += [('freq', "SIG-GEN frequency", self.etr_SIGGEN_freq, self.number_of, lambda v: MIN_FREQ <= v <= MAX_FREQ,
                        "a number between %d and %d Hz" % (MIN_FREQ, MAX_FREQ)),
                       ('amplitude', "SIG-GEN amplitude", self.etr_SIGGEN_amp, self.vin_vrms, lambda v: True,
                        "a number greater than 0, up to %g Vrms (%.3f Vpp)" % (MAX_VIN, MAX_VIN * VPP_PER_VRMS))]
        if p['power']:
            fields.append(('load', "Load resistance", self.etr_resistance, self.number_of, lambda v: 0.1 <= v <= 10000,
                           "a number between 0.1 and 10000 ohms"))
        for name, title, entry, convert, valid, text in fields:
            try:
                p[name] = convert(entry.get().strip())
                if not valid(p[name]): raise ValueError("out of limits")
            except ValueError:
                messagebox.showerror(title, "%s must be %s." % (title, text))
                entry.focus_set()
                return None
        if p['siggen']: p['freq'] = round(p['freq'], 2)
        return p

    def allowed_harm(self, harm, freq):
        """Harmonics up to MAX_HARM_FREQ, at least 2"""
        return max(MIN_HARM, min(harm, int(MAX_HARM_FREQ * 1.01 // freq))) if freq else harm

    def chk_power_click(self):
        state = 'normal' if self.chk_power_var.get() and not self.running else 'disabled'
        self.etr_resistance.config(state = state)
        self.lbl_resistance.config(foreground = 'black' if self.chk_power_var.get() else 'gray')

    def internal_SIGGEN_click(self):
        on = self.chk_SIGGEN_var.get() == 1
        state = 'normal' if on and not self.running else 'disabled'
        for c in (self.etr_SIGGEN_freq, self.etr_SIGGEN_amp, self.opt_vin_unit): c.config(state = state)
        for c in (self.lbl_SIGGEN_freq, self.lbl_SIGGEN_amp): c.config(foreground = 'black' if on else 'gray')

    def change_measurement_type(self):
        name = TYPES[self.rad_var.get()]
        self.lbl_results['perc'].config(text=name)
        self.lbl_results['db'].config(text=name)

    def set_controls(self, enabled):
        state = 'normal' if enabled else 'disabled'
        for c in [self.etr_harm_qty, self.chk_SIGGEN, self.chk_power, self.but_export, self.but_import] + self.rads:
            c.config(state = state)
        self.internal_SIGGEN_click()
        self.chk_power_click()

    def quit(self):
        """QUIT button and window X"""
        if self.running:
            self.closing = True # finish() closes the window when the generator is off
            self.stop()
        else:
            self.close()

    def close(self):
        self.close_serial()
        self.window.destroy()

    def change_state(self):
        if self.running: self.stop()
        else: self.start()

    def stop(self):
        self.stop_event.set()
        # START is not available until the thread ends, so there is never more than one
        self.but_start.config(state = 'disabled')
        self.str_details.set("stopping...")

    def start(self):
        p = self.read_params()
        if p is None: return
        if not SIM and not self.start_serial(): return
        self.running = True
        self.but_start['text'] = "STOP "
        self.set_controls(False)
        self.worker_error = None
        self.siggen_maybe_on = False
        self.results = queue.Queue()
        self.cmd_queue = queue.Queue()
        self.stop_event.clear()
        self.str_details.set("measuring...")
        self.worker = threading.Thread(target=self.measure_loop, args=(p,), daemon=True)
        self.worker.start()
        self.poll()

    def poll(self):
        """Runs every POLL_TIME ms while measuring. Only shows the last measurement"""
        finished = not self.worker.is_alive() # check before emptying the queue, so nothing is lost
        last = None
        while not self.results.empty():
            kind, value = self.results.get()
            if kind == 'result': last = value
            elif not self.stop_event.is_set(): self.str_details.set(value)
        if last:
            try:
                self.source = ""
                self.show(last)
            except Exception:
                traceback.print_exc() # an error when drawing must not prevent STOP and QUIT from working
        if finished: self.finish()
        else: self.window.after(POLL_TIME, self.poll)

    def finish(self):
        """The thread has ended: STOP, window closed or an error"""
        self.running = False
        self.but_start.config(text = "START", state = 'normal')
        self.set_controls(True)
        self.str_details.set("ERROR" if self.worker_error else "STOPPED")
        if DEBUG: print("DONE")
        if self.worker_error or self.siggen_maybe_on:
            self.close_serial() # next START connects again
        elif not self.closing:
            self.chk_display_click() # in case VFD display was changed while stopping
        if self.siggen_maybe_on:
            messagebox.showwarning("SIG-GEN", "The generator could not be turned off and may still be ON.\n\n"
                                   "Turn it off on the meter before touching the amplifier.")
        if self.worker_error and not self.closing:
            messagebox.showerror(*self.worker_error)
        if self.closing: self.close()

    #### measuring thread. It must never touch the window
    def measure_loop(self, p):
        try:
            self.abortable = True
            harm = self.allowed_harm(p['harm'], p['freq'])
            if harm < p['harm']:
                self.results.put(('text', "measuring... At %s Hz only %d harmonics (up to 50 kHz)." % (self.short(p['freq']), harm)))
            if not SIM:
                if p['siggen']: self.enable_siggen(p)
                self.setup_thd_measurement(p, harm)
            while not self.stop_event.is_set():
                while not self.cmd_queue.empty(): self.send_cmd(self.cmd_queue.get())
                result = self.sim_measure(p, harm) if SIM else self.measure_once(p, harm)
                # with an external generator the frequency is known after the first reading
                allowed = self.allowed_harm(p['harm'], result['freq'])
                if allowed != harm:
                    harm = allowed
                    if not SIM: self.send_cmd(':SENS:DIST:HARM %02d' % harm)
                    self.results.put(('text', "measuring... At %.0f Hz only %d harmonics (up to 50 kHz)." % (result['freq'], harm)))
                    continue # the reading used the old number of harmonics
                self.results.put(('result', result))
        except Stopped:
            pass
        except KeithleyTimeout as e:
            self.worker_error = ("No answer from the meter", "The meter stopped answering.\n\n%s" % e)
        except (serial.SerialException, OSError) as e:
            self.worker_error = ("Serial port error", "Connection lost. Was the adapter unplugged?\n\n%s" % e)
        except (ValueError, TypeError) as e:
            self.worker_error = ("Invalid answer", "The meter sent something unexpected.\n\n%s" % e)
        except:
            self.worker_error = ("Unexpected error", "%s: %s" % sys.exc_info()[:2])
            traceback.print_exc()
        finally:
            self.abortable = False
            if not SIM: self.release_meter()

    def release_meter(self):
        """Interrupt whatever the meter is doing and turn the generator off"""
        if DEBUG: print("Turning off SIGGEN")
        try:
            self.ser.write(b'\x18') # ^X: clears any pending operation and output (user's manual, RS-232)
            self.ser.flush()
            limit = time.monotonic() + TIMEOUT
            while self.ser.read(256) and time.monotonic() < limit: pass # wait until it stops sending
            self.send_cmd(':ABOR')
            for i in range(2): self.send_cmd(':OUTP OFF') #;turn off source. Twice, in case one is lost
            self.send_cmd('*OPC?', TIMEOUT_CONNECT) # an answer means that the previous commands were processed
        except (KeithleyTimeout, serial.SerialException, OSError, ValueError):
            self.siggen_maybe_on = True
            return
        if self.worker_error: self.add_meter_errors()

    def add_meter_errors(self):
        """After a problem, ask the meter for its errors and add them to the message. Never stops the program"""
        errors = []
        try:
            for i in range(10):
                answer = self.send_cmd(':SYST:ERR?', TIMEOUT_CONNECT)
                text = ','.join(answer) if isinstance(answer, list) else str(answer)
                if text.lstrip('+').startswith('0'): break # no more errors
                errors.append(text)
        except (KeithleyTimeout, serial.SerialException, OSError):
            errors.append("(could not read them)")
        print("Errors of the meter:", errors or "none")
        title, message = self.worker_error
        self.worker_error = (title, message + "\n\nErrors of the meter: " + ('; '.join(errors) or 'none'))

    #### results
    def text(self, value, form):
        return "-" if value is None else format(value, form)

    def show(self, r):
        """Show a measurement: numbers on the left and the plot"""
        self.result = r
        self.rad_var.set(TYPES.index(r['type'])) if r['type'] in TYPES else None
        self.change_measurement_type()
        sinad = r['type'] == 'SINAD'
        self.str_results['freq'].set(self.text(r['freq'], '.3f'))
        self.str_results['vrms'].set(self.text(r['rms'], '.4f'))
        self.str_results['perc'].set("" if sinad else self.text(r['perc'], '.4f'))
        self.str_results['db'].set(self.text(r['db'], '.2f'))
        self.str_results['power'].set(self.text(r['power'], '.3f'))
        for name in ('perc', 'perc_unit'): self.lbl_results[name].config(foreground = bg_gray(sinad))
        self.replot()

    def plot(self):
        """Create the figure. It is done only once"""
        self.fig = Figure(figsize=(6, 4), layout='constrained') # it grows with the window
        # on Windows the color is a system name (SystemButtonFace) that matplotlib does not know
        self.fig.set_facecolor([c / 65535 for c in self.window.winfo_rgb(self.window['bg'])])
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.window)
        self.canvas.mpl_connect('motion_notify_event', self.print_harm_details) # only once
        self.canvas.get_tk_widget().pack(side=TOP, fill=BOTH, expand=True)
        self.replot()

    def replot(self):
        ax = self.ax
        ax.clear()
        r = self.result
        harm = r['harm'] if r else int(DEFAULT_QTY_HARM)
        names = ['h%d' % h for h in range(1, harm + 1)]
        values = [0.0] + [None] * (harm - 1)
        if r:
            for h, db in r['harmonics']:
                if h <= harm: values[h - 1] = db
        measured = [v for v in values if v is not None]
        bottom = BOTTOM_DB if min(measured) >= BOTTOM_DB + 5 else 10 * np.floor((min(measured) - 5) / 10)
        percent = self.chk_perc_var.get() == 1
        log = percent and self.chk_log_var.get() == 1
        self.chk_log.config(state = 'normal' if percent else 'disabled') # log is only for %
        self.lbl_log.config(foreground = 'black' if percent else 'gray')
        if percent:
            # the same plot in % of the fundamental
            perc = lambda db: 100 * 10 ** (db / 20)
            values = [perc(v) if v is not None else None for v in values]
            if log: # the small harmonics are seen as in dB
                bottom, top = perc(bottom), 100
            else: # from 0 to the highest harmonic: the fundamental, at 100 %, goes out of the top
                highest = max([v for v in values[1:] if v is not None] + [0.001])
                top = next(s * 10 ** e for e in range(-4, 3) for s in (1, 2, 5) if s * 10 ** e >= highest * 1.15)
                bottom = 0
            ax.set_yscale('log' if log else 'linear')
        else:
            top = 0
            ax.set_yscale('linear')
        heights = [(v - bottom) if v is not None else 0 for v in values]
        ax.bar(range(harm), heights, bottom=bottom, color='darkorange', align='center', width=.65, alpha=0.8 if r else 0)
        ax.set_facecolor('xkcd:black')
        ax.set_xlim(-0.5, harm - 0.5)
        ax.set_ylim(bottom, top)
        step = int(np.ceil(harm / 16)) # up to 16 names, so they do not overlap
        ax.set_xticks(range(0, harm, step), names[::step])
        if log:
            ticks = [10.0 ** e for e in range(int(np.floor(np.log10(bottom) + 1e-9)), 3)]
            ax.set_yticks(ticks, ['%g' % t for t in ticks])
            ax.yaxis.set_minor_formatter(NullFormatter())
        elif percent:
            ticks = np.linspace(0, top, 11)
            ax.set_yticks(ticks, ['%g' % round(t, 6) for t in ticks])
            if r: ax.text(0, top * 0.96, "100 %", color='black', ha='center', va='top', fontsize=11) # on the cut bar
        else:
            ax.set_yticks(range(int(bottom), 1, 10))
        ax.tick_params(labeltop=False, labelright=True, labelsize=12 if harm > 20 else 14)
        for i, v in enumerate(values):
            if v is None and r: # not measured: above 50 kHz, or an overflow
                ax.text(i, bottom * 1.3 if log else top * 0.02 if percent else bottom + 2, "n/a", color='gray', ha='center', fontsize=10)
        ax.set_ylabel('% of the fundamental' if percent else 'dB under the fundamental', fontsize=18, loc='center')
        ax.set_xlabel('harmonics' + (" - " + self.source if self.source else ""), fontsize=18, loc='center')
        ax.grid(color='slategray', linestyle='--', linewidth=0.5, axis='y')
        self.canvas.draw_idle()

    def print_harm_details(self, event):
        """Hover over a bar: its frequency, dB, % and Vrms"""
        r = self.result
        if not r or event.inaxes is not self.ax or event.xdata is None:
            return
        i = int(np.floor(event.xdata + 0.5))
        if not 0 <= i < r['harm']: return
        h = i + 1
        freq = r['freq'] * h if r['freq'] else None
        if h == 1:
            text = "h1  %s Hz  fundamental ~%s Vrms" % (self.text(freq, '.2f'), self.text(r['fundamental'], '.4f'))
        else:
            db = dict(r['harmonics']).get(h)
            if db is None:
                text = "h%d  %s Hz   not measured (above 50 kHz, or out of range)" % (h, self.text(freq, '.2f'))
            else:
                perc = 100 * 10 ** (db / 20)
                vrms = perc / 100 * r['fundamental'] if r['fundamental'] else None
                text = "h%d  %s Hz  %.2f dB  %.4f %%  ~%s Vrms" % (h, self.text(freq, '.2f'), db, perc, self.text(vrms, '.6f'))
        self.str_harm_details.set(text)

    #### export and import
    def export(self):
        if not self.result:
            messagebox.showerror("Export error", "No data to export")
            return
        # it asks before overwriting an existing file
        name = filedialog.asksaveasfilename(parent=self.window, title="Export", initialfile='thd.csv',
                                            defaultextension='.csv', filetypes=[("CSV file", "*.csv")])
        if not name: return # cancelled
        r = self.result
        rows = []
        f = lambda v, form: '' if v is None else format(v, form)
        for h in range(1, r['harm'] + 1):
            db = 0.0 if h == 1 else dict(r['harmonics']).get(h)
            perc = None if db is None else 100 * 10 ** (db / 20)
            vrms = r['fundamental'] if h == 1 else (perc / 100 * r['fundamental'] if perc is not None and r['fundamental'] else None)
            rows.append([h, f(r['freq'] * h if r['freq'] else None, '.3f'), f(db, '.3f'), f(perc, '.6f'), f(vrms, '.6f'),
                         r['type'], f(r['perc'], '.6f'), f(r['db'], '.3f'), f(r['freq'], '.4f'), f(r['rms'], '.6f'),
                         f(r['load'], 'g'), f(r['power'], '.4f'), r['generator'], r['harm']])
        try:
            pd.DataFrame(rows, columns=COLUMNS).to_csv(name, index=False)
        except OSError as e:
            messagebox.showerror("Export error", "Could not write the file. Is it open in another program?\n\n%s" % e)
        else:
            messagebox.showinfo("Export", "Export completed - %s" % name)

    def import_csv(self):
        name = filedialog.askopenfilename(parent=self.window, title="Import",
                                          filetypes=[("CSV file", "*.csv"), ("All files", "*")])
        if not name: return # cancelled
        try:
            result = self.read_csv(name)
        except (OSError, UnicodeDecodeError, ValueError, KeyError, pd.errors.ParserError, pd.errors.EmptyDataError) as e:
            messagebox.showerror("Import error", "Could not import %s\n\n%s" % (name, e))
            return
        self.source = os.path.basename(name)
        self.str_harm_details.set("") # it was of the measurement before
        self.show(result)
        self.str_details.set("Imported %s" % self.source)

    def read_csv(self, name):
        """Measurement of a file of EXPORT. ValueError if it is not valid"""
        table = pd.read_csv(name, dtype=str, keep_default_na=False)
        missing = [c for c in COLUMNS if c not in table.columns]
        if missing: raise ValueError("It is not a file of EXPORT. Missing columns: " + ', '.join(missing))
        if not len(table): raise ValueError("The file is empty.")
        def value(row, column):
            text = table.at[row, column].strip()
            if text == '': return None
            try:
                v = float(text)
            except ValueError:
                raise ValueError("Line %d: the column %s is not a number: '%s'" % (row + 2, column, text)) # line 1 has the names
            if not np.isfinite(v): raise ValueError("Line %d: the column %s is not a number: '%s'" % (row + 2, column, text))
            return v
        first = 0
        harmonics = []
        for row in range(len(table)):
            h = value(row, 'harmonic')
            if h is None or h != int(h) or not 1 <= h <= MAX_HARM: raise ValueError("Line %d: invalid harmonic" % (row + 2))
            if h >= 2: harmonics.append((int(h), value(row, 'db')))
        kind = table.at[first, 'type'].strip()
        if kind not in TYPES: raise ValueError("Unknown type of measurement: '%s'" % kind)
        rms, load = value(first, 'output_vrms'), value(first, 'load_ohms')
        dist_db = value(first, 'distortion_db')
        ratio = sum(10 ** (db / 10) for h, db in harmonics if db is not None)
        return {'type': kind, 'db': dist_db, 'perc': value(first, 'distortion_percent'), 'rms': rms,
                'freq': value(first, 'fundamental_freq'), 'harmonics': harmonics,
                'fundamental': rms / (1 + ratio) ** 0.5 if rms is not None else None, 'load': load,
                'power': value(first, 'power_w'), 'generator': table.at[first, 'generator'],
                'harm': max([h for h, db in harmonics] + [1])}


def bg_gray(gray):
    return 'gray' if gray else 'black'


window = Tk()
# size used when the window is restored, or if it can not be maximized
window.geometry('%dx%d' % (min(1800, window.winfo_screenwidth()), min(1000, window.winfo_screenheight() - 80)))
try:
    if sys.platform.startswith('linux'): window.attributes('-zoomed', True)
    else: window.state('zoomed')
except TclError:
    pass # this desktop can not maximize it
start = mclass(window)
window.protocol("WM_DELETE_WINDOW", start.quit) # closing with the X does the same as QUIT
window.mainloop()


# CHANGES - 2026-12-24
# Errors that were fixed:
# - QUIT and the X turn the generator off and close. Before, QUIT closed the port first, so turning the generator off
#   failed and it stayed ON, and it opened another window. The X did not turn it off either.
# - If the meter does not answer for TIMEOUT seconds, the measurement stops with a message. Before, it waited forever,
#   using all the CPU, and the window did not even appear with the meter off.
# - Only the measuring thread uses the port and it never touches the window: it sends the results to it. Before, the
#   thread changed the window and the plot (Tkinter does not allow it), and STOP and VFD display used the port at the
#   same time as the thread, mixing the answers.
# - STOP sends ^X, :ABOR and :OUTP OFF twice, and checks that the meter answers. If it can not, a message says so.
# - The fields are checked before measuring. Before, letters in Harm. Qty left the generator ON, a comma in the
#   amplitude was sent as is, and a load of 8.2 or 0 ohms crashed.
# - % and dB are of the same reading: one :READ? in dB, and the % is calculated from it. Before, there was a second
#   reading for the dB, so both did not match, and each cycle took twice as long.
# - The power is of the same reading. Before, it was of the previous one, and the first one was always 0 W. It is in W
#   (before "Wrms").
# - "output" is the whole signal, as the meter gives it with :SENS:DIST:RMS? (before it was called fundamental). The
#   fundamental, approximately, is shown with the mouse over h1.
# - Harmonics only up to 50 kHz: with the internal generator they are reduced from the start, and with an external
#   one after the first reading, with a message. The others show "n/a". An overflow of the meter (9.9e37) shows "-".
# - New layout, as the other programs: fields and results on the left, buttons at the bottom, and the plot uses the
#   rest of the window, which starts maximized. Before, everything was at fixed positions for 1920x1080, and on
#   1366x768 the buttons were out of the screen. Ports for Linux and Windows.
# - The mouse handler is connected once. Before, one more was added on each update, and the mouse got slower.
#   Hovering at the edges of the plot no longer gives an error.
# - SIM = 1 simulates an amplifier that changes a little on each reading.
# - The bottom of the plot goes lower than -100 dB if a harmonic does not fit.
# New:
# - Default amplitude 0.3 Vrms, low and safe. In Vrms or Vpp.
# - EXPORT and IMPORT of the measurement on screen, to a CSV file.
# - Help window ("?").

# CHANGES - 2026-12-24 (Y in %)
# - Check "Y in %": the Y axis in % of the fundamental instead of dB. Default in Y_PERCENT.
# - Check "log", only with "Y in %": logarithmic or linear. In linear, from 0 to a little more than the highest
#   harmonic, and the fundamental goes out of the top. Default in Y_LOG.
#
# CHANGES - 2026-12-24 (simulation)
# - With SIM = 1, "SIMULATION" in red to the right of the title, so simulated data is not taken as real.
