#SOURCE:
#https://download.tek.com/manual/2015-900-01(F-Aug2003)(User).pdf

# some config
PORT_LINUX = '/dev/ttyUSB0'
PORT_WINDOWS = 'COM3' # see the number in the Device Manager, Ports (COM & LPT)
SIM = 1
DEBUG = 0
DISPLAY = 0 # display on or off
DEFAULT_POINTS_PER_DECADE = 10 # points in each decade: 10-100 Hz, 100 Hz-1 kHz, 1-10 kHz. 3 gives 21.5, 46.4 and 100 Hz
DEFAULT_INPUT_SIGNAL_AMPLITUDE = 0.3 # default amplitude for input signal in Vrms
DEFAULT_MIN_FREQ = 20 # in Hz, first and last frequencies of the sweep
DEFAULT_MAX_FREQ = 20000
DEFAULT_REF_FREQ = 1000 # in Hz, frequency of 0 dB when the reference is a frequency
DEFAULT_MAXY = 3 # max value in Y axis, in dB
DEFAULT_MINY = -12 # min value in Y axis, in dB
MIN_FREQ = 10 # in Hz, the range of the generator of the meter
MAX_FREQ = 20000
MAX_POINTS_PER_DECADE = 50
MAX_CURVES = 6 # curves that can be drawn together. Each one needs a color in colors and colors_det
MAX_VIN = 2 # in Vrms. Safety limit for the output of the generator
VPP_PER_VRMS = 2 * 2 ** 0.5 # only for a sine wave
MAX_LABEL = 30 # characters of the label of a curve
OVERFLOW = 9e37 # the meter sends 9.9e37 when it has no valid value
SETTLE_TIME = 0.3 # in seconds, between changing the frequency and measuring, so the amplifier can settle
SIM_INTERVAL = 0.1 # in seconds, time between simulated measurements. Only used on sim.
POLL_TIME = 50 # in ms. How often the window looks for new results
COMMAND_WAIT = 0.05 # in seconds, after each command that has no answer, so the meter does not lose the next one
TIMEOUT_CONNECT = 5 # in seconds, without any answer of the meter
TIMEOUT = 15 # a reading with the 3 Hz bandwidth (below 30 Hz) takes some seconds

import numpy as np
import pandas as pd
import serial
from serial.tools import list_ports
import time
import sys
import errno
import queue
import threading
import traceback
from tkinter import *
from tkinter import ttk
from tkinter import messagebox, filedialog
from matplotlib.figure import Figure
from matplotlib.ticker import AutoMinorLocator, NullFormatter
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

PORT = PORT_WINDOWS if sys.platform == 'win32' else PORT_LINUX
COLUMNS = ['id', 'freq', 'vout', 'db', 'amplitude', 'reference', 'label']
REF_FREQ, REF_INPUT = "frequency", "input signal" # the two kinds of 0 dB reference

HELP_TEXT = """\
KEITHLEY 2015 - FREQUENCY RESPONSE
==================================
Measures the response of an amplifier from 20 Hz to 20 kHz (or the range
chosen), with the generator of the meter, in dB.

CONNECTIONS
-----------
- Generator output of the meter to the input of the amplifier.
- Output of the amplifier, with its load resistor, to the input of the meter.

FIELDS
------
- input signal amplitude: in Vrms or Vpp, as chosen to its right, up to
  2 Vrms (5.657 Vpp). Changing the unit converts the value, so the real
  amplitude is the same. Comma or dot. Measure well under clipping: 0.3
  Vrms (the default) gives about 1 W in an amplifier with a gain of 8. A
  sweep near clipping shows the power bandwidth: how much the response
  falls, mostly in the bass, when the output transformer saturates.
- min frequency, max frequency: range of the sweep, from 10 Hz to 20 kHz
  (the generator of the meter). Both ends are always measured.
- points per decade: frequencies measured in each decade (10-100 Hz,
  100 Hz-1 kHz, 1-10 kHz, 10-100 kHz), always at the same places. With 3:
  21.5, 46.4, 100, 215, 464, 1000 Hz... With 10 (the default) each one is
  1.26 times the previous one.
- 0 dB reference:
  - frequency: 0 dB is the output at the frequency of the field (1000 Hz
    by default), measured before the sweep. All the curves cross 0 dB
    there, so their shapes can be compared: where each one falls in the
    bass and in the treble.
  - input signal: 0 dB is the amplitude of the generator, so the curve is
    the real gain of the amplifier: 20 log(Vout / Vin). A curve with more
    gain is higher, so the difference of gain is seen too.
  All the curves on the plot must have the same kind of reference: it can
  not be changed until CLEAR or DELETE leave no curves.
- max value in Y axis, min value in Y axis: in dB. They are applied as soon
  as they are typed. If a curve does not fit, they are widened to round
  values when it is measured or imported.
- label: optional text to identify the curve, as "left channel" or "RCA
  tube". It is shown in the legend, in the text of the mouse and in the
  CSV. Up to 30 characters.

BUTTONS
-------
- RUN: measures a new curve. While measuring it is ABORT, which stops,
  turns the generator off and removes that curve.
- QUIT: exits. While measuring, it first stops and turns the generator off.
- CLEAR: deletes all the curves.
- EXPORT: saves all the curves to a CSV file, with the columns id, freq,
  vout (Vrms at the output), db, amplitude (Vrms), reference ("1000 Hz",
  or "input" for the input signal) and label. A value that the meter could
  not measure says "overflow".
- IMPORT: adds the curves of a file saved with EXPORT. If the file has more
  than one curve, a window shows them, with their numbers in the file, to
  choose which ones to import, or "all". At first, all of them are chosen,
  or the first ones that fit. They are added after the curves already
  drawn, up to 6, with new numbers. Files of older versions, with id, freq
  and vca, are accepted too: they are taken as referenced to 1000 Hz.
- DELETE: deletes some of the curves. A window shows the drawn ones, to
  choose which ones, or "all". None is chosen at first. The curves that
  remain keep their order, but are numbered again from 0, with the colors
  of those numbers. Deleting all of them is the same as CLEAR.
- Up to 6 curves can be compared. After that, use CLEAR or DELETE.

PLOT
----
- The legend shows the number of each curve, its amplitude, reference and
  label.
- Below, the frequency, over the range of all the curves. To the sides, the
  response in dB.
- Move the mouse over the plot, when it is not measuring, to see the
  response of each curve at that frequency. It is the one of the closest
  measured point of each curve.
- cursor: position of the mouse: frequency and dB.

HOW IT MEASURES
---------------
- AC volts at the output. The bandwidth of the meter follows the
  frequency: 3 Hz below 30 Hz, 30 Hz up to 300 Hz, and 300 Hz above.
  With the default of 30 Hz, the readings under 30 Hz would be low, as a
  false fall in the bass. With 3 Hz each reading takes some seconds.
- With a frequency as reference, that frequency is measured twice before
  the sweep, and the second reading is used, so the amplifier has settled.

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

SETTINGS
--------
At the top of the program: serial port (PORT_LINUX and PORT_WINDOWS),
SETTLE_TIME, the wait after each change of frequency, and SIM = 1 to try
the program without the meter, with a simulated amplifier. Then the title shows
SIMULATION in red.
"""


