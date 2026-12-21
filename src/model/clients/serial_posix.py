"""Raw 115200 8N1 serial transport for the Pi (Linux), stdlib ``termios`` only.

No pyserial dependency. Opens the udev name (``/dev/gonogo-nrf``) without
flow control. Not available on Windows; tests use a pty on Linux CI.
Whether opening the port resets the DK is still a Part 3 check (2.4).
"""

from __future__ import annotations

import os
import select
import struct
import sys

if sys.platform != "win32":
    import fcntl
    import termios
    import tty
else:  # pragma: no cover - the hub runs on Linux
    fcntl = None
    termios = None
    tty = None

_BAUD = {115200: "B115200", 1000000: "B1000000"}


class PosixSerialTransport:
    def __init__(self, path: str = "/dev/gonogo-nrf", *, baud: int = 115200,
                 lower_modem_lines: bool = False) -> None:
        """``lower_modem_lines``: drop DTR and RTS together right after open and keep
        them low on close (no HUPCL). ESP32 boards reset on some DTR/RTS sequences;
        Part 1 saw no reset on Windows with both low (issue #15, S13).
        """
        if termios is None:
            raise RuntimeError("POSIX serial transport is unavailable on this platform")
        if baud not in _BAUD:
            raise ValueError("unsupported baud rate")
        self.modem_lines_lowered = False
        self._fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            tty.setraw(self._fd)
            attrs = termios.tcgetattr(self._fd)
            speed = getattr(termios, _BAUD[baud])
            attrs[4] = attrs[5] = speed  # ispeed, ospeed
            attrs[2] &= ~(termios.PARENB | termios.CSTOPB | termios.CSIZE)
            attrs[2] |= termios.CS8 | termios.CLOCAL | termios.CREAD
            if hasattr(termios, "CRTSCTS"):
                attrs[2] &= ~termios.CRTSCTS
            attrs[0] &= ~(termios.IXON | termios.IXOFF | termios.IXANY)
            if lower_modem_lines:
                attrs[2] &= ~termios.HUPCL
            termios.tcsetattr(self._fd, termios.TCSANOW, attrs)
            if lower_modem_lines:
                # One ioctl for both lines: never a moment with only one of them low.
                bits = struct.pack("I", termios.TIOCM_DTR | termios.TIOCM_RTS)
                try:
                    fcntl.ioctl(self._fd, termios.TIOCMBIC, bits)
                    self.modem_lines_lowered = True
                except OSError:
                    pass  # e.g. a pty in tests; callers report modem_lines_lowered
            termios.tcflush(self._fd, termios.TCIOFLUSH)
        except BaseException:
            os.close(self._fd)
            raise

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            _, writable, _ = select.select([], [self._fd], [], 0.1)
            if not writable:
                raise OSError("serial write timed out")
            written = os.write(self._fd, view)
            view = view[written:]

    def read(self, timeout_s: float) -> bytes:
        readable, _, _ = select.select([self._fd], [], [], max(0.0, timeout_s))
        if not readable:
            return b""
        data = os.read(self._fd, 512)
        if not data:
            raise OSError("serial device closed")
        return data

    def close(self) -> None:
        os.close(self._fd)

    def __enter__(self) -> PosixSerialTransport:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
