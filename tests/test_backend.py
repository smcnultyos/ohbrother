"""Printer/backend tests against a fake QL-800 — no hardware required.

The fake follows the USB flow charts in Brother's QL-800 raster command
reference (chapter 5).
"""

import io
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import usb.core
from PIL import Image

from ohbrother import backend, cli
from ohbrother.backend import BrotherQLBackendQL800
from ohbrother.exceptions import PrinterError, StatusError, TapeMismatchError
from ohbrother.printer import Printer, PrintOptions

STATUS_REQUEST = b"\x1b\x69\x53"


def packet(status_type=0x00, phase=0, err1=0, err2=0, width=62, media=0x0A,
           length=0, text_color=0, notification=0) -> bytes:
    p = bytearray(32)
    p[0:7] = b"\x80\x20\x42\x34\x38\x30\x30"
    p[8], p[9], p[10], p[11], p[17] = err1, err2, width, media, length
    p[18], p[19], p[22], p[25] = status_type, phase, notification, text_color
    return bytes(p)


PRINTING = packet(0x06, phase=1)
COMPLETED = packet(0x01)
WAITING = packet(0x06, phase=0)
ERROR_NO_BITS = packet(0x02)
COOLING = packet(0x05, notification=3)
COOLED = packet(0x05, notification=4)
OK_PAGE = [PRINTING, COMPLETED, WAITING]


class FakeUSB:
    """Both bulk endpoints of a QL-800.

    pages: the packets sent after each page's print command.
    max_write: largest write accepted at once, as after a pyusb timeout.
    stall_after: total bytes accepted before writes time out.
    """

    def __init__(self, pages=(), reply=None, max_write=None, stall_after=None,
                 stale=()):
        self.pages = [list(p) for p in pages]
        self.reply = reply or packet()
        self.max_write = max_write
        self.stall_after = stall_after
        self.inbox = list(stale)
        self.received = b""
        self.commands = []  # the buffer passed to each logical write
        self.requests_while_printing = 0
        self._page = b""
        self._printing = False
        self._lock = threading.Lock()

    def write(self, data, timeout=None):
        data = bytes(data)
        if self.max_write:
            data = data[:self.max_write]
        with self._lock:
            if (self.stall_after is not None
                    and len(self.received) + len(data) > self.stall_after):
                raise usb.core.USBTimeoutError("timed out")
            self.received += data
            self._page += data
            if self._page == STATUS_REQUEST:
                self.requests_while_printing += self._printing
                self.inbox.append(self.reply)
                self._page = b""
            elif self._page[-1] in (0x1A, 0x0C) and self._page_is_whole():
                self.commands.append(self._page)
                self._page = b""
                self.requests_while_printing += self._printing
                self._printing = True
                self.inbox.append(self.reply)  # the embedded ESC i S
                self.inbox += self.pages.pop(0) if self.pages else []
        return len(data)

    def _page_is_whole(self):
        # Blank test images have no 0x1A/0x0C in their rows.
        return STATUS_REQUEST in self._page and b"\x67\x00" in self._page

    def read(self, size, timeout=None):
        with self._lock:
            if not self.inbox:
                return b""  # ZLP
            pkt = self.inbox.pop(0)
            if pkt[18] == 0x06 and pkt[19] == 0:
                self._printing = False
            return pkt


def blank(height=5):
    return Image.new("RGB", (696, height), (255, 255, 255))


class FakePrinterCase(unittest.TestCase):

    def setUp(self):
        # Keep "nothing ever arrives" tests fast.
        real = BrotherQLBackendQL800.send_page
        for p in (
            patch.object(backend, "_READY_TIMEOUT_S", 0.05),
            patch.object(BrotherQLBackendQL800, "send_page",
                         lambda be, data, timeout_s: real(be, data, 0.1)),
            patch.object(BrotherQLBackendQL800, "dispose", lambda be: None),
        ):
            p.start()
            self.addCleanup(p.stop)

    def open(self, usb_dev, **opts):
        def claim(be):
            be._ep_in = be._ep_out = usb_dev

        for p in (
            patch.object(BrotherQLBackendQL800, "_open_by_identifier",
                         lambda be, ident: None),
            patch.object(BrotherQLBackendQL800, "_claim", claim),
        ):
            p.start()
            self.addCleanup(p.stop)
        printer = Printer("usb://0x04f9:0x209b", PrintOptions(**opts))
        self.addCleanup(printer.__exit__)
        return printer.__enter__()


