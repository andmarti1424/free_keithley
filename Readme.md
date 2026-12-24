# free_keithley
Free measurement / plotting software for Keithley 2015 THD multimeter

<img src="screenshots/2015front.jpg" width="400">

## Utilities
 - THD measurement: THD/THDN and distortion of each harmonic
 - FFT of the output of an amplifier: harmonics, hum and noise
 - THD vs Power
 - Vdc logger
 - THD vs Freq.
 - Freq. response plot
 - Valve (tube) plate curve tracer, with a valve tester bench

## Requirements
 - `python 3.10+`
 - `tkinter (tk)`
 - `python-pyserial`: every program, except curve_tracer.py with `SIM = 1`
 - `numpy` and `matplotlib`: every program with a window
 - `pandas`: thd.py, fft.py, thd_vs_power.py, thd_vs_freq.py and freq_resp.py
 - `scipy`: fft.py, and the extrapolation of curve_tracer.py (which also needs numpy)

On Arch Linux: `sudo pacman -S python tk python-pyserial python-numpy python-matplotlib python-pandas python-scipy`

On Windows: `pip install pyserial numpy matplotlib pandas scipy` (tkinter comes with Python).

fft.py with `SIM = 1` needs `fft_testdata.csv` in the folder from which it is run.

## Usage
```python thd_vs_power.py```

or

```python thd_vs_freq.py```

or..

```python freq_resp.py```

```python logger.py```

```python thd.py```

```python fft.py```

```python curve_tracer.py```

## curve_tracer.py: plate curves of a valve
### Purpose
Measure the plate (anode) curves of a real triode, Ia as a function of Va for several grid
voltages, to use them in [loadline_plotter](https://github.com/andmarti1424/loadline_plotter)
instead of the typical datasheet curves. Each valve is different: with its own curves, the load
line, gain and distortion that loadline_plotter calculates are those of the valve you have.

### What it does
 - Guides the measurement point by point: for each plate voltage it asks you to set Va and Vg on
   the bench, and the Keithley measures Ia.
 - Protects the valve: before each point it estimates the next current (3/2 power law) and does
   not ask for points that would go over the maximum plate dissipation (Pmax) or the current limit
   of the bench. It also skips the points where the valve is cut off.
 - Optionally extrapolates: it fits the Koren triode model (the one used in SPICE models) to the
   measured points and adds values below the lowest measured Va, above the highest one (up to the
   maximum plate voltage of the valve) and up to Pmax. It shows the error of the fit against the
   measured points, and the model parameters (MU, EX, KG1, KP, KVB).
 - Writes one file, `NAME_date_valves_data.csv`, ready to be added to `valves_data.csv` of
   loadline_plotter. Everything is under the same valve name: first the measured values, then the
   extrapolated ones, each block after a comment (`# ==== ESTOS SON LOS VALORES MEDIDOS` /
   `# ==== ESTOS SON LOS VALORES EXTRAPOLADOS con el modelo de Koren`). At the end, as a comment,
   the line for `valves_specs.csv`, with mu and ra calculated from the measurement. It can add both
   to the loadline_plotter files for you.

### How it does it
 - Bench: a homemade valve tester with a regulated plate supply selected with a rotary switch
   (52 to 248 V, plus a variable position down to about 12 V), an adjustable negative grid supply
   (0 to -23.6 V) and a
   1 ohm resistor in the cathode. The Keithley measures the voltage on that resistor: 1 mV = 1 mA.
   An external multimeter is used to set Vg and, if you want, to read the exact Va.
 - The meter is used as in logger.py: RS-232 at 19200 baud, DC volts, 100 mV range, NPLC 10 and
   autozero, for a steady reading. Each point is read until three readings in a row agree.
 - The plate voltage is corrected for the voltage drop in the plate stopper and cathode resistors,
   and in the regulator.
 - The valves are configured at the top of the program, one tuple each: type, Pmax, maximum plate
   voltage, mu, gm, grid step, most negative grid voltage, reference point and capacitances.
 - While measuring, every reading is saved in a temporary file (`NAME_date_raw.csv`), in case
   the program is interrupted. It is deleted when the result is exported. If the meter stops
   answering, a reading overflows or the serial port fails, what was measured is exported.
 - Plate voltages: the 8 fixed positions, and 20 and 35 V with the variable position, to measure
   the knee of the curves close to Vg = 0 (`VA_POINTS` and `VA_VARIABLE`). In the variable
   position the exact Va must be typed at the first point.
 - Answers at each point: ENTER measures; a number is the exact Va read with the external
   multimeter; `s` skips the point; `n` skips the rest of the points at that Va; `q` stops and
   exports what was measured.
 - `python curve_tracer.py --extrapolar NAME_date_valves_data.csv` adds the extrapolation later,
   from the measured values in that file. The result goes to a new file,
   `NAME_date_extrapolado_valves_data.csv`, with the date of the measurement; the original is not
   changed.
 - `python curve_tracer.py --exportar NAME_date_raw.csv` exports a measurement that was cut off
   (the computer hung, a power cut) from its temporary file. If a point was repeated, the last
   reading is used.
 - `SIM = 1` (default) simulates the valve and the meter, to try the program without equipment.
   Set it to 0 to use the Keithley.
 - loadline_plotter must sort the points of each curve by voltage (version of 2026-12-21 or later),
   because a curve with extrapolated values is split in two lines.

## Screenshots
![demo image](screenshots/thdp.png)
![demo image](screenshots/thdf.png)
![demo image](screenshots/freq_resp.jpg)
![demo image](screenshots/logger2.png)
![demo image](screenshots/a3.jpg)
![demo image](screenshots/fft4.png)

## Donations
Pleeease support the development of this app by making a DONATION with PayPal.
Every dollar helps a lot!

<a href="https://www.paypal.com/cgi-bin/webscr?cmd=_s-xclick&hosted_button_id=U537V8SNQQ45J" target="_blank">
<img src="https://www.paypalobjects.com/en_US/i/btn/btn_donate_LG.gif" />
</a>

If you wish to make a donation, please click the above button or just send money to scim.spreadsheet@gmail.com via PayPal, choosing "Goods and Services".
Paypal is preferred over Patreon.

Thank you!

## Keithley 2015 limitations
https://www.head-case.org/forums/topic/21432-the-keithley-2015-and-2016-audio-analysing-multi-meters-guide-to-behaviour-limitations-and-issues/
