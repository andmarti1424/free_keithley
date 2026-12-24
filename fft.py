#SOURCE
#https://download.tek.com/manual/2015-900-01(F-Aug2003)(User).pdf
#https://www.head-case.org/forums/topic/21432-the-keithley-2015-and-2016-audio-analysing-multi-meters-guide-to-behaviour-limitations-and-issues/
#https://www.eevblog.com/forum/testgear/keithley-2015-thd-with-fft-and-harmonic-graphs/
#https://www.eevblog.com/forum/testgear/continuing-the-keithley-2015-2015p-saga/

#to avoid the need of start serial with sudo
#stat /dev/ttyUSB0
#sudo usermod -a -G uucp mongo
#sudo reboot

"""
NOTES

#max FFT freq: 20440Hz

#Keithley 2015 does not allow to change OUTPUT data format to SREAL to increase FFT speed if using RS232! :(
my RS232 times are:
    17.6s with 19200 baudrate
    26.0s with 9600 baudrate
"""

# Some settings
PORT_LINUX = '/dev/ttyUSB0'
PORT_WINDOWS = 'COM3' # see the number in the Device Manager, Ports (COM & LPT)
SIM = 0 # do not interact with equipment, just sim data
DEBUG = 0 # print debug data on terminal
DISPLAY = 0 # display on or off
UPDATE_INTERVAL= 0.1 # in seconds, time between simulated measurements. Only used on sim.
POLL_TIME = 50 # in ms. How often the window looks for new results
COMMAND_WAIT = 0.05 # in seconds, after each command that has no answer, so the meter does not lose the next one.
                    # Do not lower it: with 0.02 the real meter lost commands and stopped answering
# max time without receiving anything from the meter, in seconds
TIMEOUT_CONNECT = 5
TIMEOUT = 15
TIMEOUT_BINS = 30 # the meter can take some seconds before it starts sending the FFT

DEFAULT_QTY_HARM = 8 # default number of harmonics to plot in graph
MAX_HARM_FREQ = 50000 # in Hz. The meter measures the harmonics up to 50 kHz
DEFAULT_SIGGEN_FREQ = 1000 # in Hz
DEFAULT_SIGGEN_AMP = 0.1 # in Vrms
MAX_SIGGEN_AMP = 2 # in Vrms. Safety limit
VPP_PER_VRMS = 2 * 2 ** 0.5 # only for a sine wave, the only shape of CH1
DEFAULT_DUMMY_RESISTANCE = 8 # in ohms
BOTTOM_DB = -100 # bottom dB in graph
SIGGEN_FREQS = [20, 40, 50, 60, 80, 100, 120, 200, 500, 1000, 2000, 4500, 5000, 10000, 20000] # in Hz. See bin_width()
IMPEDANCES = [4, 8, 16] # in ohms
BIN_WIDTH = 20 # in Hz. With 50 Hz it is 50, see bin_width()
OVERFLOW = 9e37 # the meter sends 9.9e37 when it has no valid value
MAX_BINS = 1022 # up to 20440 Hz. The meter accepts 1023, but the last one comes without a valid value
QUICK_MIN_BINS = 250 # quick FFT: at least up to 5 kHz...
QUICK_HARMONICS = 5 # ...and at least up to this harmonic
MAX_HARMONICS = 20 # with 'Audio', last harmonic to read
AUDIO_LOW = 1020 # in Hz. 'Audio' reads every bin up to here, and then only the harmonics
DEFAULT_FFT_SIZE = 'Audio' # or 'Quick' or 'Complete'

import sys
import matplotlib
matplotlib.use('TkAgg')
import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.ticker import AutoMinorLocator
from matplotlib.ticker import NullFormatter
from matplotlib.figure import Figure
from tkinter import *
from tkinter import ttk
import pandas as pd
import time
import math
import threading
from tkinter import messagebox, filedialog
import errno
from datetime import datetime
import queue
import traceback
import serial
from serial.tools import list_ports
from scipy.signal import find_peaks

WINDOWS = sys.platform == 'win32'
PORT = PORT_WINDOWS if WINDOWS else PORT_LINUX
SCALE = 1 # only changes on Windows, if the screen is too small for the original layout

def px(n):
    return round(n * SCALE)

def setup_window(window):
    """Open maximized, and reduce the layout (1040 pixels high) if it does not fit the screen, as on a
    1366x768 notebook"""
    global SCALE
    # 90 pixels for the title bar and the task bar
    SCALE = min(1, (window.winfo_screenheight() - 90) / 1040, window.winfo_screenwidth() / 1900)
    window.tk.call('tk', 'scaling', float(window.tk.call('tk', 'scaling')) * SCALE) # size of the fonts
    window.geometry('%dx%d' % (window.winfo_screenwidth(), window.winfo_screenheight() - 90))
    try:
        if WINDOWS: window.state('zoomed')
        else: window.attributes('-zoomed', True)
    except TclError:
        pass # this desktop can not maximize it

def bin_width(freq, internal=True):
    """Every bin is 20 Hz wide, except with 50 Hz from the internal generator: 50 is not a multiple of 20,
    so with 50 Hz bins each harmonic falls exactly in its own bin"""
    return 50 if internal and freq == 50 else BIN_WIDTH

def last_bin(width):
    """Last bin to ask for: the limit of the meter, or the one that reaches the same frequency"""
    return MAX_BINS * BIN_WIDTH // width

def bins_to_read(size, freq, internal=True):
    """Quantity of FFT bins to ask for, with Complete and Quick"""
    width = bin_width(freq, internal)
    if size == 'Complete': return last_bin(width)
    # 10 more, because a peak in the last bin can not be recognized
    minimum = QUICK_MIN_BINS * BIN_WIDTH // width
    return min(last_bin(width), max(minimum, round(QUICK_HARMONICS * freq / width)) + 10)

def harmonic_bins(freq, internal=True):
    """Bins of the fundamental and its harmonics, up to MAX_HARMONICS or the last bin"""
    width = bin_width(freq, internal)
    bins = {round(h * freq / width) for h in range(1, MAX_HARMONICS + 1)} if freq < OVERFLOW else set()
    return sorted(b for b in bins if 1 <= b <= last_bin(width))

def low_bins(freq, internal=True):
    """With Audio, quantity of bins from the first one that are all read"""
    return AUDIO_LOW // bin_width(freq, internal)

def bin_ranges(bins, low, near=0):
    """(first, last) ranges to ask for: the first 'low' bins, and then each bin, with 'near' neighbors at each side.
    Each request takes about as long as one more bin, so ranges with one bin or less between them are joined"""
    ranges = [[1, low]]
    for b in bins:
        first, last = max(1, b - near), min(MAX_BINS, b + near)
        if first - ranges[-1][1] <= 2: ranges[-1][1] = max(last, ranges[-1][1])
        else: ranges.append([first, last])
    return ranges

def bins_table():
    """What is read with each input frequency, for the help"""
    lines = ["  Frequency   Audio: 20-1020 Hz and      Quick          Complete"]
    for f in SIGGEN_FREQS:
        width = bin_width(f)
        above = [b * width for b in harmonic_bins(f) if b > low_bins(f)]
        audio = "%d harm. to %d Hz" % (len(above), above[-1]) if above else "nothing else"
        q, c = bins_to_read('Quick', f), bins_to_read('Complete', f)
        lines.append(" %6d Hz   %-21s %4d, %5d Hz  %4d, %5d Hz" % (f, audio, q, q * width, c, c * width))
    return '\n'.join(lines)

