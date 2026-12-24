#SOURCE:
#https://download.tek.com/manual/2015-900-01(F-Aug2003)(User).pdf

#Detailed list of changes at the end of this file

# settings
SIM = 0 # do not interact with equipment, just sim data
DEBUG = 0 # print debug data on terminal
DISPLAY = 0 # display on or off
WINDOW_TIME = 3000 # in ms. For readings/sec
VIEW_WIDTHS = (('3 s', 3), ('10 s', 10), ('1 min', 60), ('5 min', 300), ('all', None)) # time shown in the plot, in s
VIEW_WIDTH = '3 s' # default
REFRESH_TIME = 0.05 # in seconds. Used only on simulation
PORT_LINUX = '/dev/ttyUSB0'
PORT_WINDOWS = 'COM3' # see the number in the Device Manager, Ports (COM & LPT)
SERIAL_TIMEOUT = 2 # in seconds. Max time to wait for an answer (more is added for high NPLC)
COMMAND_WAIT = 0.05 # in seconds, after each command that has no answer, so the meter does not lose the next one.
                    # Do not lower it: in fft.py, with 0.02 the meter lost commands. It does not slow down the readings
NPLC_VALUES = ('0.01', '0.1', '1', '10') # options offered
NPLC = '1' # default integration time, in power line cycles
AUTOZERO = 1 # default autozero, on or off
AUTORANGE = 0 # default autorange. If off, the 1000 V range is used
REDRAW_TIME = 100 # in ms. Screen refresh period, independent of the measuring speed
MAX_PLOT_POINTS = 10000 # above this, only the min and max of each group of points are drawn
OVERFLOW = 9e37 # the 2015 reports 9.9e37 when the input exceeds the range

import csv
import errno
import io
import queue
import sys
import threading
import time
import traceback
import numpy as np
import matplotlib
matplotlib.use('TkAgg')
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.ticker import AutoMinorLocator, Locator, FuncFormatter
from tkinter import *
from tkinter import filedialog, messagebox
import serial
from serial.tools import list_ports

PORT = PORT_WINDOWS if sys.platform == 'win32' else PORT_LINUX


HELP_TEXT = """\
NPLC - integration time
-----------------------
How long the meter averages the input for each reading, measured in
power line cycles (1 cycle = 20 ms at 50 Hz, 16.7 ms at 60 Hz).

 NPLC   time at 50 Hz   digits   noise (10 V range)   mains rejection
 0.01      0.2 ms        4 1/2       < 150 uV               no
 0.1         2 ms        5 1/2       <  22 uV               no
 1          20 ms        6 1/2       <   4 uV              60 dB
 10        200 ms        6 1/2       < 1.5 uV              60 dB

- Higher NPLC: less noise and a steadier value, but fewer readings per
  second, and fast changes are averaged out.
- Lower NPLC: follows faster changes, with more noise. Below 1 a whole
  mains cycle is not covered, so 50/60 Hz hum and the 100/120 Hz ripple
  of a power supply show up in the reading.
- The serial port is also a limit, of around 55 readings per second.
  Going below 0.1 gains almost no speed in this program.

AUTOZERO
--------
The meter periodically measures its own internal zero and reference,
and uses them to correct its drift.

- On: stable over time and with temperature. Each reading takes longer.
- Off: faster, but the value can slowly drift as the meter warms up or
  the room temperature changes. That drift looks like a real change in
  the voltage being logged.

AUTORANGE
---------
- Off (default): fixed 1000 V range. There are no range changes while
  the voltage rises, but low voltages are read with less resolution.
- On: the meter picks the best range for each voltage. Better for low
  voltages. Each range change can leave a small gap in the plot.

WHICH ONE TO USE
----------------
 B+ from power on            NPLC 1,   autozero on,  autorange off (default)
 Low voltages, bias          NPLC 1,   autozero on,  autorange on
 Best resolution, slow       NPLC 10,  autozero on,  autorange on
 Faster changes, short logs  NPLC 0.1, autozero off, autorange off

NPLC, autozero and autorange can be changed while measuring. They apply
from the next reading, so one plot can mix different settings.

VALUES ON SCREEN
----------------
- Red value: last reading. "OVERFLOW" means the input exceeds the range.
  Those readings are saved as nan and left out of the statistics.
- readings: number of readings shown in the plot.
- readings/sec: real measuring speed, averaged over the last 3 seconds.
  It depends on NPLC, autozero and the serial port.
- max, min, avg, std: statistics of the readings shown in the plot.

MOUSE
-----
- Move over the plot: shows the time and the voltage of the closest
  reading, with a red dotted line. The time counts from START or CLEAR,
  in minutes and seconds as the time axis, with hundredths: 1:23.45
  (h:mm:ss.xx from 1 hour).
- Out of the plot, the mark stays on the last reading, also in SAVE PNG.
- Right click: removes the mark.

MOVING ALONG THE PLOT
---------------------
Under the plot:
- view: the time shown in the plot: 3 s, 10 s, 1 min, 5 min, or all the
  readings since START or CLEAR. No readings are lost in any case.
- |< and >|: go to the beginning or to the end of the readings.
- -1m, -1s, +1s, +1m: go back or forward 1 minute or 1 second.
- To the right, the part shown and the total: "12:30-12:33 / 15:00".
While measuring, the plot follows the last readings. Going back stops it
there, to look at something, while the readings go on. >| (or moving
forward up to the end) follows the last readings again. With "all", the
buttons are disabled, because everything is shown.
The statistics (max, min, avg, std, readings) are of the part shown.

TIME AXIS
---------
In minutes and seconds (m:ss), and hours from 1 hour (h:mm:ss), at
round steps: 1, 2, 5, 10, 15 or 30 seconds, 1, 2, 5, 10, 15 or 30
minutes... With 3 s on screen, tenths of a second too (0:12.5). EXPORT
and IMPORT still use ms in the file.

ELAPSED TIME
------------
- Under the X axis, at the left: the time since START or CLEAR, in
  minutes and seconds (hours too after 1 hour). It is useful to know when
  to stop, for example after 15 minutes. With STOP it keeps the last time.

CHECKBOXES
----------
- debug: prints the serial port traffic on the terminal.
- VFD display: turns the display of the meter on or off. It is always
  turned back on when leaving the program.

BUTTONS
-------
- START / STOP: starts or ends a measurement. START deletes the previous
  readings, so use EXPORT or SAVE PNG first if you need them.
- CLEAR: deletes the readings and starts again from 0:00, without
  stopping the measurement.
- EXPORT: saves all the readings since START or CLEAR to a CSV file. It
  asks for the name (logger.csv by default), and before replacing an
  existing file. Not available while measuring.
- IMPORT: opens a file saved with EXPORT and shows its readings, instead
  of the ones on screen, to look at them again with the buttons under
  the plot, or save them as an image. Not available while measuring.
  START deletes them, as with any other readings.
- SAVE PNG: saves the plot, as it looks when clicked, to an image. It
  asks for the file name and also works while measuring.
- QUIT: stops measuring, closes the serial port and exits.

Noise, digits and rejection: Keithley 2015 specifications.
"""


