# ohbrother

Print labels on a Brother QL-800 from Linux, without root or Brother's software. Use it from the command line or from Python.

```bash
ohbrother print "Hello World"
```

- Text, images and US address labels
- Black and red printing on two-color tape
- Continuous and die-cut labels
- Checks the loaded tape before printing, and reports success only once the printer confirms the label

Only the QL-800 is supported. Requires Linux and Python 3.11+.

## Installation

```bash
pip install ohbrother
sudo "$(command -v ohbrother-install-udev)"
```

The second command installs a udev rule so you can print without root. The rule gives every local user access to Brother USB devices. Reconnect the printer afterwards, then check that it's found:

```bash
ohbrother detect
ohbrother status
```

### Printer not found?

If the green Editor Lite light is on, the printer is acting as a USB drive (PID `0x209e`) and can't print. Hold the Editor Lite button until the light turns off, then reconnect. It comes back as `0x209b`.

## Command line

```bash
# Continuous tape (62mm is the default)
ohbrother print "Hello World"
ohbrother print --label 29 "narrow 29mm label"

# Die-cut labels
ohbrother print --label 29x90 --font-size 60 $'Jane Smith\n123 Main St\nSpringfield IL'
ohbrother print --label 62x100 --image shipping.png

# Two-color tape (DK-22251): always pass --red, even for black text
ohbrother print --label 62red --red "black text"
ohbrother print --label 62red --red --text-color red "red text"

# US addresses, formatted from one line of text
ohbrother address "jane smith 123 main st apt 4 springfield il 62701"

# Try it without printing; no printer needed
ohbrother print --dry-run "test"

# Utilities
ohbrother list-labels      # label IDs and their size in pixels
ohbrother cut              # feed and cut without printing
```

For more than one line of text, use `$'...'` as above (bash and zsh). Inside ordinary quotes, `\n` prints as two characters.

Run `ohbrother print --help` for all options. The most useful are:

| Option | Effect |
|---|---|
| `--label ID` | Label type, from `ohbrother list-labels` (default `62`) |
| `--font-size N`, `--font PATH` | Text size and font file |
| `--no-cut` | Don't cut after the label |
| `--rotate 90` | Rotate the content |
| `--dither` | Shade photos with dots instead of plain black and white (black-only printing) |
| `--dry-run` | Prepare the label without printing it |

Text on tall die-cut labels such as `29x90` is printed along the long side by default. Use `--rotate 0` to print across the short side.

If the printer reports a problem, the command prints `Error: ...` and exits with status 1.

### Addresses

`ohbrother address` splits a US street address into lines and fixes the capitalization. It prints on `29x90` (the default) or `62x100` labels, and shrinks the text if it wouldn't fit. It stops with an error, rather than guessing or leaving something out, if it can't place part of the address. PO boxes aren't supported; use `ohbrother print` for those.

## Python

```python
from ohbrother import Printer, PrintOptions, render_for_label
from ohbrother.detect import discover

printer = next(d["identifier"] for d in discover() if d["usable"])

with Printer(printer, PrintOptions(label="62")) as p:
    p.print_images([render_for_label("Hello World", "62")])
```

`print_images()` takes a list of Pillow images and prints one label for each:

```python
from PIL import Image

with Printer(printer, PrintOptions(label="62", cut=False)) as p:
    p.print_images([Image.open("one.png"), Image.open("two.png")])
```

Red text on two-color tape:

```python
with Printer(printer, PrintOptions(label="62red", red=True)) as p:
    img = render_for_label("URGENT", "62red", text_color=(255, 0, 0), font_size=140)
    p.print_images([img])
```

A formatted address:

```python
from ohbrother import render_address

with Printer(printer, PrintOptions(label="29x90")) as p:
    p.print_images([render_address("jane smith 123 main st springfield il 62701")])
```

`Printer` also has `status()`, `cut()`, and `reset()`, which clears a stuck printer.

### Image sizes

- **Continuous tape:** images are scaled to the tape width.
- **Die-cut labels:** the image must match the label exactly, or `print_images()` raises `ValueError`. `render_for_label()` gets this right for you. For your own images, `label_dims("29x90")` returns the size to use: `(306, 991)`.

### Errors

`print_images()` returns once the printer has confirmed every label. Otherwise it raises one of these, all subclasses of `PrinterError`:

| Exception | Meaning |
|---|---|
| `TapeMismatchError` | The loaded tape doesn't match `label` or `red`. Nothing was printed. |
| `StatusError` | The printer reported an error, such as `cover_open` or `no_media`. See `.errors`. |
| `EditorLiteModeError` | The printer is in Editor Lite mode. |
| `PrinterError` | The printer wasn't found, stopped responding, or never confirmed the label. |

```python
from ohbrother import PrinterError

try:
    with Printer(printer, PrintOptions(label="62")) as p:
        p.print_images(images)
except PrinterError as e:
    print(f"Not printed: {e}")
```

If a job with several images fails part-way, the labels before the failure have already printed.

### Two-color tape (DK-22251)

Always use `label="62red"` with `red=True`, even for black-only labels. The printer rejects single-color jobs on this tape.

Each pixel becomes red, black or blank:

- **Red:** strong reds, such as `(255, 0, 0)`
- **Black:** very dark colors
- **Blank:** everything else, **including blue, green and mid-gray**

Convert artwork to pure red, black and white first for predictable results.

## Known limitations

- Transparent areas of a PNG can print as solid black with `--image`. Save the image on a white background first.
- With several QL-800s connected, the first one found is always used, even if `--printer` includes a serial number.
- `ohbrother detect` can list other Brother QL models, but printing on them isn't supported.
- Square and round labels (`23x23`, `d12`, `d24`, `d58`) are rotated by 90°. Use `--rotate 0`, or `PrintOptions(rotate=0)`, to prevent it.
- `--dpi-600` doesn't work with text on die-cut labels.
- Text that is too big for a die-cut label is cut off. Check the size with `--font-size`.
- 102mm labels are listed but are too wide for the QL-800.

## How it works

The QL-800 identifies itself as a USB storage device (class 8) even in printer mode, so tools that look for USB printers (class 7), including `brother_ql`'s pyusb backend, never find it. `ohbrother` talks directly to its USB endpoints using Brother's [raster protocol](https://download.brother.com/welcome/docp100278/cv_ql800_eng_raster_101.pdf).

It depends on [pyusb](https://github.com/pyusb/pyusb) for USB, [Pillow](https://python-pillow.org) for images, and [usaddress](https://github.com/datamade/usaddress) for address parsing.

See [AGENTS.md](https://github.com/smcnultyos/ohbrother/blob/main/AGENTS.md) for protocol notes and how to contribute, and the [changelog](https://github.com/smcnultyos/ohbrother/blob/main/CHANGELOG.md) for what's new.

## License

MIT