HELP_TEXT = """\
WHAT THIS PROGRAM DOES
----------------------
It measures how much an amplifier distorts. A pure tone goes into the
amplifier, the Keithley 2015 measures what comes out, and the program
shows the total distortion and a plot with every frequency found.

 generator -> amplifier input -> load (4, 8, 16 ohms) -> Keithley input

Each cycle, until STOP is clicked:
 1. The program sets the generator and the type of measurement.
 2. The meter measures frequency, level and distortion.
 3. The meter measures again, now with 20 Hz bins, and sends the FFT, or the
    part of it chosen in FFT size.
 4. The program draws the plot and starts again.
The FFT has hundreds of values and the serial port is slow, so each cycle
takes several seconds: about 17 with Complete and 7 with Quick (measured
with 1 kHz), and between 4 and 5 with Audio.

PARAMETERS
----------
- THD: harmonics only, compared with the fundamental (the tone).
- THDN: harmonics plus noise, compared with the signal.
- SINAD: the whole signal compared with noise and distortion, in dB. The
  higher, the cleaner.
- Harm. Qty: last harmonic included in THD, from 2 to 64. With 8, the
  harmonics 2 to 8 are added. It is disabled in THDN and SINAD, which by
  definition include everything that is not the fundamental. The meter
  measures the harmonics up to 50 kHz: at a high frequency only the ones up
  to there are used (5 at 10 kHz), with a message under the plot. With an
  external generator, from the second reading on.
- Use internal SIG-GEN (CH1): on, the tone comes from the meter. It is
  always a sine wave. Off, use your own generator, with a frequency that
  is a multiple of 20 Hz (50 Hz is only exact with the internal one).
- SIG-GEN frequency and amplitude: the amplitude can be typed in Vrms or
  Vpp, with a maximum of 2 Vrms (5.657 Vpp). Start low with an amplifier.
- FFT size: which part of the FFT is read from the meter. It can be changed
  while measuring, and is used from the next FFT. The quantity of bins of
  the plot is shown next to it.
    Audio: every bin from 20 to 1020 Hz, where mains hum and ripple are,
    and above that only the harmonics, up to the 20th. With 1 kHz: 2, 3, 4
    ... 20 kHz. It is the default, for everyday use.
    Quick: every bin up to the 5th harmonic, and never less than 5 kHz.
    Complete: the 1022 bins, up to 20440 Hz (408 with a 50 Hz tone). It is
    the only one that shows the noise up to 20 kHz.
- Y axis bottom, start freq., stop freq.: only change the view. They do
  not change the measurement.
- Calculate power, dummy load impedance: see below.
- debug: prints the serial port traffic on the terminal. The time that each
  step takes is always printed there, except in simulation.
- VFD display: turns the display of the meter on or off.
OVERFLOW in a result means that the meter had no valid value: check the
connections and the level of the signal.

WHAT THE METER DOES
-------------------
It takes samples of the input, calculates the FFT in its own processor
(DSP) and returns numbers. It does not return the samples.
 - Frequency of the fundamental, in Hz.
 - Level, in Vrms. The manual does not make clear if it is only the
   fundamental. With low distortion the difference is negligible.
 - THD or THDN in %, or SINAD in dB.
 - Magnitude of each FFT bin, in dB.

WHAT THE PROGRAM CALCULATES
---------------------------
 - THD and THDN in dB: 20 x log10(% / 100). For example, 0.1 % is -60 dB.
 - Frequency of each bin: bin number x 20 Hz (x 50 Hz with a 50 Hz tone).
 - Level of each bin relative to the highest one, which becomes 0 dB.
 - Peaks: the 10 highest of the visible part of the plot. With Audio, also
   every harmonic above 1020 Hz.
 - Power: Vrms x Vrms / load impedance. It is only right if the Keithley is
   measuring on that load.

HOW THE FFT IS CALCULATED
-------------------------
The meter compares the samples with a sine wave of 20 Hz, then 40 Hz, 60 Hz
and so on. If the signal contains that frequency the result is high, if
not it is close to zero. The FFT is a fast way to do all of them together.

Each result is kept in a "bin", a box for one frequency and its closest
neighbors. Here there is one every 20 Hz: bin 1 is 20 Hz, bin 50 is
1000 Hz. The width is 1 / capture time: 20 Hz means 50 ms of signal.

With 50 Hz from the internal SIG-GEN the bins are 50 Hz wide: bin 1 is
50 Hz, bin 2 is 100 Hz... because 50 is not a multiple of 20. Mains hum is
also 50 Hz in many countries, and can not be told apart from the signal.

The meter can return up to 1022 bins, which is 20440 Hz. Quick and Audio
ask for fewer. The magnitudes are the same, there are just fewer of them:

@BINS@

In the Audio column the tone counts as the 1st harmonic. Only the bins that
are drawn are read: 70 with 1 kHz.

Without internal SIG-GEN, Quick and Audio use the frequency measured by the
meter. Audio then also reads the two neighbors of each harmonic, and takes
the highest one, because the frequency may not be exact.

NO WINDOW (HANN, HAMMING) IS APPLIED
------------------------------------
A window reduces the energy that leaks to other bins when the signal does
not fit exactly in one. It must be applied to the samples, or to bins with
phase, and the meter only returns magnitudes. So it can not be done here.

Keithley does not document it, but the shape of the measured peaks matches
a rectangular window, which is the same as no window.

It is not a problem with the internal generator: all the frequencies
offered are multiples of the bin width, so each one falls exactly in its
bin. With an external generator that is not exact, the peak gets wider at
its base and can hide small harmonics.

HOW THE PLOT IS DRAWN
---------------------
- Horizontal axis: frequency, in logarithmic scale. From 100 to 1000 Hz
  there is the same distance as from 1000 to 10000 Hz.
- Vertical axis: level in dB, relative to the highest peak.
     -20 dB = 10 %      -40 dB = 1 %
     -60 dB = 0.1 %     -80 dB = 0.01 %
- Blue line: joins the values of all the bins. With Audio, above 1020 Hz
  there is only one vertical line for each harmonic: the space between them
  was not read, it does not mean that there is no noise.
- Cyan crosses: the highest peaks, and the harmonics above 1020 Hz of Audio.
- Red dotted line: peak closest to the cursor. Its frequency and level are
  shown below the plot.
Each new FFT replaces the previous one. There is no averaging.

HOW TO READ IT
--------------
- Highest peak: the fundamental.
- Peaks at 2, 3, 4... times its frequency: harmonics, that is, distortion.
- Peaks at 50 Hz: mains hum. At 100, 200, 300 Hz: ripple of the power
  supply (60 and 120, 240, 360 Hz in 60 Hz countries).
  150, 250 Hz and other multiples of 50 fall between two bins, and are seen
  in the closest ones (140 and 160, 240 and 260).
- Irregular line at the bottom: noise.
With tones of 20, 40, 50, 100 or 200 Hz, the tone or its harmonics can fall
on the hum or the ripple, and can not be told apart. 120 Hz is a
better choice with 50 Hz mains.

The internal generator has its own distortion: up to -64 dB (0.06 %) by
specification. To know yours, connect it straight to the meter input.

If the highest bin is not the one of the SIG-GEN, there is a WARNING on the
terminal: check the connections and the level.

MOUSE
-----
- Move: shows the closest value and peak.
- Wheel: zoom in or out.
- Click, hold and drag to the right: lowers the upper limit (stop freq.).
- Click, hold and drag to the left: raises the lower limit (start freq.).
  Going back before releasing the button undoes it. To see everything again
  use the wheel, or start freq. and stop freq.

BUTTONS
-------
- START / STOP: STOP interrupts the measurement and turns the generator
  off. If the meter does not confirm it, there is a warning. Incomplete data
  is discarded and the last complete plot remains.
- EXPORT: saves the last FFT (frequency and dB) to a CSV file. It asks for
  the name (fft.csv by default), and before replacing an existing file.
- QUIT: stops, turns the generator off and exits.
"""

class KeithleyTimeout(Exception):
    """The meter did not answer in time"""

class Stopped(Exception):
    """STOP was clicked during a measurement"""