class KeithleyTimeout(Exception):
    """The meter did not answer in time"""

class Stopped(Exception):
    """ABORT was clicked during a measurement"""


class mclass:

    def __init__(self,  window):
        self.ser = serial.Serial()
        self.window = window
        self.plots = 0 # number of plots done. can be up to MAX_CURVES
        self.measurement = pd.DataFrame(columns = COLUMNS)
        self.lines = [] # one line for each curve. line.points has its rows of self.measurement
        self.aborted_line = None # drawing of an aborted sweep. It stays until the next RUN
        self.help_window = None
        self.maxy, self.miny = DEFAULT_MAXY, DEFAULT_MINY
        self.fmin, self.fmax = DEFAULT_MIN_FREQ, DEFAULT_MAX_FREQ # range of the last RUN

        self.running = False            # a sweep is in progress
        self.closing = False            # the window was closed while measuring
        self.connected = False
        self.worker = None              # measuring thread, the only one that uses the port while running
        self.stop_event = threading.Event()
        self.abortable = False          # True while ABORT can interrupt the communication
        self.completed = False          # the sweep reached its last point
        self.results = queue.Queue()    # thread -> window: measurements
        self.cmd_queue = queue.Queue()  # window -> thread: commands to send between measurements
        self.worker_error = None        # (title, message) if the thread ended because of an error
        self.siggen_maybe_on = False    # the generator could not be turned off

        # setup UI
        self.colors=['whitesmoke', 'crimson', 'deepskyblue', 'limegreen', 'orange', 'magenta'] # on the black plot
        self.colors_det=['#606060', 'crimson', 'blue', 'darkgreen', '#c06000', 'darkmagenta'] # in the text of the mouse, on a light background
        bg = self.window['bg']
        font = ('Courier New', 18)

        # title
        self.str_title = StringVar(value="Keithley 2015 - Freq. response")
        self.lbl_title = Label(window, textvariable=self.str_title, fg='#1C5AAC', font=('Courier New', 24, 'bold'), background=bg)
        self.lbl_title.pack(ipady=10, expand=False, side=TOP)
        if SIM: # so simulated data is not taken as real
            Label(window, text="SIMULATION", fg='red', font=('Courier New', 24, 'bold'), background=bg).place(in_=self.lbl_title, relx=1, x=20, rely=0.5, anchor='w')

        # footer: buttons on the left, checks on the right. It is packed before the plot, so it is always visible
        footer = Frame(window, background=bg)
        footer.pack(side=BOTTOM, fill=X, padx=10, pady=10)
        # fields on the left, and the plot uses the rest
        self.panel = Frame(window, background=bg)
        self.panel.pack(side=LEFT, fill=Y, padx=(30, 0))

        # fields. Each one creates its variable (str_...) and its entry (etr_...)
        self.add_field(0, 'amplitude', "input signal amplitude", DEFAULT_INPUT_SIGNAL_AMPLITUDE)
        # unit of the amplitude: the meter works in Vrms, and the entry is converted when the unit changes
        self.vin_unit = 'Vrms'
        self.str_vin_unit = StringVar(value=self.vin_unit)
        self.cmb_vin_unit = ttk.Combobox(self.panel, values=['Vrms', 'Vpp'], textvariable=self.str_vin_unit, font=font, width=4, state='readonly')
        self.cmb_vin_unit.grid(row=0, column=2, sticky='w')
        self.cmb_vin_unit.bind('<<ComboboxSelected>>', self.change_vin_unit)
        self.add_field(1, 'min_freq', "min frequency", DEFAULT_MIN_FREQ, "Hz")
        self.add_field(2, 'max_freq', "max frequency", DEFAULT_MAX_FREQ, "Hz")
        self.add_field(3, 'points_decade', "points per decade", DEFAULT_POINTS_PER_DECADE)
        # 0 dB reference: a frequency (and which one), or the input signal
        Label(self.panel, text="0 dB reference", font=font, background=bg).grid(row=4, column=0, sticky='w', pady=6)
        self.str_reference = StringVar(value=REF_FREQ)
        self.cmb_reference = ttk.Combobox(self.panel, values=[REF_FREQ, REF_INPUT], textvariable=self.str_reference, font=font, width=12, state='readonly')
        self.cmb_reference.grid(row=4, column=1, columnspan=2, sticky='w', padx=8)
        self.cmb_reference.bind('<<ComboboxSelected>>', self.change_reference)
        self.add_field(5, 'ref_freq', "reference freq.", DEFAULT_REF_FREQ, "Hz")
        self.add_field(6, 'maxy', "max value in Y axis", DEFAULT_MAXY, "dB")
        self.add_field(7, 'miny', "min value in Y axis", DEFAULT_MINY, "dB")
        self.str_maxy.trace_add('write', lambda *args: self.change_yaxis())
        self.str_miny.trace_add('write', lambda *args: self.change_yaxis())
        # label to identify the curve. It can be empty. It uses the whole row, because it is longer than the others
        row = Frame(self.panel, background=bg)
        row.grid(row=8, column=0, columnspan=3, sticky='w', pady=6)
        Label(row, text="label", font=font, width=8, anchor='w', background=bg).pack(side=LEFT)
        self.etr_label = Entry(row, font=font, width=25, validate='key',
                               validatecommand=(window.register(lambda text: len(text) <= MAX_LABEL), '%P'))
        self.etr_label.pack(side=LEFT)
        self.etr_amplitude.focus_set()

        # details - Freq measured
        self.str_details = StringVar()
        self.lbl_details = Label(self.panel, textvariable=self.str_details, font=font, wraplength=480, justify='left', background=bg)
        self.lbl_details.grid(row=9, column=0, columnspan=3, sticky='w', pady=(15, 0))

        # coordinates
        self.txt_coordinates = Text(window, bd=0, height=5, width=20, wrap="none", state="disabled", font=('Courier New', 18 if window.winfo_screenwidth() >= 1600 else 14), background=bg)
        self.txt_coordinates.pack(side=BOTTOM, fill=X, padx=(90, 10))
        self.txt_coordinates.config(highlightthickness = 0, borderwidth=0)
        for c in self.colors_det:
            self.txt_coordinates.tag_configure(c, foreground=c)

        # checks on the right
        fm = Frame(footer, background=bg)
        # VFD display
        self.lbl_display = Label(fm, text="VFD display", font=('Courier New', 12), wraplength=150, justify='left', background=bg)
        self.chk_display_var = IntVar()
        self.chk_display = Checkbutton(fm, variable=self.chk_display_var, onvalue = 1, offvalue = 0, height=1, width = 1, font=('Courier New', 12), command=self.chk_display_click, background=bg)
        if DISPLAY: self.chk_display.select()
        self.chk_display.pack(side=RIGHT)
        self.lbl_display.pack(side=RIGHT)
        # debug check
        self.lbl_debug = Label(fm, text="debug", font=('Courier New', 12), wraplength=150, justify='left', background=bg)
        self.chk_debug_var = IntVar()
        self.chk_debug = Checkbutton(fm, variable=self.chk_debug_var, onvalue = 1, offvalue = 0, height=1, width = 1, font=('Courier New', 12), command=self.chk_debug_click, background=bg)
        if DEBUG: self.chk_debug.select()
        self.chk_debug.pack(side=RIGHT)
        self.lbl_debug.pack(side=RIGHT)
        fm.pack(side=RIGHT)

        # buttons
        for name, text, command in (('quit', "QUIT", self.quit), ('start', " RUN ", self.change_state),
                                    ('clear', "CLEAR", self.clear), ('export', "EXPORT", self.export),
                                    ('import', "IMPORT", self.import_csv), ('delete', "DELETE", self.delete_curves)):
            button = Button(footer, text=text, command=command, font=font)
            button.pack(side=LEFT, padx=(0, 15))
            setattr(self, 'but_' + name, button)
        self.but_help = Canvas(footer, width=36, height=36, highlightthickness=0, cursor='hand2', background=bg)
        self.but_help.create_oval(2, 2, 34, 34, fill='#1C5AAC', outline='')
        self.but_help.create_text(18, 18, text='?', fill='white', font=('Courier New', 18, 'bold'))
        self.but_help.bind('<Button-1>', self.show_help)
        self.but_help.pack(side=LEFT)

        self.plot()
        self.replot()
        #end of ui

        if SIM:
            np.random.seed(42) # for data sim

    def add_field(self, row, name, text, default, unit=''):
        """One row of the panel: name, entry and unit"""
        font = ('Courier New', 18)
        label = Label(self.panel, text=text, font=font, background=self.window['bg'])
        label.grid(row=row, column=0, sticky='w', pady=6)
        var = StringVar()
        var.set(default)
        entry = Entry(self.panel, textvariable=var, font=font, width=6)
        entry.grid(row=row, column=1, padx=8)
        if unit: Label(self.panel, text=unit, font=font, background=self.window['bg']).grid(row=row, column=2, sticky='w')
        setattr(self, 'lbl_' + name, label)
        setattr(self, 'str_' + name, var)
        setattr(self, 'etr_' + name, entry)

    def show_help(self, event=None):
        if self.help_window and self.help_window.winfo_exists():
            self.help_window.lift()
            return
        self.help_window = Toplevel(self.window)
        self.help_window.title("Help - Keithley 2015 Frequency response")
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

    #### meter commands
    def short(self, value):
        """Number without zeros at the end: 0.2, 1000, 21.54"""
        return ('%.4f' % value).rstrip('0').rstrip('.')

    def enable_siggen(self, p, freq):
        """The same order as thd.py, that works with the real meter: the generator is configured and turned on
        before setting up the function of the meter"""
        if DEBUG: print("Setting up internal SIGGEN")
        self.send_cmd(':OUTP:FREQ %s' % self.short(freq)) #;set frequency in Hz, the first one measured
        self.send_cmd(':OUTP:IMP HIZ') #;set high impedance source
        self.send_cmd(':OUTP:AMPL %s' % self.short(p['amplitude'])) #;set amplitude in Vrms
        self.send_cmd(':OUTP:CHAN2 ISINE') #;select inverted sine
        self.send_cmd(':OUTP ON') #;turn on source

    def set_siggen_freq(self, freq):
        """Change the frequency. The generator is already on"""
        if DEBUG: print("Setting freq to %s" % freq)
        self.send_cmd(':OUTP:FREQ %s' % self.short(freq)) #;set frequency in Hz

    def bandwidth(self, freq):
        """AC bandwidth of the meter for a frequency: 3 (3 Hz-300 kHz), 30 (30 Hz-300 kHz) or 300 (300 Hz-300 kHz)"""
        return 3 if freq < 30 else 30 if freq < 300 else 300

    def setup_vca_measurement(self, band):
        if DEBUG: print("setup VCA measurement")
        self.send_cmd(':SENS:FUNC \'VOLT:AC\'')
        self.send_cmd(':SENS:VOLT:AC:RANG:AUTO ON')
        self.send_cmd(':SENS:VOLT:AC:DIG 7') # must be 4-7
        self.send_cmd(':SENS:VOLT:AC:AVER:STAT OFF')
        self.send_cmd(':SENS:VOLT:AC:DET:BAND %d' % band)

    def measure_vca(self):
        """AC volts at the output of the amplifier"""
        self.send_cmd(':TRIG:COUN 1')
        res = float(self.send_cmd(':READ?'))
        if DEBUG: print("Vac: %s" % res)
        return res

    #### window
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

    def clear(self):
        self.txt_coordinates.config(state='normal')
        self.txt_coordinates.delete('1.0', END)
        self.txt_coordinates.config(state='disabled')
        self.measurement = pd.DataFrame(columns = COLUMNS)
        self.plots = 0 # number of plots done. can be up to MAX_CURVES
        self.remove_aborted()
        for line in self.lines: line.remove()
        self.lines = []
        self.str_details.set("")
        self.set_controls(True) # the reference can be changed again
        self.replot()

    def remove_aborted(self):
        if self.aborted_line: self.aborted_line.remove()
        self.aborted_line = None

    def number(self, text):
        return float(text.replace(',', '.'))

    def change_vin_unit(self, event=None):
        """Convert the entry, so the real amplitude does not change with the unit"""
        unit = self.str_vin_unit.get()
        self.cmb_vin_unit.selection_clear()
        if unit == self.vin_unit: return
        try:
            value = self.number(self.str_amplitude.get())
            value = value * VPP_PER_VRMS if unit == 'Vpp' else value / VPP_PER_VRMS
            self.str_amplitude.set('%g' % round(value, 3))
        except ValueError:
            pass # not a number: RUN will report it
        self.vin_unit = unit

    def vin_vrms(self, text):
        """Amplitude of the entry in Vrms. Raises ValueError if it is not valid"""
        value = self.number(text)
        if self.vin_unit == 'Vpp': value /= VPP_PER_VRMS
        value = round(value, 3)
        if not 0 < value <= MAX_VIN: raise ValueError("out of limits")
        return value

    def change_reference(self, event=None):
        """The frequency of reference is only used with a frequency"""
        self.cmb_reference.selection_clear()
        self.etr_ref_freq.config(state = 'normal' if self.str_reference.get() == REF_FREQ and not self.running else 'disabled')

    def change_yaxis(self):
        """The Y axis follows the fields while they are typed. Values that are not valid yet (empty, "-") are
        ignored, and RUN checks the fields as before"""
        if self.read_yaxis(): self.replot()

    def read_yaxis(self):
        """Max and min of the fields, if they are valid. Returns True if they changed"""
        try:
            maxy, miny = self.number(self.str_maxy.get()), self.number(self.str_miny.get())
        except ValueError:
            return False
        if not -200 <= miny < maxy <= 200 or (maxy, miny) == (self.maxy, self.miny): return False
        self.maxy, self.miny = maxy, miny
        return True

    def widen_yaxis(self):
        """If a curve does not fit, widen the fields to round values (multiples of 3 dB). They are never narrowed"""
        values = [v for line in self.lines for v in line.points['db'] if abs(v) < OVERFLOW / 10]
        if not values: return
        maxy, miny = max(self.maxy, 3 * np.ceil(max(values) / 3 + 0.01)), min(self.miny, 3 * np.floor(min(values) / 3 - 0.01))
        if (maxy, miny) != (self.maxy, self.miny):
            # the fields are disabled while measuring, but they can be written
            self.str_maxy.set('%g' % maxy)
            self.str_miny.set('%g' % miny)
            self.maxy, self.miny = maxy, miny

    def read_params(self):
        """Check and collect what the sweep needs, because the thread must not touch the window.
        Returns None if something is not valid, before sending anything to the meter"""
        reference = self.str_reference.get()
        fields = [ # name, title, entry, conversion, condition, what is valid
            ('amplitude', "Input signal amplitude", self.etr_amplitude, self.vin_vrms, lambda v: True,
             "a number greater than 0, up to %g Vrms (%.3f Vpp)" % (MAX_VIN, MAX_VIN * VPP_PER_VRMS)),
            ('fmin', "Min frequency", self.etr_min_freq, self.number, lambda v: MIN_FREQ <= v <= MAX_FREQ,
             "a number between %d and %d Hz" % (MIN_FREQ, MAX_FREQ)),
            ('fmax', "Max frequency", self.etr_max_freq, self.number, lambda v: MIN_FREQ <= v <= MAX_FREQ,
             "a number between %d and %d Hz" % (MIN_FREQ, MAX_FREQ)),
            ('points', "Points per decade", self.etr_points_decade, int, lambda v: 1 <= v <= MAX_POINTS_PER_DECADE,
             "a whole number between 1 and %d" % MAX_POINTS_PER_DECADE),
            ('maxy', "Max value in Y axis", self.etr_maxy, self.number, lambda v: -200 <= v <= 200,
             "a number between -200 and 200 dB"),
            ('miny', "Min value in Y axis", self.etr_miny, self.number, lambda v: -200 <= v <= 200,
             "a number between -200 and 200 dB"),
        ]
        if reference == REF_FREQ:
            fields.append(('ref_freq', "Reference frequency", self.etr_ref_freq, self.number,
                           lambda v: MIN_FREQ <= v <= MAX_FREQ, "a number between %d and %d Hz" % (MIN_FREQ, MAX_FREQ)))
        p = {}
        for name, title, entry, convert, valid, text in fields:
            try:
                p[name] = convert(entry.get().strip())
                if not valid(p[name]): raise ValueError("out of limits")
            except ValueError:
                messagebox.showerror(title, "%s must be %s." % (title, text))
                entry.focus_set()
                return None
        if p['fmin'] >= p['fmax']:
            messagebox.showerror("Frequency", "The max frequency must be greater than the min frequency.")
            self.etr_max_freq.focus_set()
            return None
        if p['miny'] >= p['maxy']:
            messagebox.showerror("Y axis", "The max value in Y axis must be greater than the min value.")
            self.etr_maxy.focus_set()
            return None
        p['ref_freq'] = round(p['ref_freq'], 2) if reference == REF_FREQ else None
        p['reference'] = '%g Hz' % p['ref_freq'] if reference == REF_FREQ else 'input'
        p['label'] = ' '.join(self.etr_label.get().split())
        p['freqs'] = self.frequencies(p['points'], p['fmin'], p['fmax'])
        return p

    def frequencies(self, points, fmin, fmax):
        """points per decade, at the same places in each decade (with 3: 21.54, 46.42, 100, 215.4 Hz...), from
        fmin to fmax, which are always measured"""
        first, last = int(np.ceil(np.log10(fmin) * points - 1e-9)), int(np.floor(np.log10(fmax) * points + 1e-9))
        grid = [round(10 ** (k / points), 2) for k in range(first, last + 1)]
        # without the ones too close to the ends (as 501.2 with 500 Hz): less than a quarter of a step
        near = 10 ** (0.25 / points)
        grid = [f for f in grid if min(f / fmin, fmax / f) > near]
        return sorted(set([round(fmin, 2)] + grid + [round(fmax, 2)]))

    def change_state(self):
        if self.running: self.stop()
        else: self.start()

    def stop(self):
        self.stop_event.set()
        # RUN is not available until the thread ends, so there is never more than one
        self.but_start.config(state = 'disabled')
        self.str_details.set("aborting...")

    def set_controls(self, enabled):
        state = 'normal' if enabled else 'disabled'
        for c in (self.etr_points_decade, self.etr_maxy, self.etr_miny, self.etr_amplitude, self.etr_min_freq,
                  self.etr_max_freq, self.etr_label, self.but_clear, self.but_export, self.but_import, self.but_delete):
            c.config(state = state)
        self.cmb_vin_unit.config(state = 'readonly' if enabled else 'disabled')
        # all the curves must have the same kind of reference: once there is one, it can not be changed until CLEAR
        self.cmb_reference.config(state = 'readonly' if enabled and not self.plots else 'disabled')
        self.etr_ref_freq.config(state = 'normal' if enabled and self.str_reference.get() == REF_FREQ else 'disabled')

    def legend_text(self, points):
        """Text of a curve in the legend: number, amplitude, reference and label"""
        text = "%d" % self.plots
        if len(points):
            first = points.iloc[0]
            parts = ["%g Vrms" % first['amplitude']] if first['amplitude'] == first['amplitude'] else [] # an old file has none (nan)
            parts.append("gain" if first['reference'] == 'input' else "0 dB at %s" % first['reference'])
            text += ": " + ", ".join(parts)
            if isinstance(first['label'], str) and first['label']: text += ", " + first['label']
        return text.replace('$', r'\$') # matplotlib takes $ as a formula

    def add_line(self, points):
        """Line of the curve number self.plots, with its points"""
        self.lines += self.ax.plot([], [], color=self.colors[self.plots], label=self.legend_text(points))
        self.lines[-1].points = points.reset_index(drop=True)

    def start(self):
        if self.plots == MAX_CURVES:
            self.str_details.set("Please clear plot before making a new measurement")
            return
        params = self.read_params()
        if params is None: return
        if not SIM and not self.start_serial(): return

        new = pd.DataFrame({'id': float(self.plots), 'freq': params['freqs'], 'vout': np.nan, 'db': np.nan,
                            'amplitude': params['amplitude'], 'reference': params['reference'], 'label': params['label']})
        self.measurement = pd.concat([self.measurement, new], ignore_index=True) if len(self.measurement) else new

        self.remove_aborted()
        self.maxy, self.miny = params['maxy'], params['miny']
        self.fmin, self.fmax = params['fmin'], params['fmax']
        self.add_line(new.iloc[:0]) # nothing measured yet
        self.lines[-1].set_label(self.legend_text(new))
        self.replot()

        self.running = True
        self.but_start['text'] = "ABORT"
        self.set_controls(False)
        self.completed = False
        self.worker_error = None
        self.siggen_maybe_on = False
        self.results = queue.Queue()
        self.cmd_queue = queue.Queue()
        self.stop_event.clear()
        self.worker = threading.Thread(target=self.measure_loop, args=(params,), daemon=True)
        self.worker.start()
        self.poll()

    def poll(self):
        """Runs every POLL_TIME ms while measuring. Only redraws if there is something new"""
        finished = not self.worker.is_alive() # check before emptying the queue, so nothing is lost
        try:
            while not self.results.empty(): self.show_result(*self.results.get())
        except Exception:
            traceback.print_exc() # an error when drawing must not prevent ABORT and QUIT from working
        if finished: self.finish()
        else: self.window.after(POLL_TIME, self.poll)

    def show_result(self, freq, vout=None, db=None):
        if vout is None: # the point is going to be measured
            if not self.stop_event.is_set(): self.str_details.set(freq)
            return
        cond = (self.measurement['id'] == self.plots) & (self.measurement['freq'] == freq)
        self.measurement.loc[cond, 'vout'] = vout
        self.measurement.loc[cond, 'db'] = db
        self.lines[-1].points = self.measurement.loc[self.measurement['id'] == self.plots].dropna(subset=['db'])
        self.widen_yaxis()
        self.replot()

    def finish(self):
        """The thread has ended: last point measured, ABORT, window closed or an error"""
        self.running = False
        self.but_start.config(text = " RUN ", state = 'normal')
        if self.completed:
            self.plots += 1
            self.str_details.set("DONE")
        else:
            # remove points from aborted measurements. Its drawing stays until the next RUN
            self.measurement = self.measurement.loc[self.measurement['id'] != self.plots].reset_index(drop=True)
            self.aborted_line = self.lines.pop()
            self.str_details.set("ABORTED")
        self.set_controls(True)
        self.replot()
        if DEBUG: print("DONE")

        if self.worker_error or self.siggen_maybe_on:
            self.close_serial() # next RUN connects again
        elif not self.closing:
            self.chk_display_click() # in case VFD display was changed while stopping
        if self.siggen_maybe_on:
            messagebox.showwarning("SIG-GEN", "The generator could not be turned off and may still be ON.\n\n"
                                   "Turn it off on the meter before touching the amplifier.")
        if self.worker_error and not self.closing:
            messagebox.showerror(*self.worker_error)
        if self.closing: self.close()

    #### measuring thread. It must never touch the window
    def sim_vout(self, p, freq):
        """Simulated amplifier: gain of 8, falls 3 dB at 15 Hz (2nd order) and at 40 kHz, and a little noise"""
        if self.stop_event.wait(SIM_INTERVAL): raise Stopped()
        h = 1 / np.sqrt(1 + (15 / freq) ** 4) / np.sqrt(1 + (freq / 40000) ** 2)
        return p['amplitude'] * self.sim_gain * h * np.random.uniform(0.999, 1.001)

    def measure_at(self, p, freq, band):
        """Vout at a frequency. Changes the bandwidth of the meter if needed. Returns (vout, band)"""
        if SIM: return self.sim_vout(p, freq), band
        self.set_siggen_freq(freq)
        if self.bandwidth(freq) != band:
            band = self.bandwidth(freq)
            self.send_cmd(':SENS:VOLT:AC:DET:BAND %d' % band)
        if self.stop_event.wait(SETTLE_TIME): raise Stopped()
        return self.measure_vca(), band

    def measure_loop(self, p):
        try:
            self.abortable = True
            first = p['ref_freq'] or p['freqs'][0]
            band = self.bandwidth(first)
            self.sim_gain = 8 * np.random.uniform(0.9, 1.1) # each simulated sweep is a little different
            if not SIM:
                self.enable_siggen(p, first)
                self.setup_vca_measurement(band)
            if p['ref_freq']:
                # 0 dB: the output at the reference frequency. Two readings, and the second one is used, so the
                # amplifier and the range of the meter have settled
                self.results.put(("Measuring the reference: %g Hz" % p['ref_freq'],))
                for i in range(2):
                    ref, band = self.measure_at(p, p['ref_freq'], band)
                if not 0 < ref < OVERFLOW: raise ValueError("The reference at %g Hz could not be measured: %s V" % (p['ref_freq'], ref))
            else:
                ref = p['amplitude'] # 0 dB: the input signal, so dB is the gain
            for freq in p['freqs']:
                while not self.cmd_queue.empty(): self.send_cmd(self.cmd_queue.get())
                self.results.put(("Measuring: %.2f Hz" % freq,))
                if DEBUG: print("Measuring: %.2f Hz" % freq)
                vout, band = self.measure_at(p, freq, band)
                vout = float(format(vout, '.6f'))
                db = OVERFLOW if not 0 < vout < OVERFLOW else 20 * np.log10(vout / ref)
                self.results.put((freq, vout, db))
            self.completed = True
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

    def text(self, value, decimals='.6f'):
        """Number as text. The meter sends 9.9e37 when the value is out of range"""
        return 'overflow' if value >= OVERFLOW else format(value, decimals)

    def export(self):
        if not len(self.measurement):
            messagebox.showerror("Export error", "No data to export")
            return
        # it asks before overwriting an existing file
        name = filedialog.asksaveasfilename(parent=self.window, title="Export", initialfile='freq_resp.csv',
                                            defaultextension='.csv', filetypes=[("CSV file", "*.csv")])
        if not name: return # cancelled
        try:
            table = self.measurement.dropna(subset=['db']).copy()
            table['vout'] = [self.text(v) for v in table['vout']]
            table['db'] = [self.text(v, '.3f') for v in table['db']]
            table.to_csv(name, index=False)
        except OSError as e:
            messagebox.showerror("Export error", "Could not write the file. Is it open in another program?\n\n%s" % e)
        else:
            messagebox.showinfo("Export", "Export completed - %s" % name)

    #### import and delete
    def import_csv(self):
        """Add the curves of a file saved with EXPORT. Files of older versions, with id, freq and vca, are
        accepted too"""
        if self.plots == MAX_CURVES:
            messagebox.showerror("Import error", "There are already %d curves. Please clear plot before importing." % MAX_CURVES)
            return
        name = filedialog.askopenfilename(parent=self.window, title="Import",
                                          filetypes=[("CSV file", "*.csv"), ("All files", "*")])
        if not name: return # cancelled
        try:
            curves = self.read_csv(name)
        except (OSError, UnicodeDecodeError, ValueError, pd.errors.ParserError, pd.errors.EmptyDataError) as e:
            messagebox.showerror("Import error", "Could not import %s\n\n%s" % (name, e))
            return
        if len(curves) > 1:
            curves = self.choose_curves(curves, MAX_CURVES - self.plots)
            if not curves: return # cancelled
        # all the curves must have the same kind of reference: a frequency, or the input signal
        kind = lambda points: 'input' if points['reference'].iloc[0] == 'input' else 'freq'
        kinds = set(kind(c) for c in curves) | set(kind(line.points) for line in self.lines if len(line.points))
        if len(kinds) > 1:
            messagebox.showerror("Import error", "The curves on the plot and the ones of the file must have the same "
                                 "kind of 0 dB reference: a frequency, or the input signal.\n\nUse CLEAR first, or "
                                 "choose only curves of one kind.")
            return
        self.remove_aborted()
        for points in curves:
            points['id'] = float(self.plots)
            self.measurement = pd.concat([self.measurement, points], ignore_index=True) if len(self.measurement) else points
            self.add_line(points)
            self.plots += 1
        # the reference of the plot is the one of these curves
        self.str_reference.set(REF_INPUT if kinds == {'input'} else REF_FREQ)
        self.read_yaxis()
        self.widen_yaxis()
        self.set_controls(True)
        self.replot()
        self.str_details.set("Imported %d curve%s" % (len(curves), '' if len(curves) == 1 else 's'))

    def read_csv(self, name):
        """Curves of a file of EXPORT, as a list of tables with the columns of self.measurement. ValueError if the
        file is not valid"""
        table = pd.read_csv(name, dtype=str, keep_default_na=False)
        if 'db' not in table.columns and 'vca' in table.columns: table['db'] = table['vca'] # older versions
        missing = [c for c in ('id', 'freq', 'db') if c not in table.columns]
        if missing: raise ValueError("It is not a file of EXPORT. Missing columns: " + ', '.join(missing))
        for column, default in (('vout', ''), ('amplitude', ''), ('reference', '1000 Hz'), ('label', '')):
            if column not in table.columns: table[column] = default
        def number(row, column, empty_ok=False):
            text = table.at[row, column].strip()
            if text == 'overflow' and column in ('vout', 'db'): return OVERFLOW
            if text == '' and empty_ok: return np.nan
            try:
                value = float(text)
            except ValueError:
                raise ValueError("Line %d: the column %s is not a number: '%s'" % (row + 2, column, text)) # line 1 has the names
            if not np.isfinite(value): raise ValueError("Line %d: the column %s is not a number: '%s'" % (row + 2, column, text))
            if column == 'freq' and value <= 0: raise ValueError("Line %d: the frequency must be greater than 0" % (row + 2))
            return value
        rows = []
        for row in range(len(table)):
            rows.append({'id': number(row, 'id'), 'freq': number(row, 'freq'), 'vout': number(row, 'vout', True),
                         'db': number(row, 'db', True), 'amplitude': number(row, 'amplitude', True),
                         'reference': table.at[row, 'reference'].strip() or '1000 Hz',
                         'label': ' '.join(table.at[row, 'label'].split())})
        data = pd.DataFrame(rows, columns=COLUMNS).dropna(subset=['db'])
        if data.empty: raise ValueError("The file has no measured points.")
        # each curve in the order of the file
        return [data.loc[data['id'] == i].copy() for i in pd.unique(data['id'])]

    def curve_text(self, points):
        """Description of a curve, with its number"""
        first = points.iloc[0]
        text = "%g:" % first['id']
        if first['amplitude'] == first['amplitude']: text += " %g Vrms," % first['amplitude'] # an old file has none (nan)
        text += " gain" if first['reference'] == 'input' else " 0 dB at %s" % first['reference']
        if isinstance(first['label'], str) and first['label']: text += ", " + first['label']
        return text + " (%d point%s)" % (len(points), '' if len(points) == 1 else 's')

    def choose_curves(self, curves, room, delete=False):
        """Window to choose curves: the ones of a file to import, or the drawn ones to delete. Returns the chosen ones,
        or [] if cancelled"""
        win = self.import_window = Toplevel(self.window)
        win.title("Delete" if delete else "Import")
        win.transient(self.window)
        win.resizable(False, False)
        font = ('Courier New', 14)
        Label(win, text="Choose the curves to delete." if delete else
              "Choose the curves to import. There is room for %d more." % room, font=font).pack(anchor='w', padx=15, pady=(15, 10))
        # to import, at first all of them, or the first ones that fit. To delete, none
        self.import_vars = [IntVar(value = 1 if i < room and not delete else 0) for i in range(len(curves))]
        self.import_all = IntVar()
        message = StringVar()
        chosen = []
        def update():
            n = sum(v.get() for v in self.import_vars)
            self.import_all.set(1 if n == len(curves) else 0)
            self.import_ok.config(state = 'normal' if 0 < n <= room else 'disabled')
            message.set("Only %d can be imported. Use CLEAR first to import more." % room if n > room else
                        "Choose at least one curve." if n == 0 else "")
        def choose_all():
            for v in self.import_vars: v.set(self.import_all.get())
            update()
        def accept():
            chosen.extend(c for c, v in zip(curves, self.import_vars) if v.get())
            win.destroy()
        Checkbutton(win, text="all", variable=self.import_all, command=choose_all, font=font).pack(anchor='w', padx=15)
        # the list scrolls if it does not fit in the screen
        area = Frame(win)
        canvas = Canvas(area, highlightthickness=0)
        inside = Frame(canvas)
        for points, var in zip(curves, self.import_vars):
            Checkbutton(inside, text=self.curve_text(points), variable=var, command=update, font=font).pack(anchor='w')
        canvas.create_window(0, 0, window=inside, anchor='nw')
        inside.update_idletasks()
        height = min(inside.winfo_reqheight(), win.winfo_screenheight() - 280)
        canvas.config(width=inside.winfo_reqwidth(), height=height, scrollregion=(0, 0, inside.winfo_reqwidth(), inside.winfo_reqheight()))
        canvas.pack(side=LEFT)
        if height < inside.winfo_reqheight():
            bar = Scrollbar(area, command=canvas.yview)
            canvas.config(yscrollcommand=bar.set)
            bar.pack(side=RIGHT, fill=Y)
            # mouse wheel: Linux sends buttons 4 and 5, Windows MouseWheel
            win.bind('<Button-4>', lambda e: canvas.yview_scroll(-1, 'units'))
            win.bind('<Button-5>', lambda e: canvas.yview_scroll(1, 'units'))
            win.bind('<MouseWheel>', lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, 'units'))
        area.pack(anchor='w', padx=(45, 15))
        Label(win, textvariable=message, font=('Courier New', 12), foreground='red').pack(anchor='w', padx=15, pady=(10, 0))
        buttons = Frame(win)
        self.import_ok = Button(buttons, text="DELETE" if delete else "IMPORT", command=accept, font=font)
        self.import_ok.pack(side=LEFT, padx=(0, 15))
        Button(buttons, text="CANCEL", command=win.destroy, font=font).pack(side=LEFT)
        buttons.pack(pady=15)
        win.bind('<Escape>', lambda e: win.destroy())
        update()
        win.wait_visibility()
        win.grab_set() # the main window does not respond until it is closed
        win.wait_window()
        return chosen

    def delete_curves(self):
        """Delete the curves chosen in a window. The others keep their order, with numbers from 0 again"""
        if not self.plots:
            messagebox.showerror("Delete error", "No curves to delete")
            return
        chosen = self.choose_curves([line.points for line in self.lines], self.plots, delete=True)
        if not chosen: return # cancelled
        keep = [line for line in self.lines if not any(line.points is c for c in chosen)]
        if not keep:
            self.clear() # the same as CLEAR
            self.str_details.set("Deleted all the curves")
            return
        for line in self.lines: line.remove()
        self.lines, self.plots = [], 0
        tables = []
        for line in keep:
            points = line.points.copy()
            points['id'] = float(self.plots)
            tables.append(points)
            self.add_line(points) # its new number and color
            self.plots += 1
        self.measurement = pd.concat(tables, ignore_index=True)
        self.txt_coordinates.config(state='normal')
        self.txt_coordinates.delete('1.0', END)
        self.txt_coordinates.config(state='disabled')
        self.replot()
        self.str_details.set("Deleted %d curve%s" % (len(chosen), '' if len(chosen) == 1 else 's'))

    #### plot
    def plot(self):
        """Create the figure. It is done only once"""
        self.fig = Figure(figsize=(6, 4), layout='constrained') # it grows with the window
        # on Windows the color is a system name (SystemButtonFace) that matplotlib does not know
        self.fig.set_facecolor([c / 65535 for c in self.window.winfo_rgb(self.window['bg'])])
        self.ax = ax = self.fig.add_subplot(111)
        ax.tick_params(labeltop=False, labelright=True, labelsize=14)
        ax.set(xscale="log")
        ax.set_facecolor('xkcd:black')
        ax.set_xlabel('frequency, Hz', fontsize=20, loc='center')
        ax.grid(which="both", axis='both', color='slategray', linestyle='--', linewidth=0.7)
        ax.tick_params(axis='y', which='minor', length=6, width=1, left=True, right=True)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.window)
        self.canvas.mpl_connect('motion_notify_event', self.motion_hover) # only once
        self.canvas.get_tk_widget().pack(side=TOP, fill=BOTH, expand=True)

    def fit_freq_axis(self, lines):
        """Frequency axis: the range of all the curves, or of the last RUN with no curves. Numbers at 1, 2 and 5 of
        each decade (more if the range is narrow), and the ends"""
        freqs = [f for line in lines for f in line.points['freq']]
        low, high = (min(freqs), max(freqs)) if freqs else (self.fmin, self.fmax)
        if lines and not freqs: low, high = self.fmin, self.fmax # a sweep that just started
        if high <= low: low, high = low / 1.1, high * 1.1
        span = np.log(high / low)
        inside = lambda t: np.log(t / low) > 0.08 * span and np.log(high / t) > 0.08 * span # not too close to the ends
        for subs in ((1, 2, 5), (1, 2, 3, 4, 5, 6, 7, 8, 9)):
            ticks = [n * 10 ** e for e in range(0, 6) for n in subs if inside(n * 10 ** e)]
            if len(ticks) >= 3: break
        if len(ticks) < 3: # a narrow range, as 950-1050 Hz: round steps, as in a linear axis
            step = next(s * 10 ** e for e in range(-1, 5) for s in (1, 2, 5) if (high - low) / (s * 10 ** e) <= 8)
            ticks = [t for t in np.arange(np.ceil(low / step) * step, high, step) if inside(t)]
        ticks = [low] + ticks + [high]
        label = lambda f: ('%gK' % round(f / 1000, 4)) if f >= 1000 else '%g' % round(f, 2)
        self.ax.set_xticks(ticks, [label(t) for t in ticks])
        self.ax.xaxis.set_minor_formatter(NullFormatter())
        self.ax.set_xlim([low, high])

    def fit_db_axis(self):
        """dB axis, from the min to the max value of the fields, with numbers at round steps that include 0 dB"""
        top, bottom = self.maxy, self.miny
        step = next((s for s in (0.1, 0.2, 0.5, 1, 2, 3, 5, 10, 20) if (top - bottom) / s <= 12), 50)
        ticks = np.arange(np.ceil(bottom / step) * step, top + step / 100, step)
        self.ax.set_yticks(ticks, ['%g' % round(t, 2) for t in ticks])
        self.ax.yaxis.set_minor_locator(AutoMinorLocator())
        self.ax.set_ylim([bottom, top])

    def replot(self):
        """Redraw the lines with their points, without creating new ones, and fit the axes"""
        if not hasattr(self, 'ax'): return
        ax = self.ax
        gain = self.str_reference.get() == REF_INPUT
        ax.set_ylabel('gain, dB' if gain else 'response, dB', fontsize=20, loc='center')
        lines = self.lines + ([self.aborted_line] if self.aborted_line else [])
        for line in lines:
            db = line.points['db'].astype(float).where(line.points['db'] < OVERFLOW / 10) # an overflow is not drawn
            line.set_data(line.points['freq'].astype(float), db)
        self.fit_freq_axis(lines)
        self.fit_db_axis()
        self.fit_coordinates()
        self.show_legend()
        self.canvas.draw_idle()

    def show_legend(self):
        if self.lines:
            for size in (14, 12, 10, 8): # the largest one that fits in the plot
                legend = self.ax.legend(handles=self.lines, fontsize=size)
                legend.set_in_layout(False) # a long label must not make the plot smaller
                if legend.get_window_extent(self.canvas.get_renderer()).width < 0.95 * self.ax.get_window_extent().width: break
        elif self.ax.get_legend(): self.ax.get_legend().remove()

    def fit_coordinates(self):
        """Lines of the text of the mouse: one per curve and the cursor. At least 5, as with up to 4 curves, so the
        plot only gets lower with the 5th and 6th curves"""
        lines = max(5, len(self.lines) + 1)
        if int(self.txt_coordinates['height']) != lines: self.txt_coordinates.config(height=lines)

    def motion_hover(self, event):
        if self.measurement.empty or self.running: return
        if event.inaxes is None: return
        # of each curve, the measured point closest to the frequency of the mouse. It reads the data, without changing it
        self.txt_coordinates.config(state='normal')
        self.txt_coordinates.delete('1.0', END)
        for i, line in enumerate(self.lines):
            points = line.points
            if not len(points): continue
            freqs = points['freq'].astype(float)
            r = points.iloc[int((np.log(freqs) - np.log(event.xdata)).abs().argmin())]
            color = self.colors_det[i]
            self.txt_coordinates.insert(END, "freq.: ")
            self.txt_coordinates.insert(END, "%s" % format(r['freq'], '.2f').rjust(9, " "), color)
            self.txt_coordinates.insert(END, " Hz   ")
            self.txt_coordinates.insert(END, ("overflow" if r['db'] >= OVERFLOW else "%+.2f" % (round(r['db'], 2) + 0.0)).rjust(8, " "), color)
            if r['db'] < OVERFLOW: self.txt_coordinates.insert(END, " dB")
            if r['vout'] == r['vout'] and r['vout'] < OVERFLOW: self.txt_coordinates.insert(END, "   (%.4f Vrms)" % r['vout'])
            if isinstance(r['label'], str) and r['label']: self.txt_coordinates.insert(END, "   " + r['label'], color)
            self.txt_coordinates.insert(END, "\n")
        self.txt_coordinates.insert(END, "cursor: (%s, %s)" % (format(event.xdata, '.2f'), format(event.ydata, '.2f')))
        self.txt_coordinates.config(state='disabled')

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


