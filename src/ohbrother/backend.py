"""USB backend for the Brother QL-800 in printer mode (PID 0x209b).

The QL-800 presents as USB class 8 (Mass Storage / BOT) even in printer mode,
which bypasses brother_ql's stock pyusb backend (class-7 only). Two quirks
distinguish it from older QL models:

- The raster stream embeds ESC i S, and the printer also reports progress on its
  own (phase changes, print completed, errors). Those packets arrive while the
  page is still being written. send_page() reads them in a background thread and
  returns only once the printer confirms the page.

- The IN endpoint returns ZLPs when idle rather than timing out, so reads loop
  until a 32-byte packet arrives.
"""

from __future__ import annotations

import threading
import time

import usb.core
import usb.util

from .exceptions import EditorLiteModeError, PrinterError
from .status import parse_status, raise_for_error

BROTHER_VENDOR = 0x04F9
QL800_PRINTER_PID = 0x209B
QL800_STORAGE_PID = 0x209E

_IDLE_POLL_S = 0.005
_READY_TIMEOUT_S = 2.0      # "print completed" → "waiting to receive"
_COOLING_TIMEOUT_S = 300.0  # the head pauses mid-job when it overheats


class BrotherQLBackendQL800:
    """Direct USB backend for the QL-800 in printer mode.

    Prefer the Printer context manager over using this class directly.
    """

    def __init__(self, device_specifier: str | usb.core.Device) -> None:
        self.read_timeout = 10.0      # ms
        self.write_timeout = 15000.0  # ms
        self._was_kernel_driver_active = False

        if isinstance(device_specifier, str):
            self._dev = self._open_by_identifier(device_specifier)
        elif isinstance(device_specifier, usb.core.Device):
            self._dev = device_specifier
        else:
            raise TypeError("device_specifier must be a usb:// string or usb.core.Device")

        self._claim()

    def _open_by_identifier(self, identifier: str) -> usb.core.Device:
        spec = identifier.removeprefix("usb://")
        vendor_product, _, _ = spec.partition("/")
        vendor_str, _, product_str = vendor_product.partition(":")
        vendor = int(vendor_str, 16)
        product = int(product_str, 16)

        if product == QL800_STORAGE_PID:
            raise EditorLiteModeError(
                "Printer is in Editor Lite mode. Hold the Editor Lite button "
                "until the green LED turns off, then reconnect."
            )

        dev = usb.core.find(idVendor=vendor, idProduct=product)
        if dev is None:
            raise PrinterError(f"Device {identifier} not found. Is it plugged in?")
        return dev

    def _claim(self) -> None:
        try:
            if self._dev.is_kernel_driver_active(0):
                self._dev.detach_kernel_driver(0)
                self._was_kernel_driver_active = True
        except (NotImplementedError, usb.core.USBError):
            pass

        self._dev.set_configuration()
        cfg = self._dev.get_active_configuration()

        ep_in = ep_out = None
        for intf in cfg:
            ep_out = usb.util.find_descriptor(
                intf,
                custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress)
                == usb.util.ENDPOINT_OUT,
            )
            ep_in = usb.util.find_descriptor(
                intf,
                custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress)
                == usb.util.ENDPOINT_IN,
            )
            if ep_in and ep_out:
                break

        if ep_in is None or ep_out is None:
            raise PrinterError("Could not find bulk IN/OUT endpoints on device")

        self._ep_out = ep_out
        self._ep_in = ep_in

    def dispose(self) -> None:
        try:
            usb.util.dispose_resources(self._dev)
            if self._was_kernel_driver_active:
                self._dev.attach_kernel_driver(0)
        except Exception:
            pass

    def write(self, data: bytes) -> None:
        """Write all of data, or raise PrinterError.

        pyusb returns a short count, without raising, when a transfer times out
        part-way. That is normal for long jobs, which are limited by print
        speed, so keep going for as long as the printer accepts data.
        """
        sent = 0
        while sent < len(data):
            try:
                n = self._ep_out.write(data[sent:], timeout=int(self.write_timeout))
            except usb.core.USBError as e:
                raise PrinterError(
                    f"USB write failed after {sent} of {len(data)} bytes: {e}"
                ) from e
            if n <= 0:
                raise PrinterError(
                    f"Printer stopped accepting data after {sent} of {len(data)} bytes"
                )
            sent += n

    def _read_packet(self, timeout_ms: int = 500) -> bytes | None:
        """Do one read. Returns a 32-byte packet, or None if none was waiting."""
        try:
            chunk = bytes(self._ep_in.read(64, timeout=timeout_ms))
        except usb.core.USBTimeoutError:
            return None
        except usb.core.USBError as e:
            raise PrinterError(f"USB read failed: {e}") from e
        return chunk if len(chunk) == 32 else None  # ZLP or short packet

    def _read_status(self, deadline: float) -> dict | None:
        """Return the next valid status packet, or None once deadline passes."""
        while time.monotonic() < deadline:
            pkt = self._read_packet()
            if pkt is None:
                time.sleep(_IDLE_POLL_S)  # ZLPs return at once; don't spin
                continue
            status = parse_status(pkt)
            if status["valid"]:
                return status
        return None

    def request_status(self) -> dict:
        """Ask for status and return the reply. Do not call during printing."""
        # Discard leftovers so an old packet can't be mistaken for the reply.
        while self._read_packet(timeout_ms=50) is not None:
            pass

        self.write(b"\x1B\x69\x53")
        deadline = time.monotonic() + 3.0
        while (status := self._read_status(deadline)) is not None:
            # Skip progress packets the printer sent on its own.
            if status["status_type"] not in (
                "print_completed", "notification", "phase_change"
            ):
                return status
        return parse_status(b"")

    def send_page(self, data: bytes, timeout_s: float) -> dict:
        """Write one page and wait until the printer confirms it.

        Returns the "print_completed" status. Raises StatusError if the printer
        reports an error, or PrinterError if the write fails or no confirmation
        arrives within timeout_s of the end of the write.
        """
        received: list[dict] = []
        stop = threading.Event()

        def _reader() -> None:
            while not stop.is_set():
                try:
                    status = self._read_status(time.monotonic() + _IDLE_POLL_S)
                except PrinterError:
                    return  # the read below reports it if it persists
                if status is not None:
                    received.append(status)

        reader = threading.Thread(target=_reader, daemon=True)
        reader.start()
        write_error: PrinterError | None = None
        try:
            self.write(data)
        except PrinterError as e:
            write_error = e
        finally:
            # One endpoint, one reader: finish here before reading below.
            stop.set()
            reader.join()

        if write_error is not None:
            # The printer's own explanation beats "write timed out".
            for status in received:
                raise_for_error(status)
            raise write_error

        completed: dict | None = None
        deadline = time.monotonic() + timeout_s
        while True:
            status = received.pop(0) if received else self._read_status(deadline)
            if status is None:
                break
            raise_for_error(status)

            kind = status["status_type"]
            if kind == "print_completed":
                completed = status
                deadline = time.monotonic() + _READY_TIMEOUT_S
            elif kind == "phase_change" and status["phase"] == "receiving":
                if completed is not None:
                    return completed
            elif kind == "notification":
                if status["notification"] == "cooling_started":
                    deadline = time.monotonic() + _COOLING_TIMEOUT_S
                elif status["notification"] == "cooling_finished":
                    deadline = time.monotonic() + timeout_s

        if completed is None:
            raise PrinterError(
                "The printer did not confirm that the label printed. "
                "Check the printer before retrying."
            )
        return completed
