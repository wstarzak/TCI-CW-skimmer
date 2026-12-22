# CW contest monitor

Follow several Morse transmissions at once from a single ExpertSDR3 TCI
receiver. The console displays the spectrum and a scrolling list of decoders.
The radio stays on its current center frequency. No transmitter commands are sent.

## Try the demo

In PowerShell, from the project directory, run

```powershell
.\.venv\Scripts\cwdecoder.exe --demo
```

The simulator generates three keyed carriers at **7,018,000**, **7,036,000** and
**7,045,000 Hz**, at 32, 24 and 40 WPM respectively. The same signal processor
handles simulated and live IQ. Allow a few seconds for the first callsigns.
Press **N**, enter `7036000` and press Enter to pin that decoder. **D** opens
its transcript while the other receivers continue decoding. **Q** exits.

For a fresh checkout, use Python 3.11 or newer and install the project first.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

The module entry point is `.\.venv\Scripts\python.exe -m cwdecoder`.
Use a terminal at least 80 columns wide, preferably 100 or more.

## Build a standalone Windows EXE

After setting up the project virtual environment above, run this from the
project directory in PowerShell.

```powershell
.\build_exe.cmd
```

The script installs PyInstaller into `.venv` if needed, packages the
console app and runs a short offline demo. The single file
`dist\cwdecoder.exe` includes Python and the runtime dependencies.
You can copy it to another Windows PC of the same architecture.
Close any running copy before rebuilding after source changes.

```powershell
.\dist\cwdecoder.exe --demo
.\dist\cwdecoder.exe --url ws://127.0.0.1:50001 --rx 0
```

Press **Q** to exit the demo before starting live reception.
The EXE accepts all the same command-line options as the Python app.

## Connect to ExpertSDR3

Start the receiver and enable TCI in ExpertSDR3. Match `--url` to the server
address and port. The first example starts automatic scanning across the IQ
stream. The second keeps two decoders pinned alongside the automatic ones.
The third opens only the requested frequencies.

```powershell
.\.venv\Scripts\cwdecoder.exe --url ws://127.0.0.1:50001 --rx 0
.\.venv\Scripts\cwdecoder.exe --mark 7030000 --mark 7036000
.\.venv\Scripts\cwdecoder.exe --manual --mark 7030000 --mark 7036000
```

The default URL is `ws://127.0.0.1:50001`. Receiver numbers start at zero.
Choose frequencies inside the current IQ span. A pin outside it displays
`AWAY` until the receiver covers that frequency again.

| Key | Action |
| --- | --- |
| Up / Down | Select a decoder. |
| N | Enter an absolute frequency in integer Hz to open a pinned decoder. |
| P | Pin or unpin the selected decoder. A star beside its ID indicates a pin. |
| A | Toggle automatic discovery. Existing decoders keep running. |
| R | Choose a CW preset, follow the current band, enter custom frequency limits or restore the full receiver span. |
| F | Edit the signal threshold and maximum WPM. Tab switches fields, Enter applies and Esc cancels. |
| + / - | Raise or lower the threshold by 1 dB. The equals key also raises it. |
| D or Enter | Open the selected transcript and timing details. |
| B | Browse candidate calls, reports and ages from the last ten minutes. |
| W | Mark or unmark the selected candidate call as worked for this session. |
| X | Close the selected decoder. Restart scanning with A to clear closed-frequency exclusions. |
| Esc | Return from a dialog. |
| Q | Quit from the dashboard and unsubscribe from IQ. |

The spectrum uses dBFS. A caret marks a decoder, and an asterisk on the
spectrum means several decoders share a display column. The table shows an
estimated peak level above local noise in dB. The detail view's timing fit
measures agreement with Morse durations on a 0–100 scale. Neither measure
guarantees an accurate callsign. `WAIT` means the decoder has not heard a mark,
`LIVE` indicates recent keying and `IDLE` indicates a pause.

### Limit decoding by frequency

Press **R** while receiving. Use the arrow keys to select a band and
**Enter** to apply it. Choose **Auto CW** to follow the CW portions of all
listed bands as you tune the radio. Choose **Full receiver span** to remove
the limit. To set your own limits, press **Tab** to reach **From**, enter
the frequency in whole Hz, press **Tab** for **To**, then press **Enter**.
Both endpoints count. **Esc** cancels the change.

The equivalent startup options work with the EXE and the Python app.

| PowerShell command | Result |
| --- | --- |
| `.\dist\cwdecoder.exe --band 40m` | Decode 7,000,000 through 7,040,000 Hz. |
| `.\dist\cwdecoder.exe --band auto` | Follow the CW presets across receiver retunes. |
| `.\dist\cwdecoder.exe --range 7010000 7035000` | Decode 7.010 through 7.035 MHz. |
| `.\dist\cwdecoder.exe --list-bands` | Print all preset names and frequencies, then exit without connecting. |

Use either `--band` or `--range`. The default is the full IQ span. Changes
made with **R** last for the current session. The monitor never retunes
the radio. The **Decode** line shows the overlap between your selection
and incoming IQ. The highlighted `=` section above the full spectrum marks
that overlap. When there is no overlap, decoding pauses.