class KeithleyTimeout(Exception):
    """The meter did not answer in SERIAL_TIMEOUT seconds"""


class Readings:
    """Every reading since START (or CLEAR), in arrays that grow as needed"""
    def __init__(self):
        self.n = 0
        self._ms = np.empty(4096)
        self._value = np.empty(4096)

    def append(self, ms, value):
        if self.n == len(self._ms):
            self._ms = np.concatenate([self._ms, np.empty(self.n)])
            self._value = np.concatenate([self._value, np.empty(self.n)])
        self._ms[self.n] = ms
        self._value[self.n] = value
        self.n += 1

    @property
    def ms(self):
        return self._ms[:self.n]

    @property
    def value(self):
        return self._value[:self.n]


def hms(ms):
    """Time in ms as minutes:seconds, or hours:minutes:seconds from 1 hour"""
    s = max(0, int(ms // 1000))
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60) if s >= 3600 else "%d:%02d" % (s // 60, s % 60)


def mouse_time(ms):
    """Time of the reading marked by the mouse, as the time axis (m:ss, h:mm:ss from 1 hour), with hundredths of
    a second: 1:23.45"""
    ms = round(max(0, ms) / 10) * 10 # rounded first, so 59.999 s is 1:00.00 and not 0:59.100
    return hms(ms) + ".%02d" % (ms // 10 % 100)

class TimeLocator(Locator):
    """Ticks of the time axis (in ms) at round seconds and minutes: 0:15, 0:30, 1:00, 2:00..."""
    STEPS = (100, 200, 500, 1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000, 900000,
             1800000, 3600000, 7200000, 18000000, 36000000)
    def __call__(self):
        low, high = sorted(self.axis.get_view_interval())
        step = next((s for s in self.STEPS if (high - low) / s <= 8), self.STEPS[-1])
        self.step = step
        return np.arange(np.ceil(low / step) * step, high + step / 2, step)


def time_tick(ms, _):
    """Text of a tick of the time axis: minutes:seconds, with tenths for steps under 1 second"""
    tenths = getattr(time_locator, 'step', 1000) < 1000
    sign = '-' if ms < -0.5 else ''
    ms = abs(ms)
    text = hms(ms)
    if tenths: text += ".%d" % (round(ms / 100) % 10)
    return sign + text


time_locator = TimeLocator()


def decimate(x, y):
    """Reduce the points to draw, keeping the min and max of each group so peaks are not lost"""
    if len(x) <= MAX_PLOT_POINTS:
        return x, y
    size = -(-len(x) // (MAX_PLOT_POINTS // 2))
    groups = len(x) // size
    m = groups * size
    yy = y[:m].reshape(groups, size)
    start = np.arange(groups) * size
    lo = start + np.where(np.isnan(yy), np.inf, yy).argmin(axis=1)
    hi = start + np.where(np.isnan(yy), -np.inf, yy).argmax(axis=1)
    idx = np.sort(np.concatenate([lo, hi, np.arange(m, len(x))]))
    return x[idx], y[idx]


class mclass:
    def __init__(self,  window):
        self.ser = serial.Serial()
        self.window = window
        self.connected = False
        self.running = False            # a measurement is in progress (GUI side)
        self.plot_packed = False
        self.worker = None              # measuring thread
        self.stop_event = threading.Event()
        self.data_queue = queue.Queue() # thread -> GUI: (ms, value)
        self.cmd_queue = queue.Queue()  # GUI -> thread: commands to send between readings
        self.worker_error = None        # (title, message) if the thread ended because of an error
        self.poll_id = None
        self.help_window = None
        self.plot_start_time = time.perf_counter()
        self.offset_ms = 0              # moved by CLEAR, so the plot starts again at 0
        self.data = Readings()
        np.random.seed(42)

        title = 'Keithley 2015 - Vdc Logger'
        window.title(title + (' (SIMULATION)' if SIM else ''))
        self.title = Label(window, text=title, fg='#1C5AAC', font=('Courier New', 24, 'bold'))
        self.title.pack(ipady=15, expand=False, side=TOP)
        if SIM: # so simulated data is not taken as real
            Label(window, text="SIMULATION", fg='red', font=('Courier New', 24, 'bold'), background=window['bg']).place(in_=self.title, relx=1, x=20, rely=0.5, anchor='w')

        #details
        self.value = Label(window, text='', fg="red", font=('Courier New', 16, 'bold'))
        self.value.place(x=150, y=200)
        self.readings = Label(window, text='', fg='#1C5AAC', font=('Courier New', 16, 'bold'))
        self.readings.place(x=150, y=240)
        self.rate = Label(window, text='', fg='#1C5AAC', font=('Courier New', 16, 'bold'))
        self.rate.place(x=150, y=280)
        self.max_value = Label(window, text='', fg='#1C5AAC', font=('Courier New', 16, 'bold'))
        self.max_value.place(x=150, y=320)
        self.min_value = Label(window, text='', fg='#1C5AAC', font=('Courier New', 16, 'bold'))
        self.min_value.place(x=150, y=360)
        self.avg_value = Label(window, text='', fg='#1C5AAC', font=('Courier New', 16, 'bold'))
        self.avg_value.place(x=150, y=400)
        self.std_value = Label(window, text='', fg='#1C5AAC', font=('Courier New', 16, 'bold'))
        self.std_value.place(x=150, y=440)

        #measuring options: NPLC, autozero and autorange
        fo = Frame(window)
        Label(fo, text="NPLC", font=('Courier New', 14), fg='#1C5AAC').pack(side=LEFT)
        self.nplc_var = StringVar(value=NPLC)
        self.opt_nplc = OptionMenu(fo, self.nplc_var, *NPLC_VALUES, command=self.nplc_change)
        self.opt_nplc.config(font=('Courier New', 14), width=4)
        self.opt_nplc.pack(side=LEFT, padx=(5, 15))
        self.chk_azero_var = IntVar(value=AUTOZERO)
        self.chk_azero = Checkbutton(window, text="Autozero", variable=self.chk_azero_var, onvalue=1, offvalue=0, font=('Courier New', 14), fg='#1C5AAC', command=self.chk_azero_click)
        self.chk_azero.place(x=146, y=540)
        fo.place(x=150, y=500)
        self.chk_arange_var = IntVar(value=AUTORANGE)
        self.chk_arange = Checkbutton(window, text="Autorange (off: 1000 V)", variable=self.chk_arange_var, onvalue=1, offvalue=0, font=('Courier New', 14), fg='#1C5AAC', command=self.chk_arange_click)
        self.chk_arange.place(x=146, y=575)

        #footer: buttons on the left, checks on the right
        footer = Frame(window)
        footer.pack(side=BOTTOM, fill=X, padx=10, pady=10)
        fm = Frame(footer)

        # VFD display
        self.lbl_display = Label(fm, text="VFD display", font=('Courier New', 12), wraplength=150, justify='right', background=self.window['bg'])
        self.chk_display_var = IntVar()
        self.chk_display = Checkbutton(fm, variable=self.chk_display_var, onvalue = 1, offvalue = 0, height=1, font=('Courier New', 12), command=self.chk_display_click, background=self.window['bg'], width=3, anchor="w")
        if DISPLAY: self.chk_display.select()
        self.chk_display.pack(side=RIGHT)
        self.lbl_display.pack(side=RIGHT)
        # debug check
        self.lbl_debug = Label(fm, text="debug", font=('Courier New', 12), wraplength=150, justify='right', background=self.window['bg'])
        self.chk_debug_var = IntVar()
        self.chk_debug = Checkbutton(fm, variable=self.chk_debug_var, onvalue = 1, offvalue = 0, height=1, font=('Courier New', 12), command=self.chk_debug_click, background=self.window['bg'], width=3, anchor='w')
        if DEBUG: self.chk_debug.select()
        self.chk_debug.pack(side=RIGHT)
        self.lbl_debug.pack(side=RIGHT)
        fm.pack(side=RIGHT)

        #BUTTONS
        self.button_quit = Button(footer, text="QUIT", command=self.quit, font=('Courier New', 18))
        self.button_quit.pack(side=LEFT, padx=(0, 15))
        self.button_start = Button(footer, text="START", command=self.change_state, font=('Courier New', 18))
        self.button_start.pack(side=LEFT, padx=(0, 15))
        self.button_clear = Button(footer, text="CLEAR", command=self.clear_chart, font=('Courier New', 18), state='normal')
        self.button_clear.pack(side=LEFT, padx=(0, 15))
        self.but_export = Button(footer, text="EXPORT", command=self.export, font=('Courier New', 18))
        self.but_export.pack(side=LEFT, padx=(0, 15))
        self.but_import = Button(footer, text="IMPORT", command=self.import_csv, font=('Courier New', 18))
        self.but_import.pack(side=LEFT, padx=(0, 15))
        self.but_png = Button(footer, text="SAVE PNG", command=self.save_png, font=('Courier New', 18))
        self.but_png.pack(side=LEFT, padx=(0, 15))
        self.button_help = Canvas(footer, width=36, height=36, highlightthickness=0, cursor='hand2')
        self.button_help.create_oval(2, 2, 34, 34, fill='#1C5AAC', outline='')
        self.button_help.create_text(18, 18, text='?', fill='white', font=('Courier New', 18, 'bold'))
        self.button_help.bind('<Button-1>', self.show_help)
        self.button_help.pack(side=LEFT)

        #PLOT: figure, canvas and line are created only once
        self.fig = Figure(figsize=(13, 9))
        # on Windows the color is a system name (SystemButtonFace) that matplotlib does not know
        self.fig.set_facecolor([c / 65535 for c in window.winfo_rgb(window['bg'])])
        self.ax = self.fig.add_subplot(111)
        self.ax.set_facecolor('xkcd:black')
        self.ax.set_xlabel('time, m:ss', fontsize=20, loc='right')
        self.ax.xaxis.set_major_locator(time_locator)
        self.ax.xaxis.set_major_formatter(FuncFormatter(time_tick))
        self.ax.set_ylabel('level, Vdc', fontsize=20, loc='center')
        self.ax.grid(visible=True, which="both", axis='both', color='slategray', linestyle='--', linewidth=0.7)
        self.ax.tick_params(labeltop=False, labelright=True)
        self.ax.yaxis.set_minor_locator(AutoMinorLocator())
        self.ax.ticklabel_format(axis='y', useOffset=False) # always full values: 412.3, not +4.12e2
        self.line, = self.ax.plot([], [], color="xkcd:orange")
        self.ax.margins(y=0.12) # room for the text over the highest reading
        # mark on the reading closest to the mouse, same style as in fft.py
        self.vline = self.ax.axvline(x=0, color='red', ls=':', lw=2, visible=False)
        self.annotate = self.ax.annotate("", xy=(0, 0), color='cyan', fontsize=12, visible=False)
        # elapsed time, under the X axis: at the left, at the height of the label of the axis, which always fits
        self.elapsed = self.ax.annotate("", xy=(0, 0), xycoords=('axes fraction', self.ax.xaxis.label),
                                        ha='left', va='bottom', fontsize=20)
        self.mouse_x = None     # in pixels, while the mouse is over the plot
        self.marked_ms = None   # time of the marked reading
        self.canvas = FigureCanvasTkAgg(self.fig, master=window)

        # under the plot: time shown, buttons to move, and where the plot is in the whole log
        self.view_end = None # ms of the right edge of the plot. None: it follows the last reading
        self.nav = Frame(window)
        font = ('Courier New', 14 if window.winfo_screenwidth() >= 1600 else 12)
        Label(self.nav, text="view", font=font, fg='#1C5AAC').pack(side=LEFT)
        self.view_var = StringVar(value=VIEW_WIDTH)
        self.opt_view = OptionMenu(self.nav, self.view_var, *[name for name, _ in VIEW_WIDTHS], command=lambda _: self.move(0))
        self.opt_view.config(font=font, width=5)
        self.opt_view.pack(side=LEFT, padx=(5, 10))
        self.nav_buttons = []
        for text, action in (("|<", self.go_start), ("-1m", lambda: self.move(-60000)), ("-1s", lambda: self.move(-1000)),
                             ("+1s", lambda: self.move(1000)), ("+1m", lambda: self.move(60000)), (">|", self.go_end)):
            b = Button(self.nav, text=text, command=action, font=font, padx=4)
            b.pack(side=LEFT, padx=(0, 4))
            self.nav_buttons.append(b)
        self.lbl_position = Label(self.nav, text="", font=font, fg='#1C5AAC')
        self.lbl_position.pack(side=LEFT, padx=(10, 0))
        self.canvas.mpl_connect('motion_notify_event', self.mouse_move)
        self.canvas.mpl_connect('axes_leave_event', self.mouse_leave)
        self.canvas.mpl_connect('button_press_event', self.mouse_click)
        #end of ui

        # closing with the X does the same as QUIT
        self.window.protocol("WM_DELETE_WINDOW", self.quit)

        if not SIM:
            self.window.after(100, self.start_serial)

    def display_cmd(self):
        return 'DISP:ENAB ON' if self.chk_display_var.get() else 'DISP:ENAB OFF'

    def nplc_cmd(self):
        return ':SENS:VOLT:DC:NPLC ' + self.nplc_var.get()

    def azero_cmd(self):
        return ':SYST:AZER:STAT ON' if self.chk_azero_var.get() else ':SYST:AZER:STAT OFF'

    def range_cmd(self):
        # choosing a range turns autorange off
        return ':SENS:VOLT:DC:RANG:AUTO ON' if self.chk_arange_var.get() else ':SENS:VOLT:DC:RANG 1000'

    def chk_arange_click(self):
        self.change_setting(self.range_cmd())

    def chk_display_click(self):
        self.change_setting(self.display_cmd())

    def nplc_change(self, _):
        self.change_setting(self.nplc_cmd())

    def chk_azero_click(self):
        self.change_setting(self.azero_cmd())

    def change_setting(self, cmd):
        if SIM or not self.connected: return # if not connected, it is applied when connecting
        if self.running:
            self.cmd_queue.put(cmd) # only the thread uses the port while measuring
        else:
            try:
                self.send_cmd(cmd)
            except (serial.SerialException, OSError) as e:
                self.close_serial()
                messagebox.showerror("Serial error", "Connection lost.\n\n%s" % e)

    def show_help(self, event=None):
        if self.help_window and self.help_window.winfo_exists():
            self.help_window.lift()
            return
        self.help_window = Toplevel(self.window)
        self.help_window.title("Help - Keithley 2015 Vdc Logger")
        self.help_window.transient(self.window)
        txt = Text(self.help_window, font=('Courier New', 12), width=78, height=40, padx=15, pady=15)
        txt.insert('1.0', HELP_TEXT)
        txt.config(state='disabled')
        Button(self.help_window, text="CLOSE", command=self.help_window.destroy, font=('Courier New', 14)).pack(side=BOTTOM, pady=10)
        bar = Scrollbar(self.help_window, command=txt.yview)
        bar.pack(side=RIGHT, fill=Y)
        txt.config(yscrollcommand=bar.set)
        txt.pack(side=LEFT, fill=BOTH, expand=True)

    def chk_debug_click(self):
        global DEBUG
        DEBUG = not DEBUG

    #### serial port
    def start_serial(self):
        """Open the port and configure the meter. Returns True if everything went well"""
        if self.connected: return True
        try:
            self.ser.port=PORT
            self.ser.baudrate=19200
            self.ser.timeout=SERIAL_TIMEOUT
            self.ser.parity=serial.PARITY_NONE
            self.ser.stopbits=serial.STOPBITS_ONE
            self.ser.bytesize=serial.EIGHTBITS
            self.ser.xonxoff=False
            self.ser.open()
            self.send_cmd('*RST')
            self.send_cmd(':INITiate:CONTinuous OFF;:ABORt')
            self.send_cmd('*OPC?')
            resp = self.send_cmd('*IDN?')
            if DEBUG:
                print('version: {}'.format(repr(resp)))

            self.configure()
            self.connected = True
            return True
        except KeithleyTimeout as e:
            title = "No answer from the meter"
            msg = ("Port %s was opened, but the meter does not answer.\n\n"
                   "Check that it is on, that RS-232 is selected, that it is set to 19200 baud "
                   "and that its terminator is CR.\n\n%s" % (PORT, e))
        except UnicodeDecodeError as e:
            title = "Unreadable answer"
            msg = "The meter answered with invalid characters.\n\nCheck that it is set to 19200 baud.\n\n%s" % e
        except serial.SerialException as e: # must go before OSError: it is a subclass
            title = "Serial port error"
            # on Windows pyserial leaves errno empty and only gives the cause in the text
            if e.errno == errno.ENOENT or 'FileNotFoundError' in str(e):
                ports = ', '.join(p.device for p in list_ports.comports()) or 'none'
                msg = ("Port %s does not exist.\n\nCheck that the USB-serial adapter is plugged in, and the "
                       "port set at the top of the program.\n\nPorts found: %s" % (PORT, ports))
            elif 'PermissionError' in str(e): # Windows
                msg = "Port %s is being used by another program." % PORT
            elif e.errno == errno.EACCES: # Linux
                msg = ("No permission to use %s.\n\nAdd your user to the group that owns the port "
                       "(uucp on Arch, dialout on Debian/Ubuntu) and log in again." % PORT)
            elif e.errno == errno.EBUSY:
                msg = "Port %s is being used by another program." % PORT
            else:
                msg = "Port %s failed. Was the adapter unplugged?\n\n%s" % (PORT, e)
        except OSError as e:
            title = "System error"
            msg = "Error using port %s.\n\n%s" % (PORT, e)
        except ValueError as e:
            title = "Invalid setting"
            msg = "Invalid serial port setting.\n\n%s" % e
        except: # anything not foreseen above
            title = "Unexpected error"
            msg = "%s: %s" % sys.exc_info()[:2]
            traceback.print_exc()

        self.close_serial()
        print("ERROR: %s: %s" % (title, msg))
        messagebox.showerror(title, msg)
        return False

    def configure(self):
        """Send the settings, twice: a lost command gives no error, and repeating them does no harm"""
        for i in range(2):
            self.send_cmd(':SENS:FUNC \'VOLT:DC\'')
            self.send_cmd(self.range_cmd())                    #Autorange or fixed 1000 V range
            self.send_cmd(self.display_cmd())
            self.send_cmd(self.nplc_cmd())                     #Integration time, see HELP_TEXT
            self.send_cmd(self.azero_cmd())                    #Autozero, see HELP_TEXT
            self.send_cmd(':SENS:VOLT:DC:AVER:STAT OFF')       #Turn off averaging filter for speed
            self.send_cmd(':TRIG:COUN 1')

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
        if DEBUG:
            print('TX >> ', s)
        self.ser.write(str.encode(s + term))
        self.ser.flush()

    def read(self):
        raw = self.ser.read_until(b'\r')
        if not raw.endswith(b'\r'):
            raise KeithleyTimeout("No complete answer in %s s. Received: %r" % (self.ser.timeout, raw))
        s = raw.decode('ascii')
        if DEBUG:
            print("RX << ", repr(s))
        return s.strip()

    def send_cmd(self, cmd):
        if '?' in cmd:
            self.ser.reset_input_buffer() # drop any late answer to a previous query
        self.write(cmd)
        if cmd.startswith(':SENS:VOLT:DC:NPLC '):
            # a reading takes longer with high NPLC, more so with autozero and autorange
            self.ser.timeout = SERIAL_TIMEOUT + 0.4 * float(cmd.split()[1])

        if '?' in cmd:
            response = self.read()

            if ',' in response:
                response = response.split(',')

            return response
        else:
            time.sleep(COMMAND_WAIT)
            return None

    def measure(self):
        """One Vdc reading. The meter is configured in start_serial"""
        res = float(self.send_cmd(':READ?'))
        if abs(res) >= OVERFLOW:
            res = float('nan') # not a real voltage: keep it out of the scale and statistics
        if DEBUG:
            print(res)
        return res

    def simulate(self, ms):
        self.stop_event.wait(REFRESH_TIME)
        value = np.random.random()
        if ms > 15000:
            value *= -10
        if ms > 10000:
            value *= 10
        return value

    #### measuring thread. It must never touch the GUI
    def measure_loop(self):
        try:
            while not self.stop_event.is_set():
                self.send_pending_cmds()
                if SIM:
                    value = self.simulate((time.perf_counter() - self.plot_start_time) * 1000)
                else:
                    value = self.measure()
                ms = round((time.perf_counter() - self.plot_start_time) * 1000)
                self.data_queue.put((ms, value))
        except KeithleyTimeout as e:
            self.worker_error = ("No answer from the meter", "The meter stopped answering.\n\n%s" % e)
        except (serial.SerialException, OSError) as e:
            self.worker_error = ("Serial port error", "Connection lost. Was the adapter unplugged?\n\n%s" % e)
        except (ValueError, TypeError) as e:
            self.worker_error = ("Invalid reading", "The meter sent something that is not a number.\n\n%s" % e)
        except:
            self.worker_error = ("Unexpected error", "%s: %s" % sys.exc_info()[:2])
            traceback.print_exc()

    def send_pending_cmds(self):
        while True:
            try:
                cmd = self.cmd_queue.get_nowait()
            except queue.Empty:
                return
            self.send_cmd(cmd)

    #### GUI
    def change_state(self):
        if self.running:
            self.stop_event.set()
            # poll() finishes the job when the current reading ends
            self.button_start.config(state='disabled')
        else:
            self.start()

    def start(self):
        if not SIM and not self.start_serial():
            return
        self.running = True
        self.button_start['text'] = "STOP "
        self.but_export.config(state = 'disabled')
        self.but_import.config(state = 'disabled')
        self.show_plot()

        self.data = Readings()
        self.marked_ms = None
        self.view_end = None
        self.offset_ms = 0
        self.redraw()
        self.worker_error = None
        self.cmd_queue = queue.Queue() # drop commands left over if the last run ended with an error
        self.stop_event.clear()
        self.plot_start_time = time.perf_counter()
        self.show_elapsed()
        self.worker = threading.Thread(target=self.measure_loop, daemon=True)
        self.worker.start()
        self.poll()

    def show_plot(self):
        """The plot appears with the first START or IMPORT"""
        if not self.plot_packed:
            self.canvas.get_tk_widget().place(x=590, y=80, relwidth=1, width=-600, relheight=1, height=-210)
            self.nav.place(x=600, rely=1, y=-122)
            self.plot_packed = True

    def poll(self):
        """Runs every REDRAW_TIME ms while measuring: takes the new readings and redraws"""
        finished = not self.worker.is_alive() # check before emptying the queue, so nothing is lost
        new = False
        while True:
            try:
                ms, value = self.data_queue.get_nowait()
            except queue.Empty:
                break
            if ms >= self.offset_ms:
                self.data.append(ms - self.offset_ms, value)
                new = True
        if new:
            self.redraw()
        self.show_elapsed()

        if finished:
            self.poll_id = None
            self.finish()
        else:
            self.poll_id = self.window.after(REDRAW_TIME, self.poll)

    def finish(self):
        """The thread has ended, because of STOP or because of an error"""
        self.running = False
        self.button_start.config(text="START", state='normal')
        self.but_export.config(state = 'normal')
        self.but_import.config(state = 'normal')
        if self.worker_error:
            self.close_serial() # next START connects again
            messagebox.showerror(*self.worker_error)
        else:
            try:
                self.send_pending_cmds()
            except (serial.SerialException, OSError) as e:
                self.close_serial()
                messagebox.showerror("Serial error", "Connection lost.\n\n%s" % e)

    def show_elapsed(self):
        """Time since START or CLEAR, while measuring. It stops with STOP, and is deleted by CLEAR when stopped"""
        if self.running:
            text = "elapsed: " + hms((time.perf_counter() - self.plot_start_time) * 1000 - self.offset_ms)
        elif self.data.n:
            return # stopped: it keeps the last time
        else:
            text = ""
        if self.elapsed.get_text() != text:
            self.elapsed.set_text(text)
            self.canvas.draw_idle()

    def visible_data(self):
        """Readings inside the time shown in the plot"""
        ms, value = self.data.ms, self.data.value
        width = self.view_width()
        if width is None or not len(ms): return ms, value
        end = ms[-1] if self.view_end is None else self.view_end
        first, last = np.searchsorted(ms, end - width), np.searchsorted(ms, end, side='right')
        return ms[first:last], value[first:last]

    def view_width(self):
        """Time shown in the plot, in ms, or None for all"""
        s = dict(VIEW_WIDTHS)[self.view_var.get()]
        return None if s is None else s * 1000

    def move(self, delta):
        """Moves the plot delta ms. At the end, it follows the new readings again"""
        width = self.view_width()
        ms = self.data.ms
        if width is not None and len(ms):
            end = (ms[-1] if self.view_end is None else self.view_end) + delta
            end = max(end, min(ms[0] + width, ms[-1])) # not before the first reading
            self.view_end = None if end >= ms[-1] else end
        else:
            self.view_end = None
        self.redraw()

    def go_start(self):
        if self.data.n: self.move(-self.data.ms[-1] - 1)

    def go_end(self):
        self.view_end = None
        self.redraw()

    def show_position(self):
        """Where the plot is in the whole log, and the buttons to move"""
        width = self.view_width()
        for b in self.nav_buttons: b.config(state = 'disabled' if width is None else 'normal')
        ms = self.data.ms
        if not len(ms):
            self.lbl_position.config(text="")
            return
        end = ms[-1] if self.view_end is None or width is None else self.view_end
        start = ms[0] if width is None else max(ms[0], end - width)
        self.lbl_position.config(text="%s-%s / %s" % (hms(start), hms(end), hms(ms[-1])))

    def redraw(self):
        ms, value = self.visible_data()
        self.line.set_data(*decimate(ms, value))
        self.vline.set_visible(False) # so it does not count for the limits of the plot
        self.ax.relim(visible_only=True)
        self.ax.autoscale_view()
        self.mark_reading()
        self.canvas.draw_idle()
        self.update_measurements(value)
        self.show_position()

    #### mouse
    def mouse_move(self, event):
        if event.inaxes is None: return
        self.mouse_x = event.x
        self.mark_reading()
        self.canvas.draw_idle()

    def mouse_leave(self, event):
        self.mouse_x = None # the mark stays on the last reading

    def mouse_click(self, event):
        if event.button != 3: return
        self.mouse_x = None
        self.marked_ms = None
        self.mark_reading()
        self.canvas.draw_idle()

    def mark_reading(self):
        """Vertical line and text (time and voltage) on the reading closest to the mouse. While measuring
        the plot moves under the mouse, so it is also called each time the plot is redrawn"""
        self.vline.set_visible(False)
        self.annotate.set_visible(False)
        ms, value = self.visible_data()
        valid = ~np.isnan(value) # readings with overflow have no value to show
        ms, value = ms[valid], value[valid]
        if not len(ms): return
        if self.mouse_x is not None:
            x = self.ax.transData.inverted().transform((self.mouse_x, 0))[0]
            self.marked_ms = ms[np.abs(ms - x).argmin()]
        if self.marked_ms is None or not ms[0] <= self.marked_ms <= ms[-1]: return

        x = self.marked_ms
        y = value[np.abs(ms - x).argmin()]
        left, right = self.ax.get_xlim()
        bottom, top = self.ax.get_ylim()
        self.vline.set_xdata([x, x])
        self.vline.set_visible(True)
        self.annotate.set_text("%s, %.3f V" % (mouse_time(x), y))
        # matplotlib hides the text if its point (xy) is out of the plot, so it has to be the reading
        self.annotate.xy = (x, y)
        # 5% of the height over the reading, and to the left of the line near the right edge
        self.annotate.set_position((x, y + (top - bottom) * 0.05))
        self.annotate.set_ha('right' if x > left + (right - left) * 0.75 else 'left')
        self.annotate.set_visible(True)

    def clear_chart(self):
        if self.running:
            self.offset_ms = round((time.perf_counter() - self.plot_start_time) * 1000)
        self.data = Readings()
        self.marked_ms = None
        self.view_end = None
        self.redraw()
        self.show_elapsed()

    def update_measurements(self, value):
        """Statistics of the data shown on screen"""
        self.readings.config(text="readings: %d" % len(value))
        self.rate.config(text="readings/sec: %.1f" % self.readings_per_sec())
        valid = value[~np.isnan(value)]
        if not len(value):
            self.value.config(text="")
        elif np.isnan(value[-1]):
            self.value.config(text="OVERFLOW")
        else:
            self.value.config(text=format(value[-1], '.6f') + " Vdc")

        if not len(valid):
            stats = (0, 0, 0, 0)
        else:
            stats = (valid.max(), valid.min(), valid.mean(), valid.std(ddof=1) if len(valid) > 1 else 0)
        labels = (self.max_value, self.min_value, self.avg_value, self.std_value)
        for label, name, x in zip(labels, ('max', 'min', 'avg', 'std'), stats):
            label.config(text="%s: %s Vdc" % (name, format(x, '.6f').rjust(11)))

    def readings_per_sec(self):
        """Real measuring speed over the last WINDOW_TIME ms, with or without moving window"""
        ms = self.data.ms
        if len(ms) < 2: return 0
        last = ms[np.searchsorted(ms, ms[-1] - WINDOW_TIME):]
        if len(last) < 2 or last[-1] == last[0]: return 0
        return (len(last) - 1) * 1000 / (last[-1] - last[0])

    def save_png(self):
        if not self.data.n:
            messagebox.showerror("Save error", "No plot to save")
            return
        # the image is taken now, because the plot keeps moving while the file name is chosen
        image = io.BytesIO()
        self.fig.savefig(image, format='png')
        name = filedialog.asksaveasfilename(parent=self.window, title="Save plot", initialfile='logger.png',
                                            defaultextension='.png', filetypes=[("PNG image", "*.png")])
        if not name: return # cancelled
        try:
            with open(name, 'wb') as f:
                f.write(image.getvalue())
        except OSError as e:
            messagebox.showerror("Save error", str(e))
        else:
            messagebox.showinfo("Save plot", "Plot saved - %s" % name)

    def export(self):
        if not self.data.n:
            messagebox.showerror("Export error", "No data to export")
            return
        # it asks before overwriting an existing file
        name = filedialog.asksaveasfilename(parent=self.window, title="Export", initialfile='logger.csv',
                                            defaultextension='.csv', filetypes=[("CSV file", "*.csv")])
        if not name: return # cancelled
        try:
            with open(name, 'w', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['ms', 'value'])
                writer.writerows(zip(self.data.ms.astype(int).tolist(), self.data.value.tolist()))
        except OSError as e:
            messagebox.showerror("Export error", "Could not write the file. Is it open in another program?\n\n%s" % e)
        else:
            messagebox.showinfo("Export", "Export completed - %s" % name)

    def import_csv(self):
        """Replaces the readings with the ones of a file saved with EXPORT, to see them again"""
        name = filedialog.askopenfilename(parent=self.window, title="Import", initialfile='logger.csv',
                                          filetypes=[("CSV file", "*.csv"), ("All files", "*")])
        if not name: return # cancelled
        try:
            data = self.read_csv(name)
        except (OSError, UnicodeDecodeError, ValueError, csv.Error) as e:
            messagebox.showerror("Import error", "Could not import %s\n\n%s" % (name, e))
            return
        self.show_plot()
        self.data = data
        self.offset_ms = 0
        self.marked_ms = None
        self.view_end = None
        self.redraw()
        self.elapsed.set_text("elapsed: " + hms(data.ms[-1]))
        self.canvas.draw_idle()

    def read_csv(self, name):
        """Readings of a file of EXPORT. ValueError if it is not valid"""
        data = Readings()
        with open(name, newline='') as f:
            rows = csv.reader(f)
            header = [c.strip() for c in next(rows, [])]
            if header[:2] != ['ms', 'value']:
                raise ValueError("It is not a file of EXPORT: the first line must be ms,value")
            last = None
            for line, row in enumerate(rows, start=2):
                if not row or not ''.join(row).strip(): continue # empty line
                if len(row) < 2: raise ValueError("Line %d: it must have ms and value" % line)
                try:
                    ms, value = float(row[0]), float(row[1])
                except ValueError:
                    raise ValueError("Line %d: it is not a number: %s" % (line, ','.join(row)))
                if not np.isfinite(ms) or np.isinf(value): # nan is a reading with overflow
                    raise ValueError("Line %d: it is not a valid number: %s" % (line, ','.join(row)))
                if last is not None and ms < last:
                    raise ValueError("Line %d: the time goes back (%g ms after %g ms)" % (line, ms, last))
                last = ms
                data.append(ms, value)
        if not data.n: raise ValueError("The file has no readings.")
        return data

    def quit(self):
        """QUIT button and window X"""
        self.stop_event.set()
        if self.poll_id:
            self.window.after_cancel(self.poll_id)
            self.poll_id = None
        if self.worker:
            self.worker.join((self.ser.timeout or 0) + 1) # wait for the current reading
        self.close_serial()
        self.window.destroy()


if __name__ == '__main__':
    window = Tk()
    # size used when the window is restored, or if it can not be maximized
    window.geometry('%dx%d' % (min(1800, window.winfo_screenwidth()), min(1000, window.winfo_screenheight() - 80)))
    try:
        if sys.platform.startswith('linux'):
            window.attributes('-zoomed', True)
        else:
            window.state('zoomed')
    except TclError:
        pass
    start = mclass(window)
    window.mainloop()


# CHANGES - 2026-12-18
#
# Structure
# - Measuring and drawing no longer share one loop. A thread (measure_loop) reads the
#   meter and passes the readings through a queue. The GUI (poll) empties the
#   queue and redraws with window.after() every REDRAW_TIME ms (10 times per second).
#   The plot no longer slows down the readings and the window does not freeze.
# - Only the thread uses the serial port while measuring. The options leave their command
#   in cmd_queue and the thread sends it between readings.
# - All the readings are kept in memory. "Moving window" only limits what is shown, so EXPORT
#   now saves everything since START (or CLEAR). Before, only the last points were left.
#   The CSV is written only when EXPORT is clicked.
#
# New options
# - NPLC selector (0.01, 0.1, 1, 10), default 1. Before it was fixed at 0.01.
# - Autozero checkbox, default on. Before it was always off.
# - Autorange checkbox, default off. When off, the 1000 V range is used: no range changes while
#   the voltage rises, but less resolution for low voltages.
# - SAVE PNG button: saves the plot to an image, asking for the file name.
# - "readings/sec" label: real measuring speed over the last WINDOW_TIME ms.
# - Help icon (?) that opens a window explaining every option, value and button.
# - Settings at the top of the file: PORT_LINUX, PORT_WINDOWS, SERIAL_TIMEOUT, NPLC_VALUES, NPLC, AUTOZERO, AUTORANGE,
#   REDRAW_TIME, MAX_PLOT_POINTS and OVERFLOW.
#
# Fixes
# - Units: the program measures VOLT:DC but showed "Vrms". Now it shows "Vdc".
# - Slowdown without moving window: each reading added a new curve. Now there is a single line,
#   updated with set_data(). Above MAX_PLOT_POINTS only the min and max of each group are drawn.
# - Memory: each START created another figure. Now figure and canvas are created only once.
# - Closing with the X while measuring ended in TclError. WM_DELETE_WINDOW now calls quit(),
#   which stops the thread, closes the port and then destroys the window.
# - QUIT (and the X) turns the VFD display of the meter back on before closing the port.
# - Bare "except:" in start_serial: now there is a specific message for port not found, no
#   permission, port in use, no answer, unreadable answer and invalid setting. A final bare
#   except reports anything else. After an error, START tries to connect again.
# - Fixed 10 V range, which overflowed with higher voltages: replaced by 1000 V or autorange. If there
#   is still an overflow (9.9e37) it shows "OVERFLOW", is saved as nan and is left out of scale and statistics.
# - clear_chart was both a method and a flag. The flag no longer exists.
# - Freeze when the meter did not answer: timeout was 0 and read() looped forever. Now it is
#   SERIAL_TIMEOUT (2 s, plus a margin for high NPLC) and an incomplete answer raises KeithleyTimeout, shown as a message.
# - Settings changed just before a serial error could be sent again, already out of date, after
#   reconnecting. START now discards them.
# - The window opened very small (524x138). It now opens maximized.
# - The plot had a fixed size and covered the title, and the buttons on small screens. It now
#   follows the window size.
# - The buttons are now in a single row at the bottom of the window, so they are always visible.
#   The help icon is next to them.
# - The Y axis always shows full values, without an offset such as +4.12e2.
# - The title shows "(SIMULATION)" when SIM = 1, so simulated data is not taken as real.
# - EXPORT and SAVE PNG report an error if the file can not be written.
# - The moving window is now really WINDOW_TIME long. Before, it was a fixed number of points.
#
# Windows
# - ValueError "Invalid RGBA argument: 'SystemButtonFace'" when starting: the window color is now
#   converted to RGB before giving it to matplotlib.
# - Serial port according to the system: PORT_LINUX or PORT_WINDOWS.
# - Port not found and port in use are also recognized on Windows. If the port does not exist, the
#   message lists the ports found.
# - Time is measured with time.perf_counter(), because time.monotonic() can have steps of about
#   16 ms on Windows.
#
# Other
# - Not changed: SIM = 1
# - pandas is no longer needed.
# - Old TODO list removed.
#
# CHANGES - after the first tests with the real meter
# - Moving the mouse over the plot shows the time and the voltage of the closest reading over it, in the
#   same style as fft.py. It also works while measuring. Right click removes the mark.
# - A little more room at the top and bottom of the plot, so that text always fits.
# - A wait of 0.05 s after each command without an answer (COMMAND_WAIT). Before, the settings were sent one after
#   the other, and the meter could have lost one, such as the range or the NPLC, without any error. This was found
#   with fft.py. The readings are not slower, because :READ? has an answer.
# - The settings are sent twice when connecting, in case one is lost.
# - Fixed: the text of the mouse was not shown if 0 V was out of the Y axis, for example with a steady voltage.
#
# CHANGES - 2026-12-23
# - The elapsed time since START or CLEAR is shown under the X axis, at the left, as minutes:seconds (and hours after
#   1 hour). It is updated every REDRAW_TIME, even when no reading arrives, and it keeps the last time after STOP.
# - The checkbox "Moving window" was replaced by "view" under the plot, with the time shown: 3 s (the same as the
#   moving window on, and the default), 10 s, 1 min, 5 min or all (the same as off).
# - Buttons under the plot to move along the readings: beginning, -1 min, -1 s, +1 s, +1 min and end, and the part
#   shown and the total time, as "12:30-12:33 / 15:00". While measuring, going back stops the plot there, and the
#   end follows the last readings again.
# - New button IMPORT: shows the readings of a file saved with EXPORT, instead of the ones on screen. If the file is
#   not valid, a message says the line.
# - The time axis is in minutes and seconds (m:ss, h:mm:ss from 1 hour), at round steps, with tenths of a second when
#   the steps are shorter than 1 s. Before it was in ms, and long logs showed numbers such as 3.72 1e6.
#
# CHANGES - 2026-12-24
# - The text of the mouse shows the time as the time axis, in minutes and seconds with hundredths (1:23.45, and
#   h:mm:ss.xx from 1 hour). Before it was in seconds (83.45 s).

# CHANGES - 2026-12-24 (simulation)
# - With SIM = 1, "SIMULATION" in red to the right of the title, so simulated data is not taken as real.
#
# CHANGES - 2026-12-24 (EXPORT)
# - EXPORT asks for the name of the file (logger.csv by default), and before replacing an existing one. Before, it
#   always replaced logger.csv in the current folder.
