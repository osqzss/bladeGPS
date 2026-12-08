"""
ubxio.py - Small helpers for talking to a u-blox M8 receiver over a serial
port with pyubx2: send a poll or a command and wait for the matching
response or acknowledgement, and split a raw byte stream into UBX frames.

Shared by ubx_config.py, ubx_log.py and analyze.py.
"""

import time

import serial
from pyubx2 import UBXReader, UBXMessage, POLL, SET

DEFAULT_PORT = "/dev/serial/by-id/usb-u-blox_AG_-_www.u-blox.com_u-blox_GNSS_receiver-if00"
DEFAULT_BAUD = 9600  # Ignored by the USB CDC port, used for UART ports

# Messages used for the bias investigation, all output at 1 Hz on USB.
LOG_MESSAGES = [
    "NAV-PVT", "NAV-SAT", "NAV-CLOCK", "NAV-POSECEF", "NAV-TIMEGPS",
    "NAV-DOP", "RXM-RAWX", "RXM-SFRBX", "MON-HW",
]

# UBX class and ID bytes of the messages above.
MSG_IDS = {
    "NAV-PVT": (0x01, 0x07), "NAV-SAT": (0x01, 0x35),
    "NAV-CLOCK": (0x01, 0x22), "NAV-POSECEF": (0x01, 0x01),
    "NAV-TIMEGPS": (0x01, 0x20), "NAV-DOP": (0x01, 0x04),
    "RXM-RAWX": (0x02, 0x15), "RXM-SFRBX": (0x02, 0x13),
    "MON-HW": (0x0A, 0x09),
}

MSG_NAMES = {v: k for k, v in MSG_IDS.items()}
MSG_NAMES.update({(0x05, 0x01): "ACK-ACK", (0x05, 0x00): "ACK-NAK",
                  (0x01, 0x03): "NAV-STATUS", (0x01, 0x02): "NAV-POSLLH",
                  (0x0A, 0x04): "MON-VER", (0x04, 0x00): "INF-ERROR",
                  (0x04, 0x01): "INF-WARNING", (0x04, 0x02): "INF-NOTICE"})


def open_port(port=DEFAULT_PORT, baud=DEFAULT_BAUD):
    return serial.Serial(port, baud, timeout=0.1)


def ubx_checksum(body):
    ck_a = ck_b = 0
    for b in body:
        ck_a = (ck_a + b) & 0xFF
        ck_b = (ck_b + ck_a) & 0xFF
    return bytes((ck_a, ck_b))


class FrameSplitter:
    """Incremental splitter: feed() raw bytes, get complete UBX frames back.
    Non-UBX bytes (NMEA, garbage) are skipped."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        frames = []
        while True:
            i = self.buf.find(b"\xb5\x62")
            if i < 0:
                # Keep a trailing 0xB5 that may start the next frame
                self.buf = self.buf[-1:] if self.buf[-1:] == b"\xb5" else bytearray()
                break
            if i > 0:
                del self.buf[:i]
            if len(self.buf) < 6:
                break
            length = self.buf[4] | (self.buf[5] << 8)
            if length > 8192:
                del self.buf[:2]  # Implausible length, resync
                continue
            n = 6 + length + 2
            if len(self.buf) < n:
                break
            frame = bytes(self.buf[:n])
            if ubx_checksum(frame[2:n - 2]) == frame[n - 2:]:
                frames.append(frame)
                del self.buf[:n]
            else:
                del self.buf[:2]
        return frames


def iter_frames_file(path, chunk=65536):
    """Yield every valid UBX frame of a log file."""
    sp = FrameSplitter()
    with open(path, "rb") as f:
        while True:
            data = f.read(chunk)
            if not data:
                break
            for fr in sp.feed(data):
                yield fr


def parse(frame, msgmode=0):
    """Parse one raw UBX frame; returns None if pyubx2 cannot parse it."""
    try:
        return UBXReader.parse(frame, msgmode=msgmode, validate=0)
    except Exception:
        return None


class Receiver:
    """Request/response access to the receiver."""

    def __init__(self, port=DEFAULT_PORT, baud=DEFAULT_BAUD):
        self.ser = open_port(port, baud)
        self.sp = FrameSplitter()
        self.ser.reset_input_buffer()

    def close(self):
        self.ser.close()

    def _wait(self, match, timeout):
        t_end = time.time() + timeout
        while time.time() < t_end:
            data = self.ser.read(4096)
            if not data:
                continue
            for fr in self.sp.feed(data):
                r = match(fr)
                if r is not None:
                    return r
        return None

    def poll(self, poll_frame, timeout=2.0, retries=2):
        """Send a poll frame and return the raw response frame, or None
        (timeout or ACK-NAK). The response must have the same class/ID and,
        for keyed polls (CFG-MSG, CFG-PRT, CFG-TP5...), start with the same
        payload bytes."""
        cls, mid = poll_frame[2], poll_frame[3]
        key = poll_frame[6:-2]

        def match(fr):
            if fr[2] == 0x05 and fr[3] == 0x00 and fr[6] == cls and fr[7] == mid:
                return b""  # ACK-NAK
            if fr[2] == cls and fr[3] == mid and len(fr) > 8 and fr[6:6 + len(key)] == key:
                return fr
            return None

        for _ in range(retries + 1):
            self.ser.write(poll_frame)
            r = self._wait(match, timeout)
            if r == b"":
                return None
            if r is not None:
                return r
        return None

    def send_cfg(self, frame, timeout=2.0):
        """Send a CFG frame and wait for ACK-ACK (True) or ACK-NAK (False).
        Returns None on timeout."""
        cls, mid = frame[2], frame[3]

        def match(fr):
            if fr[2] == 0x05 and fr[6] == cls and fr[7] == mid:
                return fr[3] == 0x01
            return None

        self.ser.write(frame)
        return self._wait(match, timeout)


def poll_frame(identity, **kw):
    cls = identity.split("-")[0]
    return UBXMessage(cls, identity, POLL, **kw).serialize()


def set_frame(identity, **kw):
    cls = identity.split("-")[0]
    return UBXMessage(cls, identity, SET, **kw).serialize()