# Modification 18/01/2023:
# reference at 0dB is amplification at 1000Hz. Not the input signal voltage.
# added csv data export
#
# CHANGES - 2026-12-24
# Errors that were fixed:
# - The generator is turned off at the end, with ABORT, when closing the window (QUIT or the X) and after an error.
#   Before, it was never turned off. If it can not be confirmed, a message says so.
# - If the meter does not answer for TIMEOUT seconds, the sweep ends with a message. Before, it waited forever, using
#   all the CPU. The measurements run in their own thread, so the window always responds.
# - ABORT stops the sweep and removes its points. Before, clicking it ran the end of the sweep again: the curve was
#   counted as done, and stayed in the data with 0 dB in all its points.
# - The fields are checked before measuring. Before, an invalid value blocked the program.
# - AC bandwidth of the meter for each frequency: 3 Hz below 30 Hz, 30 Hz up to 300 Hz, 300 Hz above. Before it was
#   the default of 30 Hz, so the readings under 30 Hz were not accurate.
# - Points per decade are really per decade: with 3, 21.54, 46.42, 100 Hz... Before, they were per step (20-30,
#   30-40 Hz...): 3 gave 55 frequencies. Default 10.
# - The reference frequency is measured twice before the sweep, and the second reading is used. Before, it was a
#   single reading, just after turning the generator on.
# - An overflow of the meter (9.9e37) is shown as "overflow" and not drawn. Before, it was about +700 dB.
# - SIM = 1 simulates an amplifier (gain 8, -3 dB at 15 Hz and 40 kHz) and measures it as the meter. Before it only
#   drew a fixed curve and needed scipy.
# - EXPORT works before measuring (with a message) and asks for the name of the file. The columns are id, freq, vout,
#   db, amplitude, reference and label (before, "vca" had the dB).
# - QUIT closes the program and turns the VFD display back on. Before, it opened another window.
# - CLEAR no longer creates a new plot each time. Each curve is one line that is updated: before, each measured point
#   added a new line and a new mouse handler.
# - Moving the mouse no longer changes the data, and its text no longer says "% dB".
# - Y axis: max and min in dB, with round steps that include 0 dB. Before, "Y scale increase/decrease" were added to
#   the max and min of the curves, and the numbers were not round.
# - New layout, as thd_vs_power.py: fields on the left, buttons at the bottom, and the plot and the text of the mouse
#   use the rest of the window, which starts maximized. Ports for Linux and Windows. Darker colors in the text of
#   the mouse, so curve 0 can be read.
# New:
# - Default amplitude 0.3 Vrms, well under clipping. In Vrms or Vpp.
# - "0 dB reference": a frequency (1000 Hz by default, editable) or the input signal (the real gain of the amplifier).
#   All the curves on the plot have the same kind of reference.
# - Min and max frequency, from 10 Hz to 20 kHz.
# - "max value in Y axis" and "min value in Y axis" change the axis as soon as they are typed. If a curve does not fit,
#   they are widened to multiples of 3 dB.
# - Label for each curve, in the legend, the text of the mouse and the CSV. The legend shows amplitude and reference.
# - Up to 6 curves. Buttons IMPORT and DELETE, with a window to choose the curves, and help window ("?").

# CHANGES - 2026-12-24 (simulation)
# - With SIM = 1, "SIMULATION" in red to the right of the title, so simulated data is not taken as real.