Changing the range removes excluded automatic decoders and pauses excluded
pins with state `OUT`. These pins keep their transcript and resume when
back in range. Excluded frequencies cannot generate new spots. Previous
bandmap entries retain their normal ten-minute lifetime.

The 16 listening presets follow the IARU Region 1
[LF, MF and HF band plan](https://www.iaru-r1.org/wp-content/uploads/2021/06/hf_r1_bandplan.pdf)
and [VHF and UHF plans](https://www.iaru-r1.org/about-us/committees-and-working-groups/vhf-uhf-shf-committee-c5/vhf-up-bandplanning/).
Some segments are shared with other modes. Use a custom range for a
different regional plan or a wider contest window.

### Letter and word spacing

Each decoder learns the sender's spacing automatically. Press **D** to see
the estimated letter and word gaps in dots. **Split** is the shortest pause
the decoder currently treats as a word break. For example, with six dots
between letters and twelve between words, the split moves from five to nine
dots. That keeps a spaced-out `DM5MU` together without slowing the displayed
WPM or changing how another frequency is decoded.

The newest text can change as the decoder measures a pause. The spotter
receives only completed words, so the last word can take a little longer to
appear in the bandmap. If letter and word gaps overlap, spaces can still be
misplaced. A long idle period resets the timing for the next sender.

### Reading difficult signals

Press **D** to see how the selected decoder is receiving the signal.
**Coherent** means it is using the estimated carrier phase to isolate the
keying. **Envelope** means it is reading amplitude while it acquires phase.
The estimated **Noise bandwidth** narrows for slower senders and widens to
preserve short dots at higher speeds. These adjustments are automatic.

The first pass shows a provisional word as the marks arrive. At the end
of each word the decoder checks uncertain marks and gaps again using the
sender's recent dot, dash and spacing measurements. It can discard an
isolated short click inside a letter gap or resolve a borderline dash.
**Word revisions** counts words changed by this second pass in the current
timing profile. The profile resets after a long break, a detected abrupt
speed change or a retune.

The decoder uses Morse timing and the supported alphabet. It has no list of
expected callsigns. A badly faded signal can still yield a plausible but
incorrect call. Only finalized words enter the bandmap and spot checks.

### Automatic CW validation

The **checking** count shows signals under evaluation. Automatic discovery
observes at least two seconds from the first detected mark, including buffered
samples. It checks dot and dash lengths, gaps, pulse repetition and character
variety. A pulsing carrier can score highly on timing fit alone.

While a signal is being checked, it uses no visible decoder slot and generates
no bandmap entries or spots. If it passes, the row includes the text decoded
during observation. The monitor gives up after four seconds of checking and
waits three seconds before reconsidering rejected frequencies.

Validation continues on automatic tracks. Persistent interference, including
regular pulses and repeated single-element characters such as `T E T T T T T`,
can cause a row to disappear. Brief exchanges, irregular hand keying or
genuine sequences of repeated dots or dashes may be missed. Use **N** or
`--mark HZ` to watch a frequency immediately. Pins stay open even when the
signal fails CW validation. The signal threshold and speed limit still apply.

### Settings

For a busy band, try a higher threshold and the default 40 WPM ceiling.

```powershell
.\.venv\Scripts\cwdecoder.exe --threshold 18 --max-wpm 40
```

The dashboard shows both settings. Live changes last until you exit.
Raise the threshold to exclude weaker transmissions. Lower it if wanted
stations disappear. Discovery uses integrated signal power. Once a decoder
is open, its gate uses the peak level over the last half second to tolerate
short fades. Raising the threshold removes weak automatic tracks and keeps
pins available for the signal to return.

The decoder measures the full speed range before filtering. It needs several
keying transitions to distinguish dots from dashes. A fast signal may briefly
appear during acquisition, and estimates near the limit can fluctuate.
Above the limit, automatic tracks release their slots and pinned tracks show
`FAST` while suppressing new text and spots. Previously received text and
bandmap history are retained for pins. Use `--max-wpm 60` for the full range.

| Option | Default | Effect |
| --- | --- | --- |
| `--rate` | automatic live, 48000 demo | Request 48000, 96000, 192000 or 384000 samples/s. The returned rate determines the actual span. |
| `--limit` | 50 | Cap simultaneous tracks including pins. A new pin can replace the least recently heard unpinned track. |
| `--idle` | 30 | Seconds of silence before removing an unpinned track. |
| `--threshold` | 12 | Minimum signal level above local noise in dB (3–100). |
| `--max-wpm` | 40 | Highest estimated Morse speed to accept (10–60 WPM). |
| `--once` | off | Print the first live spectrum or process 12 seconds of simulated IQ and print the result. |
| `--seconds N` | off | Process about N seconds of IQ and print a snapshot. Useful for testing live decoding without the interactive interface. |

By default the monitor uses the symmetric `IF_LIMITS` range announced before
`READY` when it matches one of the four supported rates. For example, limits
of −48000 and +48000 Hz select 96000 samples/s. Requesting a wider IQ stream
can create copies of stations 96 kHz apart on that receiver. If the range is
unavailable or unsupported the default request is 384000. An explicit
`--rate` overrides the selection. Reconnect after changing the receiver span.

The displayed span is the DDS center plus or minus half the received IQ rate.
ExpertSDR3's zoomed panorama can show a different range. If the receiver
retunes, the monitor resets pulse timing, keeps pin history and removes
automatic tracks that have left the passband.

### Optional spots

Both outputs are off by default. To send spots to the ExpertSDR3 panorama,
start the live monitor with

```powershell
.\.venv\Scripts\cwdecoder.exe --tci-spots
```

The monitor evaluates completed callsigns, keeping partial words out of the
spot feed. Either of these conditions qualifies a call for both outputs.

- A single call has a timing fit of at least 60/100 and follows `CQ` or is
  followed directly by `TEST`. Examples include `CQ TEST SP5ABC`,
  `TU SP5ABC TEST` and `SP5ABC TEST`.
- The same call appears twice on the same frequency within two minutes.
  Separate transmissions count, even across a new `CQ` or a reopened decoder.
  This also confirms calls that had a lower timing fit.

The app treats offsets under 90 Hz as the same frequency to allow for drift.
It suppresses repeat spots there for 60 seconds. A qualifying call at least
90 Hz away can be spotted immediately. A single exchange such as
`SP5ABC 5NN 023` remains on the bandmap without triggering a spot.

The dashboard counts completed callsign observations under **Decoded**.
**Held** counts observations without enough evidence, and **Duplicates**
counts eligible observations suppressed by the cooldown. **TCI sent** counts
successful WebSocket writes. ExpertSDR3 does not provide a display confirmation
through this command.

- `--tci-spots` sends TCI `SPOT` commands to the connected ExpertSDR3 panorama.
  This option is disabled for synthetic signals.
- `--cluster-port 7300` serves plain DX spot lines over TCP on `127.0.0.1:7300`
  for local software. This is a one-way feed with no login, command interface
  or public cluster uplink. Demo mode supplies synthetic calls to this feed.

Callsigns, CQ flags, `5NN` / `599` reports and exchanges are heuristic hints.
Verify them against the raw transcript. The worked list is keyed by callsign
only, stays in memory and resets on exit. This is not a contest scoring log.

## Processing

- `tci.py` follows [TCI Protocol 2.1](https://github.com/ExpertSDR3/TCI/blob/main/TCI%20Protocol%202.1.pdf),
  sections 3.4 and 4. It subscribes after `READY`, follows `DDS` changes and
  parses little-endian interleaved I/Q in INT16, packed INT24, INT32 or FLOAT32.
- `channelizer.py` uses overlapping 32 ms Hann FFTs with a 4 ms hop for
  keying and 128 ms FFTs to find weak carriers. It tracks local noise at
  both resolutions and keeps 1.28 s of complex spectra for late acquisition.
- `dsp.py` interpolates complex samples at each carrier frequency. It tracks
  residual frequency from phase changes, adapts the filter to the estimated
  WPM and uses coherent detection when phase is stable. For a strong keyed
  neighbour it estimates leakage from the opposite sideband and subtracts it
  when the carrier and opposite sideband pass the level checks.
- `cw.py` handles drift, lifetime, pinning, replay and interference suppression.
  Automatic discovery groups peaks within about 90 Hz. Very close stations,
  simultaneous signals on the same frequency, strong nearby carriers and
  deep fading can still cause missed or incorrect characters.
- `validation.py` evaluates recent pulse widths, spacing and decoded characters
  for initial admission and ongoing interference detection.
- `morse.py` adapts its keying threshold during fades and estimates the dot
  length from marks and short gaps within characters over 10–60 WPM.
- `sequence.py` compares the initial timing decisions with likelihoods for
  alternate marks and gaps. A bounded search keeps up to 12 competing Morse
  prefixes at each step. Only the current word is reconsidered.
- `spacing.py` estimates letter and word spacing from up to 20 recent complete
  pauses of 2–22 dots per decoder. Until a longer group emerges it estimates
  word spacing from the usual 7-to-3 ratio.
- `contest.py` extracts candidate calls and reports from completed words.
  `spots.py` manages optional outputs.
- `receiver.py` feeds the monitor and display from a common input.
  `dashboard.py` provides the Textual UI. `spectrum.py` and `console.py`
  handle the display spectrum and plain snapshots.

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe benchmark.py
```

The tests cover weak signals, unequal adjacent carriers, drift, fading,
uncertain marks, changing speed, pauses, retuning, controls and loopback
TCI and spot connections. The benchmark checks
50, 100 and 300 evenly spaced carriers over 12 seconds at 384 kHz with the
speed limit explicitly set to 60 WPM. A match
requires the expected opening message within 5 Hz. Times exclude IQ synthesis,
network traffic and terminal rendering. These tests do not establish accuracy
on a live contest band. Check frequency orientation with a known signal on
your radio before enabling spot output.