class mclass:
    def __init__(self,  window):
        self.ser = serial.Serial()
        self.window = window

        self.running = False            # a measurement is in progress
        self.closing = False            # QUIT was clicked while measuring
        self.connected = False
        self.worker = None              # measuring thread, the only one that uses the port while running
        self.stop_event = threading.Event()
        self.abortable = False          # True while STOP can interrupt the communication
        self.results = queue.Queue()    # thread -> window: measurements
        self.cmd_queue = queue.Queue()  # window -> thread: commands to send between measurements
        self.worker_error = None        # (title, message) if the thread ended because of an error
        self.siggen_maybe_on = False    # the generator could not be turned off
        self.plot_packed = 0 # avoid a re pack when refreshing plot
        self.fundamental_vrms = None    # nothing measured yet
        self.drag = None # (x in pixels, start freq., stop freq.) when the mouse button was pressed

        self.str_measurement_type = StringVar()
        if SIM:
            np.random.seed(42) # for data sim
        else:
            self.window.after(100, self.start_serial)

        # FFT data for plot
        self.x1 = []
        self.y1 = []
        if SIM:
            #self.x1 = [20, 50, 100, 200, 500, 900, 1000, 1060, 1080, 2000, 5000, 7500, 10000, 20000]
            #self.y1 = [-80, -70, -60, -82, -56, -75, 0, -70, -65, -70, -85, -82, -92, -75]
            df=pd.read_csv("fft_testdata.csv")
            # the file has 750 bins. The rest, up to MAX_BINS, is made up noise
            extra = MAX_BINS - len(df)
            self.x1 = df["bin"].values.tolist() + [BIN_WIDTH * (len(df) + i + 1) for i in range(extra)]
            self.y1 = df["dB"].values.tolist() + np.random.uniform(-110, -92, extra).tolist()
        self.sim_y = self.y1

        #setup UI
        #self.window['bg'] = 'silver'

        self.lbl_title = Label(window, text='Keithley 2015 - FFT measurement', fg='#1C5AAC', font=('Courier New', 24, 'bold'), background=self.window['bg'])
        self.lbl_title.pack(ipady=15, expand=False, side=TOP)
        if SIM: # so simulated data is not taken as real
            Label(window, text="SIMULATION", fg='red', font=('Courier New', 24, 'bold'), background=self.window['bg']).place(in_=self.lbl_title, relx=1, x=20, rely=0.5, anchor='w')

        self.lbl_harm_qty = Label(window, text = "Measure:", font=('Courier New', 18), background=self.window['bg'])
        self.lbl_harm_qty.place(x = px(40), y = px(100))

        self.lbl_harm_qty = Label(window, text = "Harm. Qty", font=('Courier New', 18), background=self.window['bg'])
        self.lbl_harm_qty.place(x = px(40), y = px(200))
        self.str_harm_qty = StringVar()
        self.str_harm_qty.set(DEFAULT_QTY_HARM)
        self.str_dB = StringVar()
        self.etr_THD = Entry(window, textvariable=self.str_dB, font=('Courier New', 18), width=14, state=DISABLED)
        self.etr_harm_qty = Entry(window, textvariable=self.str_harm_qty, font=('Courier New', 18), width=4)
        self.etr_harm_qty.place(x = px(245), y = px(200))

        self.siggenFrame = LabelFrame(window, text="", height=px(210), width=px(550), background=self.window['bg'])
        self.siggenFrame.place(x = px(30), y = px(270))
        self.lbl_SIGGEN = Label(self.siggenFrame, text="Use internal SIG-GEN (CH1)", font=('Courier New', 18), wraplength=px(200), justify='left', background=self.window['bg'])
        self.lbl_SIGGEN.place(x = px(10), y = px(10))
        self.chk_SIGGEN_var = IntVar()
        self.chk_SIGGEN = Checkbutton(self.siggenFrame, variable=self.chk_SIGGEN_var, onvalue = 1, offvalue = 0, height=1, width = 1, font='Helvetica 22', command=self.internal_SIGGEN_click, background=self.window['bg'])
        self.chk_SIGGEN.select()
        self.chk_SIGGEN.place(x = px(215), y = px(10))
        self.lbl_SIGGEN_freq = Label(self.siggenFrame, text="SIG-GEN frequency", font=('Courier New', 18), wraplength=px(150), justify='left', background=self.window['bg'])
        self.lbl_SIGGEN_hz = Label(self.siggenFrame, text="Hz", font=('Courier New', 18), wraplength=px(150), justify='left', background=self.window['bg'])

        self.str_SIGGEN_freq = StringVar()
        self.str_SIGGEN_freq.set(DEFAULT_SIGGEN_FREQ)
        self.cmb_SIGGEN_freq = ttk.Combobox(self.siggenFrame, values=SIGGEN_FREQS, textvariable=self.str_SIGGEN_freq, font=('Courier New', 18), width=13)
        self.cmb_SIGGEN_freq['state'] = 'readonly'
        self.cmb_SIGGEN_freq.bind('<<ComboboxSelected>>', self.show_bins)


        self.lbl_SIGGEN_amp = Label(self.siggenFrame, text="SIG-GEN amplitude", font=('Courier New', 18), wraplength=px(150), justify='left', background=self.window['bg'])
        self.str_SIGGEN_amp = StringVar()
        self.str_SIGGEN_amp.set(DEFAULT_SIGGEN_AMP)
        self.etr_SIGGEN_amp = Entry(self.siggenFrame, textvariable=self.str_SIGGEN_amp, font=('Courier New', 18), width=14, state=DISABLED)
        self.siggen_unit = 'Vrms' # unit of the value now in the entry
        self.str_SIGGEN_unit = StringVar()
        self.str_SIGGEN_unit.set(self.siggen_unit)
        self.cmb_SIGGEN_unit = ttk.Combobox(self.siggenFrame, values=['Vrms', 'Vpp'], textvariable=self.str_SIGGEN_unit, font=('Courier New', 18), width=4)
        self.cmb_SIGGEN_unit['state'] = 'readonly'
        self.cmb_SIGGEN_unit.bind('<<ComboboxSelected>>', self.change_SIGGEN_unit)
        self.internal_SIGGEN_click(show_bins=False) # FFT size does not exist yet

        self.powerFrame = LabelFrame(window, text="", height=px(180), width=px(550), background=self.window['bg'])
        self.powerFrame.place(x = px(30), y = px(840))
        self.lbl_power = Label(self.powerFrame, text="Calculate power", font=('Courier New', 18), wraplength=px(150), justify='left', background=self.window['bg'])
        self.lbl_power.place(x = px(10), y = px(10))
        self.chk_power_var = IntVar()
        self.chk_power = Checkbutton(self.powerFrame, variable=self.chk_power_var, onvalue = 1, offvalue = 0, height=1, width = 1, font='Helvetica 22', command=self.chk_power_click, background=self.window['bg'])
        self.chk_power.select()
        self.chk_power.place(x = px(190), y = px(10))
        self.lbl_impedance = Label(self.powerFrame, text="dummy load impedance", font=('Courier New', 18), wraplength=px(150), justify='left', background=self.window['bg'])
        self.str_impedance = StringVar()
        self.str_impedance.set(DEFAULT_DUMMY_RESISTANCE)
        self.lbl_ohms = Label(self.powerFrame, text="ohms", font=('Courier New', 18), wraplength=px(150), justify='left', background=self.window['bg'])
        self.cmb_impedance = ttk.Combobox(self.powerFrame, values=IMPEDANCES, textvariable=self.str_impedance, font=('Courier New', 18), width=13)
        self.cmb_impedance['state'] = 'readonly'
        self.cmb_impedance.place(x = px(215), y = px(80))
        self.cmb_impedance.bind('<<ComboboxSelected>>', self.update_power)

        # power details
        self.str_power_calculated = StringVar()
        self.lbl_power_calculated = Label(self.powerFrame, textvariable=self.str_power_calculated, font=('Courier New', 18), foreground='blue', background=self.window['bg'])
        self.lbl_power_calculated.place(x = px(215), y = px(140))
        self.chk_power_click()

        # VFD display
        fm = Frame(window)
        self.lbl_display = Label(fm, text="VFD display", font=('Courier New', 12), wraplength=px(150), justify='left', background=self.window['bg'])
        self.chk_display_var = IntVar()
        self.chk_display = Checkbutton(fm, variable=self.chk_display_var, onvalue = 1, offvalue = 0, height=1, width = 1, font=('Courier New', 12), command=self.chk_display_click, background=self.window['bg'])
        if DISPLAY: self.chk_display.select()
        self.chk_display.pack(side=RIGHT)
        self.lbl_display.pack(side=RIGHT)
        # debug check
        self.lbl_debug = Label(fm, text="debug", font=('Courier New', 12), wraplength=px(150), justify='left', background=self.window['bg'])
        self.chk_debug_var = IntVar()
        self.chk_debug = Checkbutton(fm, variable=self.chk_debug_var, onvalue = 1, offvalue = 0, height=1, width = 1, font=('Courier New', 12), command=self.chk_debug_click, background=self.window['bg'])
        if DEBUG: self.chk_debug.select()
        self.chk_debug.pack(side=RIGHT)
        self.lbl_debug.pack(side=RIGHT)
        fm.pack(side=BOTTOM, anchor="se", padx=10, pady=20)

        #FFT size
        self.lbl_fftsize = Label(window, text="FFT size", font=('Courier New', 18), background=self.window['bg'])
        self.lbl_fftsize.place(x = px(40), y = px(660))
        self.str_fftsize = StringVar()
        self.str_fftsize.set(DEFAULT_FFT_SIZE)
        self.cmb_fftsize = ttk.Combobox(window, values=['Audio', 'Quick', 'Complete'], textvariable=self.str_fftsize, font=('Courier New', 18), width=9)
        self.cmb_fftsize['state'] = 'readonly'
        self.cmb_fftsize.bind('<<ComboboxSelected>>', self.change_fftsize)
        self.cmb_fftsize.place(x = px(245), y = px(660))
        self.str_bins = StringVar()
        self.lbl_bins = Label(window, textvariable=self.str_bins, font=('Courier New', 18), foreground='blue', background=self.window['bg'])
        self.place_unit(self.lbl_bins, self.cmb_fftsize)
        self.show_bins()

        #y axis bottom value
        self.str_ybottom = StringVar()
        self.str_ybottom.set(BOTTOM_DB)
        self.cmb_ybottom = ttk.Combobox(window, values=[-60, -65, -70, -75, -80,-85, -90, -95, -100, -105, -110, -115, -120], textvariable=self.str_ybottom, font=('Courier New', 18), width=13)
        self.cmb_ybottom['state'] = 'readonly'
        self.cmb_ybottom.place(x = px(245), y = px(700))
        self.lbl_db2 = Label(window, text = "dB", font=('Courier New', 18), background=self.window['bg'])
        self.place_unit(self.lbl_db2, self.cmb_ybottom)
        self.lbl_ybottom = Label(window, text="Y axis bottom", font=('Courier New', 18), wraplength=px(200), justify='left', background=self.window['bg'])
        self.lbl_ybottom.place(x = px(40), y = px(700))

        #start freq
        self.str_startfreq = StringVar()
        self.str_startfreq.set(20)
        self.cmb_startfreq = ttk.Combobox(window, values=[20, 40, 50, 100, 200, 400, 500, 1000], textvariable=self.str_startfreq, font=('Courier New', 18), width=13)
        self.cmb_startfreq['state'] = 'readonly'
        self.cmb_startfreq.place(x = px(245), y = px(740))
        self.lbl_Hz2 = Label(window, text = "Hz", font=('Courier New', 18), background=self.window['bg'])
        self.place_unit(self.lbl_Hz2, self.cmb_startfreq)
        self.lbl_ystartfreq = Label(window, text="start freq.", font=('Courier New', 18), wraplength=px(200), justify='left', background=self.window['bg'])
        self.lbl_ystartfreq.place(x = px(40), y = px(740))

        #stop freq
        self.str_stopfreq = StringVar()
        self.str_stopfreq.set(20000)
        self.cmb_stopfreq = ttk.Combobox(window, values=[2000, 4000, 5000, 10000, 20000], textvariable=self.str_stopfreq, font=('Courier New', 18), width=13)
        self.cmb_stopfreq['state'] = 'readonly'
        self.cmb_stopfreq.place(x = px(245), y = px(780))
        self.lbl_Hz3 = Label(window, text = "Hz", font=('Courier New', 18), background=self.window['bg'])
        self.place_unit(self.lbl_Hz3, self.cmb_stopfreq)
        self.lbl_ystopfreq = Label(window, text="stop  freq.", font=('Courier New', 18), wraplength=px(200), justify='left', background=self.window['bg'])
        self.lbl_ystopfreq.place(x = px(40), y = px(780))


        for cmb in (self.cmb_ybottom, self.cmb_startfreq, self.cmb_stopfreq):
            cmb.bind('<<ComboboxSelected>>', self.replot)

        # measurement results
        self.lbl_Fundamental = Label(window, text = "Fundamental", font=('Courier New', 18), background=self.window['bg'])
        self.lbl_Fundamental.place(x = px(40), y = px(520))
        self.str_hz = StringVar()
        self.etr_hz = Entry(window, textvariable=self.str_hz, font=('Courier New', 18), width=14, state=DISABLED)
        self.etr_hz.place(x = px(245), y = px(500))
        self.lbl_freq = Label(window, text = "Hz", font=('Courier New', 18), background=self.window['bg'])
        self.place_unit(self.lbl_freq, self.etr_hz)
        self.lbl_vac = Label(window, text = "Vac rms", font=('Courier New', 18), background=self.window['bg'])
        self.str_vac = StringVar()
        self.etr_vac = Entry(window, textvariable=self.str_vac, font=('Courier New', 18), width=14, state=DISABLED)
        self.etr_vac.place(x = px(245), y = px(540))
        self.place_unit(self.lbl_vac, self.etr_vac)
        self.str_measurement_type = StringVar()

        self.lbl_THD = Label(window, textvariable=self.str_measurement_type, font=('Courier New', 18), background=self.window['bg'])
        self.lbl_THD.place(x = px(40), y = px(600))
        self.etr_THD.place(x = px(245), y = px(580))
        self.lbl_db = Label(window, text = "dB", font=('Courier New', 18), background=self.window['bg'])
        self.place_unit(self.lbl_db, self.etr_THD)
        self.lbl_percentage = Label(window, text = "%", font=('Courier New', 18), background=self.window['bg'])
        self.str_perc = StringVar()
        self.etr_perc_THD = Entry(window, textvariable=self.str_perc, font=('Courier New', 18), width=14, state=DISABLED)
        self.etr_perc_THD.place(x = px(245), y = px(620))

        # TYPE OF MEASUREMENT radio button
        self.rad_var = IntVar()
        self.rad_values = ["THD", "THDN", "SINAD"]
        self.rad_thd = Radiobutton(window, variable=self.rad_var, text=self.rad_values[0], value=0, font=('Courier New', 18), command=self.change_measurement_type, background=self.window['bg'])
        self.rad_thd.invoke()
        self.rad_thd.select()
        self.rad_thd.place(x = px(230), y = px(60))
        self.rad_thdn = Radiobutton(window, variable=self.rad_var, text=self.rad_values[1], value=1, font=('Courier New', 18), command=self.change_measurement_type, background=self.window['bg'])
        self.rad_thdn.place(x = px(230), y = px(100))
        self.rad_sinad = Radiobutton(window, variable=self.rad_var, text=self.rad_values[2], value=2, font=('Courier New', 18), command=self.change_measurement_type, background=self.window['bg'])
        self.rad_sinad.place(x = px(230), y = px(140))

        # buttons
        self.but_quit = Button(window, text="QUIT", command=self.quit, font=('Courier New', 18))
        self.but_quit.place(x = px(620), y = px(980))
        self.but_start = Button(window, text="START", command=self.change_state, font=('Courier New', 18))
        self.but_start.place(x = px(760), y = px(980))
        self.but_export = Button(window, text="EXPORT", command=self.export, font=('Courier New', 18))
        self.but_export.place(x = px(900), y = px(980))

        self.but_help = Canvas(window, width=px(44), height=px(44), highlightthickness=0, cursor='hand2', background=self.window['bg'])
        self.but_help.create_oval(px(2), px(2), px(42), px(42), fill='#1C5AAC', outline='')
        self.but_help.create_text(px(22), px(22), text='?', fill='white', font=('Courier New', 18, 'bold'))
        self.but_help.bind('<Button-1>', self.show_help)
        self.but_help.place(x = px(1050), y = px(980))
        self.help_window = None

        # label for cursor location
        self.str_harm_details = StringVar()
        self.lbl_harm_details = Label(window, textvariable=self.str_harm_details, font=('Courier New', 18, 'bold'), background=self.window['bg'])
        self.lbl_harm_details.place(x = px(600), y = px(840))
        self.vline = None
        self.annotate = None
        self.plotline = None
        self.plotpeaks = None
        self.current_peak = None
        self.peaks_indexes = []
        self.joined = 0 # quantity of points of the plot joined by a line. The rest are single harmonics

        #focus
        self.etr_harm_qty.icursor(1)
        self.etr_harm_qty.focus_set()
        #self.but_start.focus_set()
        #END UI

    def place_unit(self, unit, field):
        """Put a unit (Hz, dB...) to the right of its field, whatever the width of the field is"""
        unit.place(in_=field, relx=1, x=px(8), rely=0.5, anchor='w')
        unit.lift()

    def show_help(self, event=None):
        if self.help_window and self.help_window.winfo_exists():
            self.help_window.lift()
            return
        self.help_window = Toplevel(self.window)
        self.help_window.title("Help - Keithley 2015 FFT")
        self.help_window.transient(self.window)
        txt = Text(self.help_window, font=('Courier New', 12), width=78, height=36, padx=15, pady=15)
        txt.insert('1.0', HELP_TEXT.replace('@BINS@', bins_table()))
        txt.config(state='disabled')
        Button(self.help_window, text="CLOSE", command=self.help_window.destroy, font=('Courier New', 14)).pack(side=BOTTOM, pady=10)
        bar = Scrollbar(self.help_window, command=txt.yview)
        bar.pack(side=RIGHT, fill=Y)
        txt.config(yscrollcommand=bar.set)
        txt.pack(side=LEFT, fill=BOTH, expand=True)

    #### serial port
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
            self.send_cmd('*RST')
            self.send_cmd(':INITiate:CONTinuous OFF;:ABORt')
            self.send_cmd('*OPC?', TIMEOUT_CONNECT)
            resp = self.send_cmd('*IDN?', TIMEOUT_CONNECT)
            if DEBUG:
                print('version: {}'.format(repr(resp)))
            self.send_cmd(self.display_cmd())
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

    def update_power(self, event=None):
        """Power of the last measurement"""
        if self.chk_power_var.get() == 0 or self.fundamental_vrms is None: return
        if self.fundamental_vrms >= OVERFLOW:
            self.str_power_calculated.set('OVERFLOW')
            return
        power = self.fundamental_vrms ** 2 / int(self.str_impedance.get())
        self.str_power_calculated.set(format(self.fundamental_vrms, '.3f') + "Vrms - " + format(power, '.2f') + " W")

    # the meter only works in Vrms
    def siggen_vrms(self):
        """Amplitude of the entry in Vrms. Raises ValueError if it is not a number or is out of limits"""
        value = float(self.str_SIGGEN_amp.get().replace(',', '.'))
        if self.siggen_unit == 'Vpp': value /= VPP_PER_VRMS
        value = round(value, 3) # resolution of the generator: 1 mV
        if not 0 < value <= MAX_SIGGEN_AMP: raise ValueError("out of limits") # 0 V is no signal to measure
        return value

    def change_SIGGEN_unit(self, event=None):
        """Convert the value of the entry, so the real amplitude does not change with the unit"""
        unit = self.str_SIGGEN_unit.get()
        if unit == self.siggen_unit: return
        try:
            value = float(self.str_SIGGEN_amp.get().replace(',', '.'))
            value = value * VPP_PER_VRMS if unit == 'Vpp' else value / VPP_PER_VRMS
            self.str_SIGGEN_amp.set('%g' % round(value, 3))
        except ValueError:
            pass # not a number: START will report it
        self.siggen_unit = unit

    def read_params(self):
        """Check and collect what the thread needs, because it must not touch the window.
        Returns None if something is not valid, before sending anything to the meter"""
        harm = None # not used in THDN and SINAD
        if self.harm_is_used():
            try:
                harm = int(self.str_harm_qty.get())
                if not 2 <= harm <= 64: raise ValueError("out of limits")
            except ValueError:
                messagebox.showerror("Harm. Qty", "The quantity of harmonics must be a whole number between 2 and 64.")
                self.etr_harm_qty.focus_set()
                return None
        siggen = self.chk_SIGGEN_var.get() == 1
        amp = None
        if siggen:
            try:
                amp = self.siggen_vrms()
            except ValueError:
                messagebox.showerror("SIG-GEN amplitude", "The amplitude must be a number greater than 0, up to %g Vrms (%.3f Vpp)."
                                     % (MAX_SIGGEN_AMP, MAX_SIGGEN_AMP * VPP_PER_VRMS))
                self.etr_SIGGEN_amp.focus_set()
                return None
        # these are chosen from a list, so they should always be valid
        try:
            freq = int(self.str_SIGGEN_freq.get())
            if freq not in SIGGEN_FREQS: raise ValueError("not in the list")
        except ValueError:
            messagebox.showerror("SIG-GEN frequency", "The frequency must be one of these, in Hz:\n\n%s" % ', '.join(map(str, SIGGEN_FREQS)))
            return None
        if self.chk_power_var.get() == 1:
            try:
                if int(self.str_impedance.get()) not in IMPEDANCES: raise ValueError("not in the list")
            except ValueError:
                messagebox.showerror("Dummy load impedance", "The impedance must be one of these, in ohms: %s" % ', '.join(map(str, IMPEDANCES)))
                return None
        note = ""
        if harm is not None and siggen and harm * freq > MAX_HARM_FREQ:
            # the meter measures the harmonics up to MAX_HARM_FREQ: only the ones up to there
            harm = max(2, MAX_HARM_FREQ // freq)
            note = "At %d Hz THD with %d harmonics (up to 50 kHz). " % (freq, harm)
        return {'harm': harm, 'siggen': siggen, 'amp': amp, 'freq': freq, 'size': self.str_fftsize.get(),
                'type': self.rad_values[int(self.rad_var.get())], 'note': note}

    #enable en setup internal SIG GEN
    def enable_siggen(self, p):
        if not SIM and p['siggen']:
            if DEBUG: print("Setting up internal SIGGEN")
            # twice before turning it on: if the command of the amplitude was lost, the output could be much higher.
            # Do not ask the meter for these settings here: it stopped answering the next measurement
            for i in range(2):
                #self.send_cmd(':SENS:DIST:FREQ:AUTO OFF')
                self.send_cmd(':OUTP:FREQ %d' % p['freq']) #;set frequency in Hz
                self.send_cmd(':OUTP:IMP HIZ') #;set high impedance source
                self.send_cmd(':OUTP:AMPL %.3f' % p['amp']) #;set amplitude in Vrms
                self.send_cmd(':OUTP:CHAN2 ISINE') #;select inverted sine
            self.send_cmd(':OUTP ON') #;turn on source

    def setup_thd_measurement(self, p):
        if DEBUG: print("setup THD measurement")
        self.send_cmd(':SENS:FUNC \'DIST\'')
        self.send_cmd(':SENS:DIST:TYPE ' + p['type'])
        if p['harm'] is not None: self.send_cmd(':SENS:DIST:HARM ' + "{0:02d}".format(p['harm']))
        self.send_cmd(':UNIT:DIST PERC')
        self.send_cmd(':SENS:DIST:SFIL NONE')
        #self.send_cmd(':SENS:DIST:SFIL CCITT')   #DOES NOT WORK
        #self.send_cmd(':SENS:DIST:SFIL C')   #DOES NOT WORK
        #self.send_cmd(':SENS:DIST:SFIL CCIRARM')   #DOES NOT WORK
        ##self.send_cmd(':SENS:DIST:SFIL A')
        #self.send_cmd(':SENS:DIST:SFIL CCIR')   #DOES NOT WORK

        self.send_cmd(':SENS:DIST:RANG:AUTO ON')
        #self.send_cmd(':SENS:DIST:FREQ:AUTO ON')

    def to_text(self, value):
        return format(value, '.6f') if abs(value) < OVERFLOW else 'OVERFLOW'

    def perc_to_dB(self, perc):
        if perc >= OVERFLOW: return 'OVERFLOW'
        return format(20 * math.log10(perc / 100), '.6f') if perc > 0 else '-'

    def check_fundamental(self, highest, freq):
        """The highest bin has to be the one of the generator"""
        if highest != freq:
            print("WARNING: the highest bin is %d Hz, not the SIG-GEN frequency (%d Hz). Check the connections and the level"
                  % (highest, freq), flush=True)

    def read_audio(self, freq, exact):
        """Read every bin up to AUDIO_LOW, and above that only the ones of the harmonics"""
        low = low_bins(freq, exact)
        width = bin_width(freq, exact)
        bins = harmonic_bins(freq, exact)
        # without a valid frequency there are no harmonics to look for, only the first bins
        # With the internal generator each harmonic is exactly in its bin. With an external one it may be in
        # a neighbor, so the highest of the three is used, unless the neighbors are other harmonics
        near = 0 if exact or freq < 4 * BIN_WIDTH else 1
        mag = {} # bin: magnitude
        for first, last in bin_ranges([b for b in bins if b > low], low, near):
            answer = self.send_cmd(':DIST:FFT:BINS? %d,%d' % (first, last), TIMEOUT_BINS)
            if isinstance(answer, str): answer = [answer] # only one bin
            mag.update((first + i, float(m)) for i, m in enumerate(answer) if float(m) <= 200)
        self.print_received(len(mag))

        best = [max((b for b in range(c - near, c + near + 1) if b in mag), key=mag.get, default=None) for c in bins if c > low]
        joined = [b for b in range(1, low + 1) if b in mag]
        best = joined + sorted({b for b in best if b is not None and b > low})
        if not best: raise ValueError("the FFT has no valid bins")
        max_mag = max(mag[b] for b in best)
        if exact: self.check_fundamental(max(best, key=mag.get) * width, freq)
        self.results.put(('fft', ([b * width for b in best], [mag[b] - max_mag for b in best], len(joined))))

    def print_received(self, n):
        self.print_time("%d bins received" % n)
        print("%s total: %.3f s" % (' ' * 13, time.perf_counter() - self.cycle_start), flush=True)

    def print_time(self, text, start=False):
        """Print the time of each step, and the seconds since the previous one"""
        now = time.perf_counter()
        if start: self.cycle_start = self.last_step = now
        clock = datetime.now().strftime('%H:%M:%S.%f')[:-3]
        print("%s  %-28s %7.3f s" % (clock, text, now - self.last_step), flush=True)
        self.last_step = now

    def measure_thd(self, p):
        """
        *RST                                       ;start from defaults
        :SENS:FUNC 'DIST'                          ;select distortion function
        :SENS:DIST:TYPE THD                        ;select THD type
        #:SENS:DIST:TYPE THDN                       ;select THDN type
        #:SENS:DIST:TYPE SINAD                      ;select SINAD type
        :SENS:DIST:HARM 06                         ;set highest harmonic to 6
        :UNIT:DIST:PERC                            ;select percent distortion
        #:SENS:DIST:FREQ:ACQuire                    ;acquire the frequency once
        :SENS:DIST:FREQ:AUTO ON                    ;turn AUTO on or off
        :SENS:DIST:SFIL NONE                       ;no shaping filter
        :SENS:DIST:RANG:AUTO ON                    ;turn on autoranging
        #:SENS:DIST:DIG 6')                         ; resolution - 4 to 7.
        :READ?                                     ;trigger one reading, the distortion measurement can be read from the bus
        #:SENS:DIST:FREQ:SET?                       ;return frequency calculated
        #:SENS:DIST:RMS?                            ;return the ACV RMS reading of input waveform
        :SENS:DIST:THD?                            ;return the THD reading for the last triggered reading
        #:UNIT:DIST:DB                              ;select DB distortion
        #:SENS:DIST:THDN?                           ;return the THD+N reading (number of harmonics depends on the last setting of harmonic number)
        #:SENS:DIST:HARM:MAGN? 02,06                ;query individual harmonic levels
        """
        if SIM:
            if self.stop_event.wait(UPDATE_INTERVAL): raise Stopped()
            perc, dB = ('', "72.086433") if p['type'] == 'SINAD' else ("0.019134", self.perc_to_dB(0.019134))
            self.results.put(('thd', {'hz': "1000.01300", 'vrms': 0.997453, 'dB': dB, 'perc': perc}))
            self.sim_y = list(self.sim_y)
            self.sim_y[2] -= 2
            if self.sim_y[2] <= -90: self.sim_y[2] += 75
            width = bin_width(p['freq'])
            if p['size'] == 'Audio':
                low = low_bins(p['freq'])
                bins = list(range(1, low + 1)) + [b for b in harmonic_bins(p['freq']) if b > low]
            else:
                low = bins_to_read(p['size'], p['freq'])
                bins = range(1, low + 1)
            self.results.put(('fft', ([b * width for b in bins], [self.sim_y[b-1] for b in bins], low)))
            return

        self.print_time("--- start", start=True)
        self.setup_thd_measurement(p)
        self.send_cmd(':SENS:DIST:FREQ:AUTO ON')

        # one single reading: in percent, or in dB for SINAD
        sinad = p['type'] == 'SINAD'
        self.send_cmd(':UNIT:DIST DB' if sinad else ':UNIT:DIST PERC')
        self.send_cmd(':READ?')
        # fundamental amplitude in Vrms
        vrms = float(self.send_cmd(':SENS:DIST:RMS?'))
        # frequency calculated
        hz = float(self.send_cmd(':SENS:DIST:FREQ:SET?'))
        # THD, THDN or SINAD of that reading
        dist = float(self.send_cmd(':SENS:DIST:' + p['type'] + '?'))
        if sinad:
            perc = ''
            dB = self.to_text(dist)
        else:
            perc = self.to_text(dist)
            dB = self.perc_to_dB(dist)
        if DEBUG: print("freq: %s Hz, amplitude: %s Vrms, %s: %s %%, %s dB" % (hz, vrms, p['type'], perc, dB))
        if p['harm'] is not None and 0 < hz < OVERFLOW and p['harm'] * hz > MAX_HARM_FREQ * 1.01:
            # external generator: the frequency is known now. From the next reading, only the harmonics up to 50 kHz
            p['harm'] = max(2, int(MAX_HARM_FREQ * 1.01 // hz))
            self.results.put(('note', "At %.0f Hz THD with %d harmonics (up to 50 kHz), from the next reading" % (hz, p['harm'])))
        self.print_time("%s measured" % p['type'])
        self.results.put(('thd', {'hz': self.to_text(hz), 'vrms': vrms, 'dB': dB, 'perc': perc}))

        self.setup_thd_measurement(p)
        freq = p['freq'] if p['siggen'] else hz
        width = bin_width(freq, p['siggen'])
        # this also sets the width of the bins, to the same value (below about 61 Hz)
        self.send_cmd(':SENS:DIST:FREQ %d' % width)
        self.send_cmd(':INIT')
        self.send_cmd('*OPC?')
        self.print_time("FFT calculated")

        if p['size'] == 'Audio':
            self.read_audio(freq, p['siggen'])
            return

        binsn = bins_to_read(p['size'], freq, p['siggen'])
        if DEBUG: print("input freq: ", hz, "bins: ", binsn)
        bins_raw = [float(i) for i in self.send_cmd(':DIST:FFT:BINS? 1,%s' % binsn, TIMEOUT_BINS)]
        self.print_received(len(bins_raw))

        # For some reason, the Keithley 2015 returns 9.91e+37 when it's out of
        # range, prune these values
        for i in range(0, len(bins_raw)):
            if bins_raw[i] > 200:
                print("Pruning FFT bins after and including {}".format(i))
                bins_raw=bins_raw[0:i]
                break
        if not bins_raw: raise ValueError("the FFT has no valid bins")

        # Normalize FFT
        max_mag = max(bins_raw)
        if DEBUG: print("Maximum magnitude of FFT = {}".format(max_mag))
        x = [(i + 1) * width for i in range(len(bins_raw))]
        if p['siggen']: self.check_fundamental(x[bins_raw.index(max_mag)], freq)
        self.results.put(('fft', (x, [i - max_mag for i in bins_raw], len(x))))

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

    def chk_power_click(self):
        if self.chk_power_var.get() == 0:
            self.lbl_impedance.place_forget()
            self.lbl_ohms.place_forget()
            self.cmb_impedance['state'] = 'disabled'
            self.cmb_impedance.place_forget()
            self.str_power_calculated.set("")
        else:
            self.cmb_impedance['state'] = 'readonly'
            self.lbl_impedance.place(x = px(10), y = px(80))
            self.place_unit(self.lbl_ohms, self.cmb_impedance)
            self.cmb_impedance.place(x = px(215), y = px(80))
            self.update_power()

    def internal_SIGGEN_click(self, show_bins=True):
        if show_bins: self.show_bins()
        if self.chk_SIGGEN_var.get() == 0:
            #self.etr_SIGGEN_freq.config(state = 'disabled')
            self.cmb_SIGGEN_freq.config(state = 'disabled')
            self.lbl_SIGGEN_freq.place_forget()
            #self.etr_SIGGEN_freq.place_forget()
            self.cmb_SIGGEN_freq.place_forget()
            self.etr_SIGGEN_amp.config(state = 'disabled')
            self.lbl_SIGGEN_amp.place_forget()
            self.etr_SIGGEN_amp.place_forget()
            self.lbl_SIGGEN_hz.place_forget()
            self.cmb_SIGGEN_unit.place_forget()
        else:
            #self.etr_SIGGEN_freq.config(state = 'normal')
            self.cmb_SIGGEN_freq.config(state = 'readonly')
            self.lbl_SIGGEN_freq.place(x = px(10), y = px(80))
            #self.etr_SIGGEN_freq.place(x = px(215), y = px(80))
            self.cmb_SIGGEN_freq.place(x = px(215), y = px(80))
            ##self.etr_SIGGEN_freq.icursor(len(self.str_SIGGEN_freq.get()))
            #self.etr_SIGGEN_freq.focus_set()
            self.cmb_SIGGEN_freq.focus_set()
            self.etr_SIGGEN_amp.config(state = 'normal')
            self.lbl_SIGGEN_amp.place(x = px(10), y = px(140))
            self.etr_SIGGEN_amp.place(x = px(215), y = px(140))
            self.place_unit(self.lbl_SIGGEN_hz, self.cmb_SIGGEN_freq)
            self.place_unit(self.cmb_SIGGEN_unit, self.etr_SIGGEN_amp)

    def show_bins(self, event=None):
        """Quantity of bins of the next FFT. When it arrives, poll() shows the real quantity"""
        if self.str_fftsize.get() != 'Complete' and self.chk_SIGGEN_var.get() == 0:
            self.str_bins.set("") # depends on the frequency that the meter finds
        elif self.str_fftsize.get() == 'Audio':
            freq = int(self.str_SIGGEN_freq.get())
            low = low_bins(freq)
            self.str_bins.set("%d bins" % (low + len([b for b in harmonic_bins(freq) if b > low])))
        else:
            self.str_bins.set("%d bins" % bins_to_read(self.str_fftsize.get(), int(self.str_SIGGEN_freq.get())))

    def change_fftsize(self, event=None):
        """It can be changed while measuring. The thread reads it just before asking for the bins"""
        if self.running:
            # the quantity of bins shown is still the one of the current plot, until the next FFT arrives
            self.params['size'] = self.str_fftsize.get()
            self.str_harm_details.set("%s: from the next FFT" % self.str_fftsize.get())
        else:
            self.show_bins()

    def harm_is_used(self):
        return self.rad_values[int(self.rad_var.get())] == 'THD'

    def change_measurement_type(self):
        self.etr_harm_qty.config(state = 'normal' if self.harm_is_used() else 'disabled')
        self.str_measurement_type.set(self.rad_values[int(self.rad_var.get())])
        if (self.rad_var.get() == 2): #SINAD
            self.lbl_percentage.place_forget()
            self.etr_perc_THD.place_forget()
        else:
            self.place_unit(self.lbl_percentage, self.etr_perc_THD)
            self.etr_perc_THD.place(x = px(245), y = px(620))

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
        self.str_harm_details.set("stopping...")

    def start(self):
        params = self.read_params()
        if params is None: return
        if not SIM and not self.start_serial(): return

        self.params = params
        self.running = True
        self.but_start['text'] = "STOP "
        self.etr_harm_qty.config(state = 'disabled')
        self.chk_SIGGEN.config(state = 'disabled')
        self.chk_power.config(state = 'disabled')
        self.rad_thd.config(state = 'disabled')
        self.rad_thdn.config(state = 'disabled')
        self.rad_sinad.config(state = 'disabled')
        self.cmb_SIGGEN_freq.config(state = 'disabled')
        self.etr_SIGGEN_amp.config(state = 'disabled')
        self.cmb_SIGGEN_unit.config(state = 'disabled')
        self.show_bins()
        self.str_harm_details.set(params['note'] + "measuring... each FFT takes several seconds")

        self.worker_error = None
        self.siggen_maybe_on = False
        self.results = queue.Queue()
        self.cmd_queue = queue.Queue()
        self.stop_event.clear()
        self.worker = threading.Thread(target=self.measure_loop, args=(params,), daemon=True)
        self.worker.start()
        self.poll()

    def finish(self):
        """The thread has ended, because of STOP, QUIT or an error"""
        self.running = False
        self.but_start.config(text = "START", state = 'normal')
        self.etr_harm_qty.config(state = 'normal' if self.harm_is_used() else 'disabled')
        self.chk_SIGGEN.config(state = 'normal')
        self.chk_power.config(state = 'normal')
        self.rad_thd.config(state = 'normal')
        self.rad_thdn.config(state = 'normal')
        self.rad_sinad.config(state = 'normal')
        self.cmb_SIGGEN_freq.config(state = 'readonly')
        self.etr_SIGGEN_amp.config(state = 'normal')
        self.cmb_SIGGEN_unit.config(state = 'readonly')
        self.str_harm_details.set("")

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

    def poll(self):
        """Runs every POLL_TIME ms while measuring. Only redraws if there is something new"""
        finished = not self.worker.is_alive() # check before emptying the queue, so nothing is lost
        try:
            while not self.results.empty(): self.show_result(*self.results.get())
        except Exception:
            traceback.print_exc() # an error when drawing must not prevent STOP and QUIT from working
        if finished: self.finish()
        else: self.window.after(POLL_TIME, self.poll)

    def show_result(self, kind, data):
        if kind == 'note':
            self.str_harm_details.set(data)
        elif kind == 'thd':
            self.str_hz.set(data['hz'])
            self.fundamental_vrms = data['vrms']
            self.str_vac.set(self.to_text(data['vrms']))
            self.str_perc.set(data['perc'])
            self.str_dB.set(data['dB'])
            self.update_power()
        else:
            self.x1, self.y1, self.joined = data
            self.str_bins.set("%d bins" % len(self.x1))
            if not self.plot_packed: self.plot()
            self.replot()

    #### measuring thread. It must never touch the window
    def measure_loop(self, p):
        try:
            self.abortable = True
            self.enable_siggen(p)
            while not self.stop_event.is_set():
                while not self.cmd_queue.empty(): self.send_cmd(self.cmd_queue.get())
                self.measure_thd(p)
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
            if not SIM: self.release_meter(p)

    def release_meter(self, p):
        """Interrupt whatever the meter is doing and turn the generator off"""
        try:
            self.ser.write(b'\x18') # ^X: clears any pending operation and output (user's manual, RS-232)
            self.ser.flush()
            # wait until it stops sending. If it ignored ^X, until the end of the FFT
            limit = time.monotonic() + TIMEOUT_BINS
            while self.ser.read(256) and time.monotonic() < limit: pass
            self.send_cmd(':ABOR')
            if p['siggen']:
                for i in range(2): self.send_cmd(':OUTP OFF') #;turn off source. Twice, in case one is lost
            self.send_cmd('*OPC?', TIMEOUT_CONNECT) # an answer means that the previous commands were processed
        except (KeithleyTimeout, serial.SerialException, OSError, ValueError):
            self.siggen_maybe_on = p['siggen']

    def plot(self):
        self.fig = Figure(figsize=(13 * SCALE, 7 * SCALE))
        ax = self.fig.add_subplot(111)
        # on Windows the color is a system name (SystemButtonFace) that matplotlib does not know
        self.fig.set_facecolor([c / 65535 for c in self.window.winfo_rgb(self.window['bg'])])
        ax.tick_params(labeltop=False, labelright=True,  labelsize=14)
        ax.set(xscale="log")
        ax.set_facecolor('xkcd:black')
        ax.set_ylabel('FFT Bin Magnitude, dB', fontsize=12, loc='center')
        ax.set_xlabel('Frequency, Hz', fontsize=12, loc='center')
        ax.grid(which="both", axis='both', color='slategray', linestyle='--', linewidth=0.7)
        #ax.set_xticks([20,50,100,200,500,1000,2000,5000,10000,20000], ["20", "50", "100", "200", "500", "1K", "2K", "5K", "10K", "20K"])
        ax.set_xlim([20, 20000])
        # la escala del eje Y cada 0.5 entre 0 y 5
        #ax.yaxis.set_ticks(np.arange(int(self.str_ybottom.get()), 0, 10), fontsize=20)
        ax.yaxis.set_ticks(np.arange(int(self.str_ybottom.get()), 0, 10))
        #ax.tick_params(axis='x',which='minor',direction='out',bottom=True,length=5)
        ax.tick_params(axis='y', which='minor', length=6, width='1', left='true', right='true')
        ax.set_ylim([int(self.str_ybottom.get()), 0])

        # these are created once and then only updated
        self.plotline, = ax.semilogx(self.x1, self.y1, '-', color='dodgerblue')
        self.plotpeaks, = ax.plot([], [], "P", color='cyan')
        self.vline = ax.axvline(x=20, color='red', ls=':', lw=2, visible=False)
        self.annotate = ax.annotate("", xy=(20, 0), color='cyan', fontsize=12, visible=False)

        # this set xticks have to be after semilogx
        ax.set_xticks([20,50,100,200,500,1000,2000,5000,10000,20000], ["20", "50", "100", "200", "500", "1K", "2K", "5K", "10K", "20K"])
        ax.yaxis.set_minor_locator(AutoMinorLocator(2))
        self.plot_packed = 1

        self.canvas = FigureCanvasTkAgg(self.fig, master=self.window)
        self.canvas.get_tk_widget().place(relx=.65, rely=.46, anchor="c")
        Misc.lower(self.canvas.get_tk_widget()) # behind the units, its margin is empty
        self.canvas.mpl_connect('scroll_event', self.mousewheel_move)
        self.canvas.mpl_connect('motion_notify_event', self.print_details)
        self.canvas.mpl_connect('button_press_event', self.button_press_callback)
        self.canvas.mpl_connect('button_release_event', self.button_release_callback)
        self.fig.tight_layout()

    def find_visible_peaks(self):
        """Positions in x1 of the visible single harmonics, and the 10 highest peaks of the visible line"""
        left, right = self.fig.axes[0].get_xlim()
        harmonics = [i for i in range(self.joined, len(self.x1)) if left <= self.x1[i] <= right]
        line = [i for i in range(self.joined) if left <= self.x1[i] <= right]
        if len(line) < 3: return harmonics
        peaks, peak_dict = find_peaks(self.y1[line[0]:line[-1]+1], height=(None, None), prominence=5)
        highest = np.argsort(peak_dict['peak_heights'])[::-1][:10]
        found = {int(i) + line[0] for i in peaks[highest]}
        # find_peaks does not see the first bin, where the fundamental is with 20 and 50 Hz
        if line[0] == 0 and self.y1[0] == max(self.y1): found.add(0)
        return sorted(found) + harmonics

    def set_xticks(self, ax):
        """Usual frequencies. If less than 3 are visible, the limits are added"""
        left, right = ax.get_xlim()
        ticks = [f for f in (20,50,100,200,500,1000,2000,5000,10000,20000) if left <= f <= right]
        if len(ticks) < 3: ticks = sorted(set(ticks + [left, right]))
        ax.set_xticks(ticks, ['%gK' % (f / 1000) if f >= 1000 else '%g' % f for f in ticks])
        ax.xaxis.set_minor_formatter(NullFormatter())

    def replot(self, event=None):
        """Update the plot with the current data and limits"""
        if not self.plot_packed: return
        if float(self.str_startfreq.get()) >= float(self.str_stopfreq.get()):
            # possible after zooming: the limit just chosen stays, and the other one goes to its end
            if event is not None and event.widget is self.cmb_stopfreq: self.str_startfreq.set(20)
            else: self.str_stopfreq.set(20000)
        ax = self.fig.axes[0]
        bottom = int(self.str_ybottom.get())
        ax.yaxis.set_ticks(np.arange(bottom, 0, 10))
        ax.set_ylim([bottom, 0])
        ax.set_xlim([float(self.str_startfreq.get()), float(self.str_stopfreq.get())])
        self.set_xticks(ax)
        # a line that joins the first points, and a vertical one for each harmonic. The nan separates them
        n = self.joined
        x = self.x1[:n] + [np.nan] + np.repeat(self.x1[n:], 3).tolist()
        y = self.y1[:n] + [np.nan] + [v for h in self.y1[n:] for v in (-300, h, np.nan)]
        self.plotline.set_data(x, y)
        self.peaks_indexes = self.find_visible_peaks()
        self.plotpeaks.set_data([self.x1[i] for i in self.peaks_indexes], [self.y1[i] for i in self.peaks_indexes])
        self.mark_peak()
        self.canvas.draw_idle()

    def mark_peak(self):
        """Vertical line and text on the peak closest to the cursor"""
        x = self.current_peak
        found = x is not None and x in self.x1
        self.vline.set_visible(found)
        self.annotate.set_visible(False)
        if not found: return
        self.vline.set_xdata([x, x])
        y = self.y1[self.x1.index(x)]
        if y != 0: # there is no room over the highest peak
            self.annotate.set_text("%s, %s" % (x, format(y, '.2f')))
            self.annotate.xy = (x, y) # matplotlib hides the text if this point is out of the plot
            self.annotate.set_position((x, y + 5))
            self.annotate.set_visible(True)

    def export(self):
        if not len(self.x1):
            messagebox.showerror("Export error", "No data to export")
            return
        # it asks before overwriting an existing file
        name = filedialog.asksaveasfilename(parent=self.window, title="Export", initialfile='fft.csv',
                                            defaultextension='.csv', filetypes=[("CSV file", "*.csv")])
        if not name: return # cancelled
        dict = {'bin': self.x1,'dB': self.y1}
        try:
            pd.DataFrame(dict).to_csv(name, index=False)
        except OSError as e:
            messagebox.showerror("Export error", "Could not write the file. Is it open in another program?\n\n%s" % e)
        else:
            messagebox.showinfo("Export", "Export completed - %s" % name)

    def find_nearest(self, array, value):
        array = np.asarray(array)
        idx = (np.abs(array - value)).argmin()
        return array[idx]

    def button_press_callback(self, event):
        if event.button == 1 and event.inaxes is not None:
            self.drag = (event.x, float(self.str_startfreq.get()), float(self.str_stopfreq.get()))

    def button_release_callback(self, event):
        self.drag = None

    def drag_limits(self, event):
        """Button held, as if stretching the plot: to the right the highest frequencies go out of view
        (lower Xmax), to the left the lowest ones do (higher Xmin). The limit moves the same distance
        as the mouse. It is calculated from where the button was pressed, so going back undoes it"""
        xinit, left, right = self.drag
        width = self.fig.axes[0].bbox.width
        factor = (right / left) ** ((event.x - xinit) / width) # because the scale is logarithmic
        new_left, new_right = left, right
        # at least a 1.5 ratio between both limits. Rounded to the width of a bin
        if factor > 1: new_right = min(right, -(-max(right / factor, left * 1.5) // BIN_WIDTH) * BIN_WIDTH)
        if factor < 1: new_left = max(left, min(left / factor, right / 1.5) // BIN_WIDTH * BIN_WIDTH)
        self.str_startfreq.set('%g' % new_left)
        self.str_stopfreq.set('%g' % new_right)
        self.replot()

    def print_details(self, event):
        if not len(self.x1): return
        if self.drag:
            self.drag_limits(event)
            return
        if event.inaxes is None: return
        # closest value to the cursor
        xval = min(self.x1, key=lambda x: abs(x-event.xdata))
        y = self.y1[self.x1.index(xval)]
        text = "cursor: " + str(xval).rjust(6, " ") + " Hz" + ', ' + str('{0:.2f}'.format(y)).ljust(4, " ") + " dB"

        # closest peak to the cursor
        if self.peaks_indexes:
            peak = min(self.peaks_indexes, key=lambda i: abs(self.x1[i]-event.xdata))
            self.current_peak = self.x1[peak]
            text += "\n%s %s Hz, %s dB" % ("peak:".ljust(7, " "), str(self.x1[peak]).rjust(6, " "), str('{0:.2f}'.format(self.y1[peak])).rjust(6, " "))
            self.mark_peak()
            self.canvas.draw_idle()
        self.str_harm_details.set(text)

    def mousewheel_move(self, event):
        freq_list = list()
        for d in range(1, 5, 1):
            for x in range(2, 11, 1):
                freq_list.append(x * (10 ** d))
                if d == 4 and x == 2: break

        ax = self.fig.get_axes()[0]
        left, right = ax.get_xlim()

        #sit in valid position according to previous freq_list values
        difference = lambda freq_list : abs(freq_list - left)
        left = min(freq_list, key=difference)
        difference = lambda freq_list : abs(freq_list - right)
        right = min(freq_list, key=difference)
        le = freq_list.index(left)
        ri = freq_list.index(right)

        new_left = left
        new_right = right

        #TODO
        #se divide la pantalla en 4 |-|-|-|-|
        #si está en extremo izq, no se mueve left y si right
        #si está en extremo derecho, no se mueve right y si left
        #en los otros dos se aumentan y disminuyen ambos
        #width = right - left
        #forth = width / 4
        #xcursor = event.x
        #print("\n\nleft:%d, xcursor:%d, width:%d, forth: %d, pos:%d" % (left, xcursor, width, forth, position))

        # at the end of the list that side stays where it is, and the other one can still move
        if event.button == "up":
            new_left = freq_list[min(le+1, len(freq_list)-1)]
            new_right = freq_list[max(ri-1, 0)]

        if event.button == "down":
            new_left = freq_list[max(le-1, 0)]
            new_right = freq_list[min(ri+1, len(freq_list)-1)]

        if new_left >= new_right: return # cannot zoom any longer

        self.str_startfreq.set(new_left)
        self.str_stopfreq.set(new_right)
        self.replot()





window = Tk()
setup_window(window)
start = mclass(window)
window.protocol("WM_DELETE_WINDOW", start.quit) # closing with the X does the same as QUIT
window.mainloop()


# CHANGES - 2026-12-18 (to run on Windows)
# - ValueError "Invalid RGBA argument: 'SystemButtonFace'": the window color is now converted to
#   RGB before giving it to matplotlib.
# - Serial port according to the system: PORT_LINUX or PORT_WINDOWS.
# - If the port can not be opened, the cause and the ports found are printed on the terminal.
# - On Windows the window opens maximized. If the screen is too small for the original layout,
#   positions, fonts and plot are reduced in the same proportion (setup_window and px).
#   On Linux the layout does not change.
#
# CHANGES - 2026-12-18 (SIG-GEN)
# - "Use internal SIG-GEN" is now "Use internal SIG-GEN (CH1)".
# - The amplitude can be entered in Vrms or Vpp. The meter always receives Vrms: Vrms = Vpp / 2.828,
#   valid for a sine wave. Changing the unit converts the value, so the real amplitude stays the same.
# - The amplitude is checked when clicking START: only numbers from 0 to 2 Vrms (5.657 Vpp) are
#   accepted (MAX_SIGGEN_AMP). Comma and point are both valid as decimal separator.
#
# CHANGES - 2026-12-18 (start, stop and exit)
# - Default amplitude of the generator: 0.1 Vrms. Before it was 1 Vrms.
# - One thread (measure_loop) does all the measuring and is the only one that uses the port while
#   running. It passes the results through a queue, and the window (poll) shows them.
#   The drawing thread no longer exists.
# - START no longer freezes the window during the first measurement.
# - STOP interrupts the measurement in progress: ^X clears the output of the meter, and then the
#   generator is turned off. Incomplete data is discarded.
# - STOP and START in a row: START is disabled until the previous thread ends, so there can not be
#   two measurements at the same time.
# - QUIT and the window X stop the measurement, turn off the generator, turn the VFD display back on,
#   and only then close the port and the window.
# - The generator is also turned off after any error. If that can not be confirmed, there is a warning.
# - The quantity of harmonics must be from 2 to 64. It is checked before sending anything to the meter.
# - If the meter does not answer there is an error message: after 5 seconds when connecting, 15 when
#   measuring and 30 when waiting for the FFT (TIMEOUT_CONNECT, TIMEOUT and TIMEOUT_BINS).
# - Connection errors are shown in a window with the probable cause. START connects again.
# - The plot only redraws with new data or when the user changes something. Before, it redrew all the
#   time and used a whole processor core.
# - The plot stopped updating when the mouse left the axes or the zoom reached its limit.
# - Zooming out with the wheel was blocked when only one side had reached its limit.
# - Y axis bottom, start and stop freq. now also work after STOP.
# - The power shown belongs to the last measurement. Before, it was one measurement late.
# - The figure is created with Figure instead of pyplot, which opened a second hidden window.
# - The limits of the zoom, and the cursor and peak marks, are updated on the same plot instead of
#   adding and removing lines each time.
# - Code that was no longer used in these parts was removed.
#
# CHANGES - 2026-12-18 (frequencies and help)
# - 2000 and 5000 Hz added to the SIG-GEN frequencies. Both read the 1023 bins, up to 20460 Hz.
# - Help icon (?): explains the parameters, what the meter measures and returns, what the program
#   calculates, how the FFT and the plot are made, and why there is no Hann or Hamming window.
#
# CHANGES - 2026-12-18 (THD in dB and Harm. Qty)
# - THD and THDN in dB are calculated from the reading in %: dB = 20 * log10(% / 100). Before, they came
#   from a second reading and did not match exactly. Each cycle now has one measurement less.
#   SINAD only exists in dB, so it is read straight from the meter.
# - Harm. Qty is disabled with THDN and SINAD, where it has no effect, and it is not sent to the meter.
#
# CHANGES - 2026-12-18 (bins, mouse and checks)
# - From this revision on, the FFT goes from 750 to 1023 bins with a 1 kHz signal: from 15000 to 20460 Hz.
#   The same quantity is now used for every frequency. The old table, BINS_BY_INPUT_FRQ, had the
#   quantities of the automatic mode, with wider bins, but the program always uses 20 Hz bins.
# - "FFT size" combo: Complete (default) or Quick, which reads fewer bins and takes less time.
#   It can be changed while measuring: it is used from the next FFT.
# - The quantity of bins is shown next to that combo.
# - With an external generator, Quick uses the frequency measured by the meter. Before, the quantity
#   of bins depended on the last SIG-GEN frequency selected, even if it was not in use.
# - Click, hold and drag over the plot: to the right lowers the upper limit of the X axis, to the left
#   raises the lower one. The limit now moves the same distance as the mouse (before, it moved faster),
#   and going back before releasing the button undoes it.
# - The units (Hz, Vac rms, dB, %, ohms) and the Vrms / Vpp combo were partly covered by the fields. They
#   are now placed according to the real width of each field, which depends on the fonts of the system.
# - If less than 3 of the usual frequencies are visible on the X axis, its limits are labeled too.
# - START also checks that the SIG-GEN frequency and the impedance (4, 8 or 16 ohms) are valid.
# - 2 ohms removed from the dummy load impedance list.
# - VFD display checkbox verified: when connecting, stopped and while measuring.
# - These three points were removed from the TODO list at the top, because they are done.
# - Fixed: choosing a stop freq. lower than the start freq. (possible after zooming) inverted the X axis.
# - Fixed: EXPORT failed without any message if fft.csv was open in another program.
# - Fixed: if the meter had no valid value it was shown as a huge number, also in the power. Now it
#   shows OVERFLOW.
# - Fixed: a change of VFD display could be lost if STOP was clicked at the same time.
# - Fixed: an error when drawing could have prevented STOP and QUIT from working.
# - Simulation: a new FFT every 0.1 seconds (UPDATE_INTERVAL). One of today's revisions had left it in
#   1 second and the plot looked slow. It does not affect the real meter.
# - The simulation also has every bin. The ones above 750 are made up noise, because the test file has 750.
#
# CHANGES - 2026-12-18 (after the first tests with the real meter)
# - Maximum quantity of bins: 1022, up to 20440 Hz. It was 1023, but the meter returned the last one
#   without a valid value and "Pruning FFT bins" was printed every time.
# - The time of each step (hours:minutes:seconds.milliseconds) is printed on the terminal, with the
#   seconds it took, to see where the time goes. Not in simulation.
# - Confirmed with the meter: 20 Hz bins up to 20 kHz. With 1 kHz, each cycle takes about 17 seconds with
#   Complete and 7 with Quick. Most of it is the meter sending the bins.
# - Time of each step with the meter, 1 kHz and Complete: THD 1.6 s, calculating the FFT 1.4 s and receiving
#   the 1022 bins 13.8 s. So the only way to make it faster is to ask for fewer bins.
# - New option in FFT size: Audio. It reads every bin from 20 to 1020 Hz, to see mains hum and ripple, and
#   above that only the harmonics, up to the 20th (AUDIO_LOW and MAX_HARMONICS). With 1 kHz: 2, 3, 4... 20 kHz.
#   They are 70 bins instead of 1022. Checked with the meter (test_bins.py): one single bin can be read, in
#   0.032 s, and the 51 from 20 to 1020 Hz take 0.705 s. The first version also read the neighbors of each
#   harmonic, 108 bins, and each cycle took 4.8 s. Now the neighbors are only read with an external generator.
#   The harmonics above 1020 Hz are drawn as vertical lines. EXPORT saves the same points of the plot.
#   Measured with the meter: THD 1.57 s, calculating the FFT 1.35 s and receiving 70 bins 1.33 s. 4.25 s in total.
# - Audio is the default FFT size.
# - No wait after the commands that have an answer. The one after the others is COMMAND_WAIT, 0.05 s. It was
#   tested with 0.02 s: the meter lost commands and stopped answering, so it stays at 0.05.
# - Confirmed with the meter: if it stops answering, there is an error message after 15 seconds.
# - 50 Hz added to the SIG-GEN frequencies. Only with it the bins are 50 Hz wide instead of 20, so each
#   harmonic falls exactly in its bin. Audio: bins 1 to 20. Quick: 110, up to 5500 Hz. Complete: 408,
#   up to 20400 Hz.
# - If the highest bin is not the SIG-GEN frequency, there is a warning on the terminal.
# - Safety: the settings of the generator are sent twice before turning it on, and the command to turn it off is
#   also sent twice. If the command of the amplitude was lost, the meter would use its own default, 0.5 Vrms.
#   Asking the meter for them (:OUTP:AMPL?, :OUTP?...) was tried and removed: the real meter then stopped
#   answering in the next measurement.
# - Fixed: with Audio and an external generator, the measurement ended with an error if there was no signal.
# - Fixed: the peak of the fundamental was not marked with 20 and 50 Hz, because it is in the first bin.
# - Fixed: the text of the peak was not shown if 20 Hz was out of the X axis, after zooming.
# - bin_to_freq_mid() and its constants removed. They were not used any longer.
# - Help updated with all of the above.
#
# BINS READ WITH EACH FREQUENCY, and the frequency of the last one. Bins are 20 Hz wide (50 Hz wide with 50 Hz).
# Audio: every bin up to 1020 Hz plus the harmonics above it, with the internal generator.
#    Frequency     Originally        Audio             Quick             Complete
#       20 Hz    1023, 20460 Hz      51,  1020 Hz     260,  5200 Hz    1022, 20440 Hz
#       40 Hz    1023, 20460 Hz      51,  1020 Hz     260,  5200 Hz    1022, 20440 Hz
#       50 Hz    not available       20,  1000 Hz     110,  5500 Hz     408, 20400 Hz
#       60 Hz     833, 16660 Hz      54,  1200 Hz     260,  5200 Hz    1022, 20440 Hz
#       80 Hz    1023, 20460 Hz      59,  1600 Hz     260,  5200 Hz    1022, 20440 Hz
#      100 Hz    1000, 20000 Hz      61,  2000 Hz     260,  5200 Hz    1022, 20440 Hz
#      120 Hz     833, 16660 Hz      63,  2400 Hz     260,  5200 Hz    1022, 20440 Hz
#      200 Hz    1000, 20000 Hz      66,  4000 Hz     260,  5200 Hz    1022, 20440 Hz
#      500 Hz     900, 18000 Hz      69, 10000 Hz     260,  5200 Hz    1022, 20440 Hz
#     1000 Hz     750, 15000 Hz      70, 20000 Hz     260,  5200 Hz    1022, 20440 Hz
#     2000 Hz    not available       61, 20000 Hz     510, 10200 Hz    1022, 20440 Hz
#     4500 Hz     733, 14660 Hz      55, 18000 Hz    1022, 20440 Hz    1022, 20440 Hz
#     5000 Hz    not available       55, 20000 Hz    1022, 20440 Hz    1022, 20440 Hz
#    10000 Hz     735, 14700 Hz      53, 20000 Hz    1022, 20440 Hz    1022, 20440 Hz
#    20000 Hz     732, 14640 Hz      52, 20000 Hz    1022, 20440 Hz    1022, 20440 Hz
#
# PENDING
# - Check 50 Hz on the real meter: the highest peak has to be at 50 Hz, without the warning.
# - Confirm with the real meter that STOP and QUIT turn the generator off during a measurement.
# - Find out why the meter stops answering after asking for the settings of the generator.

# CHANGES - 2026-12-24 (simulation)
# - With SIM = 1, "SIMULATION" in red to the right of the title, so simulated data is not taken as real.
#
# CHANGES - 2026-12-24 (screen, EXPORT and harmonics)
# - On Linux too the window opens maximized, and the layout is reduced if it does not fit the screen. Before, on
#   Linux it opened very small, and on 1366x768 the buttons were out of the screen even maximized.
# - EXPORT asks for the name of the file (fft.csv by default), and before replacing an existing one. Before, it always
#   replaced fft.csv in the current folder.
# - THD only with the harmonics up to 50 kHz, the limit of the meter: at a high frequency Harm. Qty is reduced, with a
#   message (5 at 10 kHz). With an external generator, from the second reading on.
#
# CHANGES - 2026-12-24 (power and amplitude)
# - The power is in W. Before it said "Wrms", a unit that does not exist.
# - The amplitude of the generator must be greater than 0: 0 Vrms is no signal to measure. Before, 0 was accepted.
# - hann() and hamm() removed: they were not used. The help explains why no window can be applied.