class TestWrite(FakePrinterCase):

    def test_short_writes_are_resumed(self):
        dev = FakeUSB([OK_PAGE], max_write=1000)
        self.open(dev).print_images([blank(100)])
        whole = FakeUSB([OK_PAGE])
        self.open(whole).print_images([blank(100)])
        self.assertEqual(dev.received, whole.received)

    def test_stalled_write_raises(self):
        dev = FakeUSB([OK_PAGE], max_write=1000, stall_after=3000)
        with self.assertRaisesRegex(PrinterError, "write failed after"):
            self.open(dev).print_images([blank(100)])

    def test_printer_error_is_preferred_over_stalled_write(self):
        dev = FakeUSB(max_write=1000, stall_after=3000)
        p = self.open(dev)
        real_write = dev.write

        def jam_then_stall(data, timeout=None):
            try:
                return real_write(data, timeout)
            except usb.core.USBTimeoutError:
                dev.inbox.append(packet(0x02, err1=0x04))
                while dev.inbox:  # let the reader thread pick it up
                    pass
                raise

        dev.write = jam_then_stall
        with self.assertRaises(StatusError) as cm:
            p.print_images([blank(100)])
        self.assertEqual(cm.exception.errors, ["cutter_jam"])


class TestJobStatus(FakePrinterCase):

    def test_returns_completed_status(self):
        st = self.open(FakeUSB([OK_PAGE])).print_images([blank()])
        self.assertEqual(st["status_type"], "print_completed")

    def test_error_without_bits_raises(self):
        with self.assertRaises(StatusError):
            self.open(FakeUSB([[PRINTING, ERROR_NO_BITS]])).print_images([blank()])

    def test_error_after_completed_raises(self):
        jam = packet(0x02, err1=0x04)
        with self.assertRaises(StatusError):
            self.open(FakeUSB([[PRINTING, COMPLETED, jam]])).print_images([blank()])

    def test_no_confirmation_raises(self):
        with self.assertRaisesRegex(PrinterError, "did not confirm"):
            self.open(FakeUSB([[PRINTING]])).print_images([blank()])

    def test_cooling_extends_the_wait(self):
        dev = FakeUSB([[PRINTING, COOLING]])
        p = self.open(dev)
        # Longer than the 0.1 s confirmation timeout set in setUp().
        t = threading.Timer(0.4, lambda: dev.inbox.extend([COOLED, COMPLETED, WAITING]))
        t.start()
        self.addCleanup(t.join)
        self.assertEqual(p.print_images([blank()])["status_type"], "print_completed")

    def test_pages_are_sent_one_at_a_time(self):
        dev = FakeUSB([OK_PAGE] * 3)
        self.open(dev).print_images([blank()] * 3)
        self.assertEqual(len(dev.commands), 3)
        self.assertEqual([c[-1] for c in dev.commands], [0x0C, 0x0C, 0x1A])
        self.assertEqual(dev.requests_while_printing, 0)
        self.assertEqual(dev.inbox, [], "stale packets left for the next job")

    def test_failed_page_stops_the_job(self):
        dev = FakeUSB([OK_PAGE, [PRINTING, ERROR_NO_BITS], OK_PAGE])
        with self.assertRaises(StatusError):
            self.open(dev).print_images([blank()] * 3)
        self.assertEqual(len(dev.commands), 2)

    def test_status_ignores_packets_from_an_earlier_job(self):
        dev = FakeUSB(stale=[packet(0x02, err1=0x04), COMPLETED, WAITING])
        st = self.open(dev).status()
        self.assertEqual((st["status_type"], st["errors"]), ("ready", []))

    def test_wrong_media_sends_nothing(self):
        dev = FakeUSB()
        with self.assertRaises(TapeMismatchError):
            self.open(dev, label="29").print_images([blank()])
        self.assertEqual(dev.received, STATUS_REQUEST)


class TestCLIExitCode(FakePrinterCase):

    def run_cli(self, dev, *argv):
        self.open(dev)  # installs the patches
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["ohbrother", *argv, "--printer", "usb://0x04f9:0x209b"]), \
                redirect_stdout(out), redirect_stderr(err):
            try:
                cli.main()
            except SystemExit as e:
                return e.code, out.getvalue(), err.getvalue()
        return 0, out.getvalue(), err.getvalue()

    def test_success(self):
        code, out, _ = self.run_cli(FakeUSB([OK_PAGE]), "print", "hi")
        self.assertEqual(code, 0)
        self.assertIn("Done", out)

    def test_failures_exit_nonzero(self):
        address = "jane smith 123 main st springfield il 62701"
        die_cut = packet(width=29, length=90, media=0x0B)
        for name, dev, argv in [
            ("error", FakeUSB([[PRINTING, ERROR_NO_BITS]]), ["print", "hi"]),
            ("silence", FakeUSB([[]]), ["print", "hi"]),
            ("wrong tape", FakeUSB(), ["address", address]),
            ("address error", FakeUSB([[ERROR_NO_BITS]], reply=die_cut),
             ["address", address]),
        ]:
            with self.subTest(name):
                code, out, err = self.run_cli(dev, *argv)
                self.assertEqual(code, 1)
                self.assertNotIn("Done", out)
                self.assertIn("Error:", err)


if __name__ == "__main__":
    unittest.main()
