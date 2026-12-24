# some config
PORT_LINUX = '/dev/ttyUSB0'
PORT_WINDOWS = 'COM3' # see the number in the Device Manager, Ports (COM & LPT)
SIM = 0
DEBUG = 1
DISPLAY = 0 # display on or off
DEFAULT_HARMONIC = 2 # default harmonic to measure with 'Single harmonic'
DEFAULT_QTY_HARM = 8 # default number of harmonics to use for THD measurement of each freq.
DEFAULT_VIN_MIN = 0.01
DEFAULT_VIN_MAX = 1.5
DEFAULT_POINTS = 40
DEFAULT_LOAD_IMPEDANCE = 8
DEFAULT_MAXY = 5 # default max value for Y axis in %
THD_LOG = 1 # THD axis logarithmic (1) or linear from 0 (0), at start. The check "THD log" changes it
DEFAULT_FREQ = 1000
DEFAULT_MAX_THD = 10 # in %. The sweep stops if the measured value is higher
SETTLE_TIME = 0.3 # in seconds, between changing the amplitude and measuring, so the amplifier can settle
MAX_VIN = 2 # in Vrms. Safety limit for the output of the generator
VPP_PER_VRMS = 2 * 2 ** 0.5 # only for a sine wave
MAX_POINTS = 500
MAX_CURVES = 6 # curves that can be drawn together. Each one needs a color in colors and colors_det
MAX_LABEL = 30 # characters of the label of a curve
MAX_HARM = 64 # highest harmonic that the meter can measure...
MAX_HARM_FREQ = 50000 # ...and its highest frequency, in Hz
MODE_THD, MODE_THDN, MODE_SINGLE = 0, 1, 2 # values of the radio buttons
OVERFLOW = 9e37 # the meter sends 9.9e37 when it has no valid value
SIM_INTERVAL = 0.1 # in seconds, time between simulated measurements. Only used on sim.
POLL_TIME = 50 # in ms. How often the window looks for new results
COMMAND_WAIT = 0.05 # in seconds, after each command that has no answer, so the meter does not lose the next one.
                    # Do not lower it: with 0.02 the real meter lost commands and stopped answering
# max time without receiving anything from the meter, in seconds
TIMEOUT_CONNECT = 5
TIMEOUT = 15

#TODO:
#test case in which you change points in range between two different measurements

#SOURCE:
#https://download.tek.com/manual/2015-900-01(F-Aug2003)(User).pdf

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
from matplotlib.ticker import AutoMinorLocator, LogLocator, NullFormatter, ScalarFormatter
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

PORT = PORT_WINDOWS if sys.platform == 'win32' else PORT_LINUX

HELP_TEXT = """\
WHAT IT DOES
------------
Measures the distortion of an amplifier at different output powers.
The internal generator of the Keithley 2015 feeds the amplifier with a
sine wave that rises in steps, from the min to the max input signal. At
each step it waits 0.3 seconds for the amplifier to settle, and then the
meter reads the distortion and the voltage on the load:

   power = output Vrms ^ 2 / load impedance

CONNECTIONS
-----------
- Generator output (CH1) to the input of the amplifier.
- Meter input to the load resistor, at the output of the amplifier.
- RS-232 at 19200 baud, terminator CR, flow control NONE.
- Never connect the output of the amplifier without its load.

FIELDS
------
- Measure: THD only adds the harmonics. THD+N adds everything that is not
  the fundamental: harmonics, hum and noise. At low power the noise is
  larger compared with the signal, so THD+N rises there. Single harmonic
  is the level of only one harmonic, without noise.
- load impedance: value of the load resistor. Each curve keeps the
  impedance it was measured with.
- min / max input signal: range of the generator, in Vrms or Vpp. The
  unit is the same for both fields. The maximum allowed is 2 Vrms
  (5.657 Vpp). Start low with an amplifier that you do not know.
- points in input range: quantity of steps, equally spaced in voltage.
- input signal freq.: from 10 to 20000 Hz.
- number of harmonics: highest harmonic included in THD, from 2 to 64. With
  3, the harmonics 2 and 3 are added. It is disabled in THD+N, where it has
  no effect. The meter measures the harmonics up to 50 kHz: at a high
  frequency they are reduced to the ones up to there (6 at 8 kHz), and the
  message under the fields says so. The CSV has the number really used.
- harmonic: with Single harmonic, the same field is the harmonic to measure.
  With 3, only the 3rd one. The meter measures up to 50 kHz. To compare the
  2nd with the 3rd, make one curve of each. They are called H2 and H3.
  THD and Single harmonic keep their own value of this field.
- max value in Y axis: top of the distortion axis. It only changes the
  plot, not the measurement, and it is applied as soon as it is typed.
- stop if THD exceeds: safety limit. If a point is above it, the sweep
  ends and the generator is turned off. The points already measured are
  kept, including that one. It applies to the type selected, THD or THD+N.
  With Single harmonic it applies to the total THD, not to that harmonic.

  The limit acts after each reading is complete, not instantly. Use many
  points, so each step is small.
- label: optional text to identify the curve, for example left channel. It
  is shown in the legend, in the text of the mouse and in the exported file.
  Write it before RUN. Up to 30 characters.

BUTTONS
-------
- QUIT: turns the generator off and exits. The X does the same.
- RUN: checks the fields, connects to the meter and starts the sweep.
- ABORT: interrupts the sweep and turns the generator off. Its points are
  discarded. The drawing stays until the next RUN.
- CLEAR: deletes all the curves.
- DELETE: deletes some of the curves. A window shows the drawn ones, to
  choose which ones, or "all". None is chosen at first. The curves that
  remain keep their order, but are numbered again from 0, with the colors
  of those numbers. Deleting all of them is the same as CLEAR.
- EXPORT: saves all the curves in a CSV file. Columns: id (number of the
  curve, as in the legend), vin and vout in Vrms, thd in %, impedance in
  ohms, type (THD, THD+N, or H2, H3... for a single harmonic), freq in Hz
  and harmonics (the highest one included in THD, or the one measured with
  Single harmonic. Empty for THD+N). In a single harmonic, thd is the level
  of that harmonic. label is the text entered for the curve. If the meter
  could not measure a value because it was out of range, it says "overflow".
- IMPORT: adds the curves of a file saved with EXPORT, so they can be seen
  and compared again. If the file has more than one curve, a window shows
  them, with their numbers in the file, to choose which ones to import, or
  "all". At first, all of them are chosen, or the first ones that fit.
  The file can have any number of curves: only up to 6 can be drawn, so
  choose which ones. If the list does not fit in the screen, it scrolls.
  They are added after the curves already drawn, up to 6, with new
  numbers, and their points can be read with the mouse as any other curve. Files of older versions, without the columns type, freq,
  harmonics and label, are accepted too: they are taken as THD.
  As after measuring, the input signal can not be changed until CLEAR.
  The top of the Y axis is the field "max value in Y axis": change it if
  the curves do not fit.

PLOT
----
- "max value in Y axis" changes the Y axis as soon as it is typed, also
  with curves already drawn. A value that is not valid is ignored until
  it is corrected.
- Up to 6 curves can be compared. After that, use CLEAR or DELETE.
- Below, the power. To the right, the distortion, up to "max value in Y
  axis". The check "THD log", at the bottom right, chooses its scale:
  - on: logarithmic, from the whole decade under the lowest distortion of
    the curves (0.01 %, 0.001 %...). Small and large distortions can be
    read, and a THD that doubles always rises the same height.
  - off: linear, from 0.
  It only changes the plot, so it can be changed at any moment.
- The input signal of each curve is in the text under the plot.
- All the curves have the same input signal: after the first one, its min
  and max can not be changed. CLEAR enables them again.
- The legend shows the number of each curve, and what it was measured
  with: THD or THD+N, load impedance and frequency.
- The power axis adjusts itself to all the curves while measuring.
- Move the mouse over the plot, when it is not measuring, to see the input
  signal, the power and the distortion of each curve at that power. They
  are the ones of the closest measured point, so the power is not exactly
  the one of the mouse. With more points it is closer.
- cursor: position of the mouse: power and distortion.

MESSAGES
--------
- "The generator could not be turned off": the meter did not confirm it.
  Turn it off on the meter before touching the amplifier.
- "No answer from the meter": nothing arrived in 15 seconds.

CHECKS ON THE BOTTOM RIGHT
--------------------------
- THD log: distortion axis logarithmic (on, the default) or linear from 0
  (off). THD_LOG at the top of the program sets it at start.
- debug: prints on the terminal what is sent to and received from the meter.
- VFD display: turns the display of the meter on or off. It is always
  turned back on when exiting.

SETTINGS
--------
At the top of the program: serial port (PORT_LINUX and PORT_WINDOWS),
SETTLE_TIME, the wait before each measurement, and SIM = 1 to try the
program without the meter, with a simulated amplifier of about 10 W. Then the title shows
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
        self.labels = [] # text entered by the user for each curve
        self.types = [] # type of each curve: THD, THD+N, or H2, H3... for a single harmonic
        self.lines = [] # one line for each curve
        self.aborted_line = None # drawing of an aborted sweep. It stays until the next RUN
        self.help_window = None

        self.running = False            # a sweep is in progress
        self.closing = False            # the window was closed while measuring
        self.connected = False
        self.worker = None              # measuring thread, the only one that uses the port while running
        self.stop_event = threading.Event()
        self.abortable = False          # True while ABORT can interrupt the communication
        self.completed = False          # the sweep reached its last point, or the limit of THD
        self.limit_text = None          # why the sweep stopped, if it was because of the limit of THD
        self.harm_note = ""             # if the harmonics were reduced to the ones up to 50 kHz
        self.results = queue.Queue()    # thread -> window: measurements
        self.cmd_queue = queue.Queue()  # window -> thread: commands to send between measurements
        self.worker_error = None        # (title, message) if the thread ended because of an error
        self.siggen_maybe_on = False    # the generator could not be turned off

        # setup UI
        self.colors=['whitesmoke', 'crimson', 'deepskyblue', 'limegreen', 'orange', 'magenta'] # on the black plot
        self.colors_det=['#606060', 'crimson', 'blue', 'darkgreen', '#c06000', 'darkmagenta'] # in the text of the mouse
        self.str_title = StringVar()
        #self.window['bg'] = 'silver'

        # title
        self.lbl_title = Label(window, textvariable=self.str_title, fg='#1C5AAC', font=('Courier New', 24, 'bold'), background=self.window['bg'])
        self.lbl_title.pack(ipady=10, expand=False, side=TOP)
        if SIM: # so simulated data is not taken as real
            Label(window, text="SIMULATION", fg='red', font=('Courier New', 24, 'bold'), background=self.window['bg']).place(in_=self.lbl_title, relx=1, x=20, rely=0.5, anchor='w')

        # footer: buttons on the left, checks on the right. It is packed before the plot, so it is always visible
        footer = Frame(window, background=self.window['bg'])
        footer.pack(side=BOTTOM, fill=X, padx=10, pady=10)
        # fields on the left, and the plot uses the rest
        self.panel = Frame(window, background=self.window['bg'])
        self.panel.pack(side=LEFT, fill=Y, padx=(30, 0))

        # TYPE OF MEASUREMENT radio button
        top = Frame(self.panel, background=self.window['bg']) # on its own, so its texts do not widen the fields below
        top.grid(row=0, column=0, columnspan=3, sticky='w')
        self.lbl_measure = Label(top, text = "Measure:", width=17, anchor='w', font=('Courier New', 18), background=self.window['bg'])
        self.lbl_measure.pack(side=LEFT)
        self.rad_var = IntVar()
        self.rad_var.set(0) # THD
        self.rad_values = ["THD", "THD+N", "Single harmonic"]
        fr = Frame(top, background=self.window['bg'])
        fr.pack(side=LEFT)
        self.rad_thd = Radiobutton(fr, variable=self.rad_var, text=self.rad_values[0], value=0, font=('Courier New', 18), command=self.change_measurement_type, background=self.window['bg'], highlightthickness=0)
        self.rad_thd.pack(anchor='w')
        self.rad_thdn = Radiobutton(fr, variable=self.rad_var, text=self.rad_values[1], value=1, font=('Courier New', 18), command=self.change_measurement_type, background=self.window['bg'], highlightthickness=0)
        self.rad_thdn.pack(anchor='w')
        self.rad_single = Radiobutton(fr, variable=self.rad_var, text=self.rad_values[2], value=2, font=('Courier New', 18), command=self.change_measurement_type, background=self.window['bg'], highlightthickness=0)
        self.rad_single.pack(anchor='w')
        self.mode = MODE_THD # the one of the value now in the field of harmonics
        self.harm_values = {MODE_THD: str(DEFAULT_QTY_HARM), MODE_SINGLE: str(DEFAULT_HARMONIC)} # each one keeps its own

        # unit of min and max input signal. It is the same for both, so changing one combo changes the other
        self.vin_unit = 'Vrms' # unit of the values now in the entries
        self.str_vin_unit = StringVar()
        self.str_vin_unit.set(self.vin_unit)

        # fields. Each one creates its variable (str_...) and its entry (etr_...)
        self.add_field(1, 'load_impedance', "load impedance", DEFAULT_LOAD_IMPEDANCE, "ohms")
        self.add_field(2, 'vin_min', "min input signal", DEFAULT_VIN_MIN)
        self.cmb_vin_min_unit = self.add_vin_unit(2)
        self.add_field(3, 'vin_max', "max input signal", DEFAULT_VIN_MAX)
        self.cmb_vin_max_unit = self.add_vin_unit(3)
        self.add_field(4, 'points', "points in input range", DEFAULT_POINTS)
        self.add_field(5, 'freq', "input signal freq.", DEFAULT_FREQ, "Hz")
        self.add_field(6, 'harm_qty', "number of harmonics", DEFAULT_QTY_HARM)
        self.add_field(7, 'maxy', "max value in Y axis", DEFAULT_MAXY, "%")
        self.str_maxy.trace_add('write', lambda *args: self.change_maxy())
        self.add_field(8, 'max_thd', "stop if THD exceeds", DEFAULT_MAX_THD, "%")
        # label to identify the curve. It can be empty. It uses the whole row, because it is longer than the others
        row = Frame(self.panel, background=self.window['bg'])
        row.grid(row=9, column=0, columnspan=3, sticky='w', pady=6)
        Label(row, text="label", font=('Courier New', 18), width=8, anchor='w', background=self.window['bg']).pack(side=LEFT)
        self.etr_label = Entry(row, font=('Courier New', 18), width=25, validate='key',
                               validatecommand=(window.register(lambda text: len(text) <= MAX_LABEL), '%P'))
        self.etr_label.pack(side=LEFT)
        self.etr_load_impedance.focus_set()

        # details - input sweep
        self.str_details = StringVar()
        self.lbl_details = Label(self.panel, textvariable=self.str_details, font=('Courier New', 18), wraplength=460, justify='left', background=self.window['bg'])
        self.lbl_details.grid(row=10, column=0, columnspan=3, sticky='w', pady=(15, 0))

        # coordinates
        self.txt_coordinates = Text(window, bd=0, height=5, width=20, wrap="none", state="disabled", font=('Courier New', 18 if window.winfo_screenwidth() >= 1600 else 14), background=self.window['bg'])
        self.txt_coordinates.pack(side=BOTTOM, fill=X, padx=(90, 10))
        self.txt_coordinates.config(highlightthickness = 0, borderwidth=0)
        for d in self.colors_det:
            self.txt_coordinates.tag_configure(d, foreground=d)

        # VFD display
        fm = Frame(footer, background=self.window['bg'])
        self.lbl_display = Label(fm, text="VFD display", font=('Courier New', 12), wraplength=150, justify='left', background=self.window['bg'])
        self.chk_display_var = IntVar()
        self.chk_display = Checkbutton(fm, variable=self.chk_display_var, onvalue = 1, offvalue = 0, height=1, width = 1, font=('Courier New', 12), command=self.chk_display_click, background=self.window['bg'])
        if DISPLAY: self.chk_display.select()
        self.chk_display.pack(side=RIGHT)
        self.lbl_display.pack(side=RIGHT)
        # debug check
        self.lbl_debug = Label(fm, text="debug", font=('Courier New', 12), wraplength=150, justify='left', background=self.window['bg'])
        self.chk_debug_var = IntVar()
        self.chk_debug = Checkbutton(fm, variable=self.chk_debug_var, onvalue = 1, offvalue = 0, height=1, width = 1, font=('Courier New', 12), command=self.chk_debug_click, background=self.window['bg'])
        if DEBUG: self.chk_debug.select()
        self.chk_debug.pack(side=RIGHT)
        self.lbl_debug.pack(side=RIGHT)
        # THD axis logarithmic or linear. It only changes the plot, so it can be changed at any moment
        self.lbl_log = Label(fm, text="THD log", font=('Courier New', 12), wraplength=150, justify='left', background=self.window['bg'])
        self.chk_log_var = IntVar(value=THD_LOG)
        self.chk_log = Checkbutton(fm, variable=self.chk_log_var, onvalue = 1, offvalue = 0, height=1, width = 1, font=('Courier New', 12), command=self.draw_curves, background=self.window['bg'])
        self.chk_log.pack(side=RIGHT, padx=(0, 15))
        self.lbl_log.pack(side=RIGHT)
        fm.pack(side=RIGHT)

        # buttons
        self.but_quit = Button(footer, text="QUIT", command=self.quit, font=('Courier New', 18))
        self.but_quit.pack(side=LEFT, padx=(0, 15))
        self.but_start = Button(footer, text=" RUN ", command=self.change_state, font=('Courier New', 18))
        self.but_start.pack(side=LEFT, padx=(0, 15))
        self.but_clear = Button(footer, text="CLEAR", command=self.clear, font=('Courier New', 18))
        self.but_clear.pack(side=LEFT, padx=(0, 15))
        self.but_export = Button(footer, text="EXPORT", command=self.export, font=('Courier New', 18))
        self.but_export.pack(side=LEFT, padx=(0, 15))
        self.but_import = Button(footer, text="IMPORT", command=self.import_csv, font=('Courier New', 18))
        self.but_import.pack(side=LEFT, padx=(0, 15))
        self.but_delete = Button(footer, text="DELETE", command=self.delete_curves, font=('Courier New', 18))
        self.but_delete.pack(side=LEFT, padx=(0, 15))
        self.but_help = Canvas(footer, width=36, height=36, highlightthickness=0, cursor='hand2', background=self.window['bg'])
        self.but_help.create_oval(2, 2, 34, 34, fill='#1C5AAC', outline='')
        self.but_help.create_text(18, 18, text='?', fill='white', font=('Courier New', 18, 'bold'))
        self.but_help.bind('<Button-1>', self.show_help)
        self.but_help.pack(side=LEFT)

        self.plot()
        self.change_measurement_type() # title and name of the Y axis
        #end of ui


        self.measurement = pd.DataFrame(columns = ['id', 'vin', 'vout', 'thd', 'impedance', 'type', 'freq', 'harmonics', 'label'])

    def add_field(self, row, name, text, default, unit=''):
        """One row of the panel: name, entry and unit"""
        label = Label(self.panel, text=text, font=('Courier New', 18), background=self.window['bg'])
        label.grid(row=row, column=0, sticky='w', pady=6)
        var = StringVar()
        var.set(default)
        entry = Entry(self.panel, textvariable=var, font=('Courier New', 18), width=6)
        entry.grid(row=row, column=1, padx=8)
        if unit: Label(self.panel, text=unit, font=('Courier New', 18), background=self.window['bg']).grid(row=row, column=2, sticky='w')
        setattr(self, 'lbl_' + name, label)
        setattr(self, 'str_' + name, var)
        setattr(self, 'etr_' + name, entry)

    def add_vin_unit(self, row):
        combo = ttk.Combobox(self.panel, values=['Vrms', 'Vpp'], textvariable=self.str_vin_unit, font=('Courier New', 18), width=4, state='readonly')
        combo.grid(row=row, column=2, sticky='w')
        combo.bind('<<ComboboxSelected>>', self.change_vin_unit)
        return combo

    def show_help(self, event=None):
        if self.help_window and self.help_window.winfo_exists():
            self.help_window.lift()
            return
        self.help_window = Toplevel(self.window)
        self.help_window.title("Help - Keithley 2015 THD vs Power")
        self.help_window.transient(self.window)
        txt = Text(self.help_window, font=('Courier New', 12), width=78, height=40, padx=15, pady=15)
        txt.insert('1.0', HELP_TEXT)
        txt.config(state='disabled')
        Button(self.help_window, text="CLOSE", command=self.help_window.destroy, font=('Courier New', 14)).pack(side=BOTTOM, pady=10)
        bar = Scrollbar(self.help_window, command=txt.yview)
        bar.pack(side=RIGHT, fill=Y)
        txt.config(yscrollcommand=bar.set)
        txt.pack(side=LEFT, fill=BOTH, expand=True)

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
            # the same order as the version of 2024, that worked with the real meter: the display before *RST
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

    # the meter only works in Vrms
    def vin_vrms(self, text):
        """Value of an input signal entry in Vrms. Raises ValueError if it is not valid"""
        value = self.number(text)
        if self.vin_unit == 'Vpp': value /= VPP_PER_VRMS
        value = round(value, 3)
        if not 0 < value <= MAX_VIN: raise ValueError("out of limits")
        return value

    def number(self, text):
        return float(text.replace(',', '.'))

    def change_maxy(self):
        """The Y axis follows the field while it is typed. Values that are not valid yet (empty, 0, "0.") are
        ignored, and RUN checks the field as before"""
        if not hasattr(self, 'ax'): return # the plot does not exist yet
        try:
            maxy = self.number(self.str_maxy.get())
        except ValueError:
            return
        if not 0 < maxy <= 100: return
        self.set_yaxis(maxy)
        self.draw_curves()

    def change_vin_unit(self, event=None):
        """Convert both entries, so the real amplitudes do not change with the unit"""
        unit = self.str_vin_unit.get()
        event.widget.selection_clear()
        if unit == self.vin_unit: return
        for var in (self.str_vin_min, self.str_vin_max):
            try:
                value = self.number(var.get())
                value = value * VPP_PER_VRMS if unit == 'Vpp' else value / VPP_PER_VRMS
                var.set('%g' % round(value, 3))
            except ValueError:
                pass # not a number: RUN will report it
        self.vin_unit = unit

    def read_params(self):
        """Check and collect what the sweep needs, because the thread must not touch the window.
        Returns None if something is not valid, before sending anything to the meter"""
        limit = "%g Vrms (%.3f Vpp)" % (MAX_VIN, MAX_VIN * VPP_PER_VRMS)
        mode = int(self.rad_var.get())
        fields = [ # name, title, entry, conversion, condition, what is valid
            ('impedance', "Load impedance", self.etr_load_impedance, self.number, lambda v: 0 < v <= 10000,
             "a number greater than 0, up to 10000 ohms"),
            ('vin_min', "Min input signal", self.etr_vin_min, self.vin_vrms, lambda v: True,
             "a number greater than 0, up to " + limit),
            ('vin_max', "Max input signal", self.etr_vin_max, self.vin_vrms, lambda v: True,
             "a number greater than 0, up to " + limit),
            ('points', "Points in input range", self.etr_points, int, lambda v: 2 <= v <= MAX_POINTS,
             "a whole number between 2 and %d" % MAX_POINTS),
            ('freq', "Input signal frequency", self.etr_freq, self.number, lambda v: 10 <= v <= 20000,
             "a number between 10 and 20000 Hz"),
            ('harm', "Harmonic" if mode == MODE_SINGLE else "Number of harmonics", self.etr_harm_qty, int,
             lambda v: 2 <= v <= MAX_HARM, "a whole number between 2 and %d" % MAX_HARM),
            ('maxy', "Max value in Y axis", self.etr_maxy, self.number, lambda v: 0 < v <= 100,
             "a number greater than 0, up to 100 %"),
            ('max_thd', "THD limit", self.etr_max_thd, self.number, lambda v: 0 < v <= 100,
             "a number greater than 0, up to 100 %"),
        ]
        p = {'mode': mode}
        for name, title, entry, convert, valid, text in fields:
            if name == 'harm' and mode == MODE_THDN: continue # the field is disabled, because it has no effect
            try:
                p[name] = convert(entry.get())
                if not valid(p[name]): raise ValueError("out of limits")
            except ValueError:
                messagebox.showerror(title, "%s must be %s." % (title, text))
                entry.focus_set()
                return None
        if p['vin_min'] >= p['vin_max']:
            messagebox.showerror("Input signal", "The max input signal must be greater than the min input signal.")
            self.etr_vin_max.focus_set()
            return None
        if mode == MODE_SINGLE and p['harm'] * p['freq'] > MAX_HARM_FREQ:
            messagebox.showerror("Harmonic", "The harmonic %d of %g Hz is at %g Hz, and the meter only measures up to %d Hz."
                                 % (p['harm'], p['freq'], p['harm'] * p['freq'], MAX_HARM_FREQ))
            self.etr_harm_qty.focus_set()
            return None
        # highest harmonic for the THD of the meter. With a single harmonic, that THD is only for the safety limit
        p['top_harm'] = p['harm'] if mode == MODE_THD else max(self.thd_harmonics(), p.get('harm', 2))
        # the meter measures the harmonics up to MAX_HARM_FREQ: at high frequencies, fewer
        allowed = max(2, int(MAX_HARM_FREQ // p['freq']))
        p['harm_note'] = ""
        if p['top_harm'] > allowed:
            if mode == MODE_THD:
                p['harm_note'] = " (%d harmonics: up to 50 kHz)" % allowed
                p['harm'] = allowed
            p['top_harm'] = max(allowed, p['harm'] if mode == MODE_SINGLE else 2)
        p['name'] = 'H%d' % p['harm'] if mode == MODE_SINGLE else self.rad_values[mode] # in the legend, the mouse...
        p['label'] = ' '.join(self.etr_label.get().split())
        # always the requested quantity of points, and the last one is exactly the max input signal
        p['vin'] = [round(float(v), 4) for v in np.linspace(p['vin_min'], p['vin_max'], p['points'])]
        return p

    def thd_harmonics(self):
        """Number of harmonics of THD when another type is selected. It may have been left with an invalid value"""
        try:
            value = int(self.harm_values[MODE_THD])
        except ValueError:
            return DEFAULT_QTY_HARM
        return value if 2 <= value <= MAX_HARM else DEFAULT_QTY_HARM

    #enable en setup internal SIG GEN
    def enable_siggen(self, p):
        """The same commands and order as thd.py, that works with the real meter: the generator is configured and
        turned on before setting up the distortion function"""
        if DEBUG: print("Setting up internal SIGGEN")
        self.send_cmd(':OUTP:FREQ %s' % self.short(p['freq'])) #;set frequency in Hz
        self.send_cmd(':OUTP:IMP HIZ') #;set high impedance source
        self.send_cmd(':OUTP:AMPL %s' % self.short(p['vin'][0])) #;set amplitude in Vrms, the one of the first point
        self.send_cmd(':OUTP:CHAN2 ISINE') #;select inverted sine
        self.send_cmd(':OUTP ON') #;turn on source

    def set_siggen_amp(self, amp):
        """Change the amplitude. The generator is already on"""
        if DEBUG: print("Setting SIGGEN amplitude to %s" % amp)
        self.send_cmd(':OUTP:AMPL %s' % self.short(amp)) #;set amplitude in Vrms

    def short(self, value):
        """Number without zeros at the end, as the version of 2024 sent it: 0.2, 1000"""
        return ('%.4f' % value).rstrip('0').rstrip('.')

    def setup_thd_measurement(self, p):
        if DEBUG: print("setup THD measurement")
        self.send_cmd(':SENS:FUNC \'DIST\'')
        self.send_cmd(':SENS:DIST:TYPE ' + ('THDN' if p['mode'] == MODE_THDN else 'THD'))
        self.send_cmd(':SENS:DIST:HARM ' + "{0:02d}".format(p['top_harm']))
        self.send_cmd(':UNIT:DIST PERC')
        self.send_cmd(':SENS:DIST:SFIL NONE')
        self.send_cmd(':SENS:DIST:RANG:AUTO ON')
        self.send_cmd(':SENS:DIST:FREQ:AUTO ON')

    def measure_thd(self, p):
        """As thd.py: unit, and then one reading"""
        if DEBUG: print("measure THD")
        self.send_cmd(':UNIT:DIST PERC')
        # return dist in percent
        res = float(self.send_cmd(':READ?'))
        res = float(format(res, '.3f'))
        if DEBUG: print("% dist: " + str(res))
        return res

    def measure_harmonic(self, harm):
        """Level of one harmonic, in % of the fundamental. As thd.py: a reading in dB, and then the harmonic"""
        self.send_cmd(':UNIT:DIST DB')
        self.send_cmd(':READ?')
        res = self.db_to_percent(float(self.send_cmd(':SENS:DIST:HARM:MAGN? {h:02d},{h:02d}'.format(h=harm))))
        res = float(format(res, '.4f'))
        if DEBUG: print("%% harmonic %d: %s" % (harm, res))
        return res

    def db_to_percent(self, db):
        return db if db >= OVERFLOW else 100 * 10 ** (db / 20)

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

    def change_measurement_type(self):
        mode = int(self.rad_var.get())
        # the same field is the number of harmonics of THD, or which one is measured with Single harmonic
        if mode != self.mode:
            if self.mode in self.harm_values: self.harm_values[self.mode] = self.str_harm_qty.get()
            self.mode = mode
            self.str_harm_qty.set(self.harm_values.get(mode, self.harm_values[MODE_THD]))
        self.lbl_harm_qty.config(text = "harmonic" if mode == MODE_SINGLE else "number of harmonics")
        self.etr_harm_qty.config(state = 'disabled' if mode == MODE_THDN else 'normal')
        self.str_title.set("Keithley 2015 - %s vs Power" % self.rad_values[int(self.rad_var.get())])
        if not self.types: self.set_ylabel()

    def set_ylabel(self):
        """Name of what is drawn. Both, if there are curves of THD and of THD+N"""
        types = sorted(set(self.types)) or [self.rad_values[int(self.rad_var.get())]]
        self.ax.set_ylabel('%s, %%' % ' / '.join(types), fontsize=20, loc='center')
        self.canvas.draw_idle()

    def text(self, value, decimals):
        """Number as text. The meter sends 9.9e37 when the value is out of range"""
        if value >= OVERFLOW: return 'overflow'
        return format(value, decimals) if decimals else str(float(value))

    def export(self):
        if not len(self.measurement):
            messagebox.showerror("Export error", "No data to export")
            return
        # it asks before overwriting an existing file
        name = filedialog.asksaveasfilename(parent=self.window, title="Export", initialfile='thd_power.csv',
                                            defaultextension='.csv', filetypes=[("CSV file", "*.csv")])
        if not name: return # cancelled
        try:
            table = self.measurement.copy()
            for column in ('vout', 'thd'): table[column] = [self.text(v, '') for v in table[column]]
            table.to_csv(name, index=False)
        except OSError as e:
            messagebox.showerror("Export error", "Could not write the file. Is it open in another program?\n\n%s" % e)
        else:
            messagebox.showinfo("Export", "Export completed - %s" % name)

    def clear(self):
        self.txt_coordinates.config(state='normal')
        self.txt_coordinates.delete('1.0', END)
        self.txt_coordinates.config(state='disabled')
        self.measurement = pd.DataFrame(columns = ['id', 'vin', 'vout', 'thd', 'impedance', 'type', 'freq', 'harmonics', 'label'])
        self.plots = 0 # number of plots done. can be up to MAX_CURVES
        self.set_controls(True) # the input signal can be changed again
        self.remove_aborted()
        for line in self.lines: line.remove()
        self.lines = []
        self.types = []
        self.labels = []
        self.str_details.set("")
        self.draw_curves()
        self.show_legend()
        self.set_ylabel()

    def remove_aborted(self):
        """Remove the drawing of an aborted sweep"""
        if self.aborted_line: self.aborted_line.remove()
        self.aborted_line = None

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
        for c in (self.etr_load_impedance, self.etr_points, self.etr_maxy, self.etr_max_thd, self.etr_freq, self.etr_label,
                  self.rad_thd, self.rad_thdn, self.rad_single, self.but_clear, self.but_export, self.but_import, self.but_delete):
            c.config(state = state)
        self.etr_harm_qty.config(state = 'disabled' if self.mode == MODE_THDN else state) # no effect in THD+N
        # all the curves must have the same input signal: once there is one, it can not be changed until CLEAR
        vin = enabled and not self.plots
        for c in (self.etr_vin_min, self.etr_vin_max):
            c.config(state = 'normal' if vin else 'disabled')
        for c in (self.cmb_vin_min_unit, self.cmb_vin_max_unit):
            c.config(state = 'readonly' if vin else 'disabled')

    def start(self):
        if self.plots == MAX_CURVES:
            self.str_details.set("Please clear plot before making a new measurement")
            return
        params = self.read_params()
        if params is None: return
        if not SIM and not self.start_serial(): return

        # add the points of this sweep to the data structure
        new = pd.DataFrame({'id': float(self.plots), 'vin': params['vin'], 'vout': np.nan, 'thd': np.nan,
                            'impedance': params['impedance'], 'type': params['name'],
                            'freq': params['freq'],
                            # the number of harmonics has no effect in THD+N, so it is empty there
                            'harmonics': str(params.get('harm', '')), 'label': params['label']})
        self.measurement = pd.concat([self.measurement, new], ignore_index=True) if self.plots else new

        # one line for this curve. Each new point is added to it
        self.remove_aborted()
        self.types.append(params['name'])
        self.labels.append(params['label'])
        self.add_line(params['impedance'], params['freq'])
        self.lines[-1].points = new.iloc[:0] # nothing measured yet
        self.draw_curves()
        self.set_yaxis(params['maxy'])
        self.set_ylabel()
        self.show_legend()

        self.running = True
        self.but_start['text'] = "ABORT"
        self.set_controls(False)
        self.completed = False
        self.limit_text = None
        self.harm_note = params['harm_note']
        self.worker_error = None
        self.siggen_maybe_on = False
        self.results = queue.Queue()
        self.cmd_queue = queue.Queue()
        self.stop_event.clear()
        self.worker = threading.Thread(target=self.measure_loop, args=(params,), daemon=True)
        self.worker.start()
        self.poll()

    def add_line(self, impedance, freq):
        """Line of the curve number self.plots, with its text in the legend. Its type and label are already in the lists"""
        label = "%d: %s, %g ohms" % (self.plots, self.types[-1], impedance)
        if freq == freq: label += ", %g Hz" % freq # an old file has no frequency (nan)
        if self.labels[-1]: label += ", " + self.labels[-1].replace('$', r'\$') # matplotlib takes $ as a formula
        self.lines += self.ax.plot([], [], color=self.colors[self.plots], label=label)

    def import_csv(self):
        """Add the curves of a file saved with EXPORT. Files of older versions, without the columns type, freq,
        harmonics and label, are accepted too"""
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
        self.remove_aborted()
        for points in curves:
            first = points.iloc[0]
            points['id'] = float(self.plots)
            self.measurement = pd.concat([self.measurement, points], ignore_index=True) if len(self.measurement) else points
            self.types.append(first['type'])
            self.labels.append(first['label'])
            self.add_line(first['impedance'], first['freq'])
            self.lines[-1].points = points.reset_index(drop=True)
            self.plots += 1
        # the Y axis, with the max value of its field, as RUN does
        try:
            maxy = self.number(self.etr_maxy.get())
            if 0 < maxy <= 100: self.set_yaxis(maxy)
        except ValueError:
            pass
        self.draw_curves()
        self.set_ylabel()
        self.show_legend()
        self.set_controls(True) # the input signal is locked, as after measuring a curve
        self.str_details.set("Imported %d curve%s" % (len(curves), '' if len(curves) == 1 else 's'))

    def curve_text(self, points):
        """Description of a curve of a file, with its number in the file"""
        first = points.iloc[0]
        text = "%g: %s, %g ohms" % (first['id'], first['type'], first['impedance'])
        if first['freq'] == first['freq']: text += ", %g Hz" % first['freq'] # an old file has no frequency (nan)
        if first['label']: text += ", " + first['label']
        return text + " (%d points)" % len(points)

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
        types, labels = self.types, self.labels
        for line in self.lines: line.remove()
        self.lines, self.types, self.labels, self.plots = [], [], [], 0
        tables = []
        for line in keep:
            i = int(line.points['id'].iloc[0])
            points = line.points.copy()
            points['id'] = float(self.plots)
            tables.append(points)
            self.types.append(types[i])
            self.labels.append(labels[i])
            first = points.iloc[0]
            self.add_line(first['impedance'], first['freq']) # its new number and color
            self.lines[-1].points = points.reset_index(drop=True)
            self.plots += 1
        self.measurement = pd.concat(tables, ignore_index=True)
        self.txt_coordinates.config(state='normal')
        self.txt_coordinates.delete('1.0', END)
        self.txt_coordinates.config(state='disabled')
        self.draw_curves()
        self.set_ylabel()
        self.show_legend()
        self.set_controls(True)
        self.str_details.set("Deleted %d curve%s" % (len(chosen), '' if len(chosen) == 1 else 's'))

    def read_csv(self, name):
        """Curves of a file of EXPORT, as a list of tables with the columns of self.measurement. ValueError if the
        file is not valid"""
        table = pd.read_csv(name, dtype=str, keep_default_na=False)
        missing = [c for c in ('id', 'vin', 'vout', 'thd', 'impedance') if c not in table.columns]
        if missing: raise ValueError("It is not a file of EXPORT. Missing columns: " + ', '.join(missing))
        for column, default in (('type', 'THD'), ('freq', ''), ('harmonics', ''), ('label', '')):
            if column not in table.columns: table[column] = default
        def number(row, column, empty_ok=False):
            text = table.at[row, column].strip()
            if text == 'overflow' and column in ('vout', 'thd'): return OVERFLOW
            if text == '' and empty_ok: return np.nan
            try:
                value = float(text)
            except ValueError:
                raise ValueError("Line %d: the column %s is not a number: '%s'" % (row + 2, column, text)) # line 1 has the names
            if not np.isfinite(value): raise ValueError("Line %d: the column %s is not a number: '%s'" % (row + 2, column, text))
            if column == 'impedance' and value <= 0: raise ValueError("Line %d: the impedance must be greater than 0" % (row + 2))
            return value
        rows = []
        for row in range(len(table)):
            rows.append({'id': number(row, 'id'), 'vin': number(row, 'vin'),
                         'vout': number(row, 'vout', True), 'thd': number(row, 'thd', True),
                         'impedance': number(row, 'impedance'), 'type': table.at[row, 'type'].strip() or 'THD',
                         'freq': number(row, 'freq', True), 'harmonics': table.at[row, 'harmonics'].strip(),
                         'label': ' '.join(table.at[row, 'label'].split())})
        data = pd.DataFrame(rows, columns=self.measurement.columns).dropna(subset=['vout', 'thd'])
        if data.empty: raise ValueError("The file has no measured points.")
        # each curve in the order of the file
        return [data.loc[data['id'] == i].copy() for i in pd.unique(data['id'])]

    def poll(self):
        """Runs every POLL_TIME ms while measuring. Only redraws if there is something new"""
        finished = not self.worker.is_alive() # check before emptying the queue, so nothing is lost
        try:
            while not self.results.empty(): self.show_result(*self.results.get())
        except Exception:
            traceback.print_exc() # an error when drawing must not prevent ABORT and QUIT from working
        if finished: self.finish()
        else: self.window.after(POLL_TIME, self.poll)

    def show_result(self, vin, vout=None, thd=None):
        if vout is None: # the point is going to be measured
            if not self.stop_event.is_set(): self.str_details.set("Measuring %s at " % self.types[-1] + format(vin, ".4f") + " Vrms input" + self.harm_note)
            return
        # save measured data
        cond = (self.measurement['id'] == self.plots) & (self.measurement['vin'] == vin)
        self.measurement.loc[cond, 'vout'] = vout
        self.measurement.loc[cond, 'thd'] = thd
        df = self.measurement.loc[self.measurement['id'] == self.plots]
        self.lines[-1].points = df.dropna(subset=['thd'])
        self.draw_curves()

    def finish(self):
        """The thread has ended: last point measured, ABORT, window closed or an error"""
        self.running = False
        self.but_start.config(text = " RUN ", state = 'normal')
        if self.completed: self.plots += 1
        self.set_controls(True)
        if self.completed:
            # if it stopped because of the limit of THD, remove the points that were not measured
            self.measurement = self.measurement.dropna(subset=['thd']).reset_index(drop=True)
            self.str_details.set((self.limit_text or "DONE") + self.harm_note)
        else:
            # remove points from aborted measurements
            self.measurement = self.measurement.loc[self.measurement['id'] != self.plots].reset_index(drop=True)
            self.aborted_line = self.lines.pop()
            self.types.pop()
            self.labels.pop()
            self.str_details.set("ABORTED")
        if DEBUG: print(self.measurement)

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
    def measure_loop(self, p):
        try:
            self.abortable = True
            if not SIM:
                self.enable_siggen(p)
                self.setup_thd_measurement(p)
            else:
                # simulated amplifier. It changes a little in each sweep, so the curves are different
                gain = 8 * np.random.uniform(0.85, 1.15)
                clip = 9 * np.random.uniform(0.85, 1.1) # output Vrms where it clips. 9 Vrms are 10 W with 8 ohms
                slope = 0.25 * np.random.uniform(0.7, 1.5) # how fast THD rises before clipping
            # for each input signal, measure THD and send it to the window
            for vin in p['vin']:
                while not self.cmd_queue.empty(): self.send_cmd(self.cmd_queue.get())
                self.results.put((vin,))
                if DEBUG: print("Measuring %s at " % p['name'], format(vin, ".4f") , " Vrms input")
                if SIM:
                    if self.stop_event.wait(SIM_INTERVAL): raise Stopped()
                    ideal = vin * gain
                    vout = ideal / (1 + (ideal / clip) ** 8) ** (1 / 8)
                    # THD rises slowly with the level, and fast when it clips. Plus a small random variation
                    clipping = 8 * (ideal / vout - 1)
                    thd = (0.2 + slope * vout + clipping) * np.random.uniform(0.98, 1.02)
                    value = thd
                    if p['mode'] == MODE_SINGLE:
                        # nearly all 2nd harmonic, and the 3rd one grows when it clips
                        h3 = min(0.1 * thd + 0.7 * clipping, 0.9 * thd)
                        value = {2: (thd ** 2 - h3 ** 2) ** 0.5, 3: h3}.get(p['harm'], 0.1 * thd / p['harm'])
                else:
                    # the first point already has its amplitude, set before the distortion function, as thd.py does
                    if vin != p['vin'][0]: self.set_siggen_amp(vin)
                    if self.stop_event.wait(SETTLE_TIME): raise Stopped()
                    #get thd in %
                    thd = self.measure_thd(p)
                    #get vout in Vrms
                    vout = float(format(float(self.send_cmd(':SENS:DIST:RMS?')), '.6f'))
                    # what is drawn: THD, THD+N or a single harmonic
                    value = self.measure_harmonic(p['harm']) if p['mode'] == MODE_SINGLE else thd
                self.results.put((vin, vout, value))
                if not thd <= p['max_thd']: # safety limit. The generator is turned off below, in release_meter()
                    value = "overflow" if thd >= OVERFLOW else "%.2f %%" % thd
                    self.limit_text = "STOPPED: THD %s at %.3f Vrms" % (value, vin)
                    break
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

    def plot(self):
        """Create the figure. It is done only once"""
        self.fig = Figure(figsize=(6, 4), layout='constrained') # it grows with the window
        # on Windows the color is a system name (SystemButtonFace) that matplotlib does not know
        self.fig.set_facecolor([c / 65535 for c in self.window.winfo_rgb(self.window['bg'])])
        self.ax = ax = self.fig.add_subplot(111)
        ax.tick_params(labelsize=14)
        ax.set_facecolor('xkcd:black')
        # right axis: THD
        ax.yaxis.tick_right()
        ax.yaxis.set_label_position('right')
        ax.grid(which="both", axis='both', color='slategray', linestyle='--', linewidth=0.7)
        ax.tick_params(axis='y', which='minor', length=6, width=1, left=False, right=True)
        self.maxy = DEFAULT_MAXY
        self.fit_thd_axis([])

        self.canvas = FigureCanvasTkAgg(self.fig, master=self.window)
        self.canvas.mpl_connect('motion_notify_event', self.motion_hover)
        self.draw_curves()
        self.canvas.get_tk_widget().pack(side=TOP, fill=BOTH, expand=True)

    def set_log_axis(self, axis, set_lim, values):
        """Fit a logarithmic axis to the values. It starts exactly at the lowest one, so the lines start at the
        corner of the plot, and ends at 1, 2 or 5 (0.1, 0.2, 0.5, 1, 2, 5, 10...)"""
        steps = [float('%de%d' % (n, e)) for e in range(-10, 11) for n in (1, 2, 5)]
        low = min(values)
        high = min(s for s in steps if s >= max(values) and s > low)
        ticks = [s for s in steps if low <= s <= high]
        if len(ticks) > 13: ticks = [s for s in ticks if ('%e' % s)[0] == '1'] # more than 4 decades: only 0.1, 1, 10...
        if len(ticks) < 2: # number of the lowest value, without the ones that would be too close to it
            ticks = [low] + [t for t in ticks if np.log(t / low) > 0.05 * np.log(high / low)]
        axis.set_ticks(ticks, labels=['%.4g' % t for t in ticks])
        axis.set_minor_locator(LogLocator(subs=range(2, 10), numticks=50))
        axis.set_minor_formatter(NullFormatter())
        set_lim([low, high])

    def power(self, points):
        return points['vout'] ** 2 / points['impedance']

    def draw_curves(self):
        """Draw all the curves, and fit the axes"""
        if hasattr(self, 'txt_coordinates'): self.fit_coordinates() # after CLEAR or DELETE, fewer lines
        lines = self.lines + ([self.aborted_line] if self.aborted_line else [])
        for line in lines: line.set_data(self.power(line.points), line.points['thd'])
        power = [w for line in lines for w in line.get_xdata() if 1e-9 < w < 1e9] # without zeros and overflows
        self.ax.set_xscale('log')
        self.set_log_axis(self.ax.xaxis, self.ax.set_xlim, power or [0.1, 10])
        self.ax.set_xlabel('Power, W', fontsize=20, loc='center')
        self.fit_thd_axis(lines)
        self.canvas.draw_idle()

    def closest(self, points, x, y):
        """Measured point of a curve at the power where the mouse is. None if the curve has no points there"""
        with np.errstate(all='ignore'):
            screen = self.ax.transData.transform(np.column_stack([self.power(points), points['thd']]).astype(float))
        mouse = self.ax.transData.transform((x, y))
        dx = np.nan_to_num(np.abs(screen[:, 0] - mouse[0]), nan=np.inf)
        dy = np.nan_to_num(np.abs(screen[:, 1] - mouse[1]), nan=np.inf)
        power = self.power(points)
        if not power.min() <= x <= power.max() and dx.min() > 10: return None # in pixels
        # when the output clips, many points have almost the same power: of those, the closest in height
        return points.iloc[int(np.argmin(np.where(dx <= dx.min() + 3, dy, np.inf)))]


    def set_yaxis(self, maxy):
        """Top of the THD axis, from the field "max value in Y axis". The bottom depends on the curves"""
        self.maxy = maxy
        self.fit_thd_axis(self.lines + ([self.aborted_line] if self.aborted_line else []))

    def fit_thd_axis(self, lines):
        """THD axis, up to the max value of the field. Linear: from 0, with about 10 numbers. Logarithmic: from the
        whole decade under the lowest THD of the curves (0.01 % with no curves), with numbers at 1, 2 and 5 of each
        decade, and the max value"""
        top = self.maxy
        if not self.chk_log_var.get():
            self.ax.set_yscale('linear')
            # a single harmonic can need a much smaller scale than THD
            step = next((s for s in (0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5) if top <= 10 * s), 10)
            self.ax.yaxis.set_ticks(np.arange(0, top + step / 100, step))
            self.ax.yaxis.set_major_formatter(ScalarFormatter())
            self.ax.yaxis.set_minor_locator(AutoMinorLocator())
            self.ax.set_ylim([0, top])
            return
        self.ax.set_yscale('log', nonpositive='mask') # a 0 is not drawn
        values = [t for line in lines for t in line.points['thd'] if 0 < t < min(top, OVERFLOW / 10)]
        low = 10 ** np.floor(np.log10(min(values))) if values else 0.01
        low = max(low, 1e-4)
        if top / low < 10: low = 10 ** (np.floor(np.log10(top)) - 1) # at least a whole decade
        steps = [float('%de%d' % (n, e)) for e in range(-4, 3) for n in (1, 2, 5)]
        ticks = [t for t in steps if low * 0.9999 <= t < top * 0.9999]
        if len(ticks) > 12: ticks = [t for t in ticks if ('%e' % t)[0] == '1'] # many decades: only 0.01, 0.1, 1...
        if ticks and np.log(top / ticks[-1]) < 0.12 * np.log(top / low): ticks.pop() # too close to the max value
        ticks.append(top)
        self.ax.yaxis.set_ticks(ticks, labels=['%g' % t for t in ticks])
        self.ax.yaxis.set_minor_locator(LogLocator(subs=range(2, 10), numticks=50))
        self.ax.yaxis.set_minor_formatter(NullFormatter())
        self.ax.set_ylim([low, top])

    def show_legend(self):
        if self.lines:
            for size in (14, 12, 10, 8): # the largest one that fits in the plot
                legend = self.ax.legend(handles=self.lines, fontsize=size, loc='upper left') # the THD usually rises to the right
                legend.set_in_layout(False) # a long label must not make the plot smaller
                if legend.get_window_extent(self.canvas.get_renderer()).width < 0.95 * self.ax.get_window_extent().width: break
        elif self.ax.get_legend(): self.ax.get_legend().remove()

    def motion_hover(self, event):
        if self.measurement.empty: return
        if self.running: return
        if event.inaxes is not None:
            df = self.measurement
            y = format(event.ydata, '.3g') # 3 significant digits at any height, also with the logarithmic axis
            # of each curve, the point at the power where the mouse is
            rows = [(int(i), self.closest(d, event.xdata, event.ydata)) for i, d in df.groupby('id')]

            self.txt_coordinates.config(state='normal')
            self.txt_coordinates.delete('1.0', END)
            self.fit_coordinates()

            # on a small screen, with labels the lines only fit with a smaller font
            if self.window.winfo_screenwidth() < 1600: self.txt_coordinates.config(font=('Courier New', 11 if any(self.labels) else 14))
            for i, r in rows:
                color = self.colors_det[i]
                if r is None:
                    self.txt_coordinates.insert(END, "curve %d: no points at this power\n" % i, color)
                    continue
                p = r['vout'] ** 2 / r['impedance']
                self.txt_coordinates.insert(END, "input:")
                self.txt_coordinates.insert(END, "%s" % format(r['vin'], '.2f').rjust(6, " "), 'darkgreen')
                self.txt_coordinates.insert(END, " Vrms   power:")
                self.txt_coordinates.insert(END, "%s" % ('overflow' if r['vout'] >= OVERFLOW else format(p, '.3f')).rjust(7, " "), color)
                self.txt_coordinates.insert(END, " W      " + (self.types[i] + ":").ljust(6))
                # a single harmonic can be much lower than THD
                self.txt_coordinates.insert(END, "%s" % self.text(r['thd'], '.3f' if self.types[i][0] == 'H' else '.2f').rjust(6, " "), color)
                self.txt_coordinates.insert(END, " %")
                if self.labels[i]: self.txt_coordinates.insert(END, "   " + self.labels[i], color)
                self.txt_coordinates.insert(END, "\n")

            # power and THD where the mouse is
            self.txt_coordinates.insert(END, "cursor: (%s, %s)" % (format(event.xdata, '.3f'), y))
            self.txt_coordinates.config(state='disabled')

    def fit_coordinates(self):
        """Lines of the text of the mouse: one per curve and the cursor. At least 5, as with up to 4 curves, so the
        plot only gets lower with the 5th and 6th curves"""
        lines = max(5, len(self.lines) + 1)
        if int(self.txt_coordinates['height']) != lines: self.txt_coordinates.config(height=lines)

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


# CHANGES - 2026-12-18 (safety of the generator, and sweeps that could not start)
# - ABORT now turns the generator off. Before, it stayed on with the amplitude of the last point.
# - ABORT also interrupts the reading in progress, instead of waiting for the next point. RUN is available
#   again when the generator is already off. ABORT during the last point no longer aborts the next sweep.
# - Closing the window with the X, or with QUIT, while measuring: stops, turns the generator off, turns the
#   VFD display back on and exits. QUIT is now available while measuring.
# - If the meter stops answering for 15 s (TIMEOUT) the sweep ends with a message. Before, the program waited
#   forever. The measurements run in their own thread, so the window always responds.
# - At the end of every sweep, for any reason: ^X, :ABOR and :OUTP OFF (twice), and *OPC? to confirm that the
#   meter processed them. If it does not answer, a warning says that the generator may still be on.
# - The settings of the generator, with the amplitude of the first point, are sent twice before turning it on.
#   The default amplitude of the meter is 0.5 Vrms, more than the usual first point.
# - Max input signal limited to 2 Vrms (MAX_VIN), 5.657 Vpp. Comma and point are both valid as decimal separator.
# - Min and max input signal can be entered in Vrms or Vpp. The unit is the same for both, and changing it
#   converts the values. The meter, the plot and the exported file always use Vrms: Vrms = Vpp / 2.828.
# - The sweep always has the requested quantity of points and ends exactly at the max input signal. Before, the
#   rounding of the step could add a point above it (0.1 to 1.5 V with 25 points reached 1.5575 V).
# - It works with pandas 3, where DataFrame._append no longer exists. It also works with pandas 2.
# - All the fields are checked when clicking RUN, before sending anything. Before, an invalid value left the
#   window locked. Impedances with decimals are accepted.
# - The port is opened when clicking RUN, not when the program starts. If it fails, a message shows the cause.
# - The points of an aborted sweep are removed from the table, instead of being left as zeros. Its drawing
#   stays until the next RUN.
#
# CHANGES - 2026-12-18 (limit of THD)
# - New field "stop if THD exceeds", in %, 10 by default (DEFAULT_MAX_THD). Each point is compared as soon as it
#   is measured. If it is higher, or the meter sends an overflow, the sweep ends and the generator is turned off.
#   The limit applies to what is being measured: THD or THD+N.
# - The measured points are kept as a normal curve, including the one above the limit. The status line shows its
#   THD and its input signal.
# - The meter needs a complete reading to know the THD, so the limit acts after the reading, not instantly.
#
# CHANGES - 2026-12-18 (window, plot, export and help)
# - The power next to the mouse uses the impedance of each curve. Before, it was always calculated with 8 ohms.
# - Each curve keeps the impedance it was measured with. Before, a new sweep with another impedance also changed
#   the power of the previous curves.
# - The title, the Y axis and the text of the mouse say what was measured: THD or THD+N. With curves of both
#   types the Y axis says THD / THD+N.
# - The window opens maximized, the buttons are in a row at the bottom, and the plot uses the remaining space.
#   It no longer covers the title, the fields or EXPORT.
# - EXPORT asks for the name of the file, and before overwriting it. If it can not be written, a message says why.
# - There is only one figure, and one line for each curve. Before, every point drew the complete curve again over
#   the previous ones, and every CLEAR left a figure in memory.
# - New help icon, next to EXPORT.
# - Adapted to run on Windows: color of the plot, and serial port set in PORT_WINDOWS.
#
# CHANGES - 2026-12-18 (axes, settling time and legend)
# - Wait of 0.3 s (SETTLE_TIME) between changing the amplitude and measuring. ABORT also interrupts it.
# - The legend shows the number of the curve, THD or THD+N, the impedance and the frequency. It is now on the
#   left, because on the right it covered the highest powers.
# - The power next to the mouse has 3 decimals. Before, less than 0.005 W was shown as 0.00.
# - The power axis adjusts itself to all the curves, after each point. Before, it was fixed from 0.1 to 10 W and
#   the points outside were not seen.
# - The left axis is now the input signal. Each value is at the height where the curve has it, so the curve is
#   read in the three axes: power, input signal and distortion. The scale of THD is now only on the right.
# - Text of the mouse: the input signal is always green, as its axis, and the values of the first curve are gray
#   instead of almost white. The curve is still white.
# - SIM: simulated amplifier that clips at around 10 W with 8 ohms, instead of random values. Its gain, its clipping
#   level and its distortion change a little in each sweep.
# - Min and max input signal, and their unit, are disabled after the first curve, until CLEAR.
#
# CHANGES - 2026-12-19
# - If the meter sends an overflow, the text of the mouse and the exported file say "overflow", not 9.9e37.
# - The exported file has three new columns: type (THD or THD+N), freq and harmonics.
# - 8 harmonics by default, as in fft.py, so the THD of both programs can be compared. It was 4.
# - The program starts with THD selected. It was THD+N.
# - Text of the mouse: each curve shows its point at the power where the mouse is. Before, with several curves, they
#   showed the one with the same input signal as the last curve, at another power.
# - The position of the cursor also has the input signal: (input signal, power, distortion).
# - New type of measurement: Single harmonic. It draws the level of only one harmonic, in % of the fundamental. The
#   field "number of harmonics" is then "harmonic". Each type keeps its own value of that field.
# - The limit of THD uses the total THD, also when measuring a single harmonic.
# - The number of harmonics is disabled in THD+N, where it has no effect.
# - The numbers of the right axis adjust to its max value. Before, below 1 % there were only one or two.
#
# CHANGES - 2026-12-20
# - New field "label": optional text to identify the curve. It is shown in the legend and in the text of the mouse, and
#   it is a new column of the exported file.
# - If the meter stops answering, its error queue (:SYST:ERR?) is shown in the message and on the terminal.
#
# CHANGES - 2026-12-22
# - The commands are sent in the same order as thd.py, that works with the real meter: the generator is configured,
#   with the amplitude of the first point, and turned on before setting up the distortion function. Then, for each
#   point, :UNIT:DIST PERC and :READ?. From the second point on, only the amplitude changes. The real meter stopped
#   answering the first reading, with a beep, when the generator was turned on with the meter already in distortion.
# - Single harmonic: as thd.py, :UNIT:DIST DB, :READ? and :SENS:DIST:HARM:MAGN?.
# - New button IMPORT: adds the curves of a file saved with EXPORT, after the ones already drawn, up to 4. Files of
#   older versions, with only id, vin, vout, thd and impedance, are taken as THD. If the file is not valid, a message
#   says the line and the column.
# - The default min input signal is 0.01 Vrms (it was 0.1 Vrms).
#
# CHANGES - 2026-12-23
# - The Y axis changes as soon as "max value in Y axis" is typed, also with curves already drawn. Before, it only
#   changed with the next RUN or IMPORT. Values that are not valid yet are ignored.
# - The left axis is again a real axis of input signal: logarithmic, in whole decades, with a dashed line for each curve
#   (input signal against power, in its color), which is straight until the output clips. Before, each input value was
#   at the height where the last curve had it, and the other curves could not be read on it.
# - The THD axis (right) is logarithmic, as the one of input signal: from the whole decade under the lowest THD of the
#   curves up to "max value in Y axis". Before it was linear from 0. The cursor shows the THD with 3 significant digits.
# - The left axis of input signal and its dashed lines were removed: the input signal is read in the text under the
#   plot. The cursor shows power and THD.
# - New check "THD log", left of debug: THD axis logarithmic (default, THD_LOG = 1) or linear from 0, as before.
# - If the file has more than one curve, IMPORT shows them in a window, to choose which ones are imported, with a check
#   for each one and one for all of them. It does not allow choosing more than the ones that fit. The file can have
#   more than 4 curves: the list scrolls if it does not fit in the screen.
# - New button DELETE: deletes the curves chosen in the same kind of window, or all of them. The others are numbered
#   again from 0.
# - Up to 6 curves (MAX_CURVES), before 4. The 5th and 6th are orange and magenta. With 5 or 6 curves the text of the
#   mouse has one more line for each one.
#
# PENDING
# - Check with the real meter that the sweep works with the new order of commands.
# - Check Single harmonic with the real meter: with the same signal, it has to be equal to the one of thd.py.

# CHANGES - 2026-12-24 (simulation)
# - With SIM = 1, "SIMULATION" in red to the right of the title, so simulated data is not taken as real.
#
# CHANGES - 2026-12-24 (harmonics up to 50 kHz)
# - THD: the meter measures the harmonics up to 50 kHz. If the number of harmonics goes above that at the frequency
#   of the input signal, it is reduced to the ones up to 50 kHz (6 at 8 kHz), with a message, and the CSV has the
#   number used. Before, THD included harmonics that the meter can not measure.
# - The same limit for the THD of the safety limit, with THD+N and Single harmonic.
#
# CHANGES - 2026-12-24 (units)
# - The power is in W, in the X axis and in the text of the mouse. Before it said "Wrms", a unit that does not exist.
