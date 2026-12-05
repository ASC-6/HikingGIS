"""Native pipe boundary for a future SCM host. Imports do not create a pipe."""
from dataclasses import dataclass
import struct
from time import monotonic, sleep

from scripts.earth_search_g4_probe import ProbeError
from .model import windows_sid

PIPE_NAME = r'\\.\pipe\HikingGIS.G4.Authority.v1'
ADMINISTRATORS = 'S-1-5-32-544'
FILE_ACCESS_CLIENT = '0x12019b'  # No FILE_CREATE_PIPE_INSTANCE / FILE_APPEND_DATA.


@dataclass(frozen=True)
class PipePolicy:
    service_sid: str
    client_sids: tuple[str, ...]
    approver_sids: tuple[str, ...]

    def descriptor(self):
        principals = {*self.client_sids, *self.approver_sids}
        if (not windows_sid(self.service_sid) or not self.service_sid.startswith('S-1-5-80-')
                or not principals or any(not windows_sid(sid) for sid in principals)):
            raise ProbeError('BLOCKED_CONFIGURATION')
        return ('D:P(A;;GA;;;SY)(A;;GA;;;' + self.service_sid + ')'
                + ''.join(f'(A;;{FILE_ACCESS_CLIENT};;;{sid})' for sid in sorted(principals)))


class PipeConnection:
    """Byte framing and deadlines over an OS-authenticated local pipe handle."""

    def __init__(self, native, handle):
        self.native = native
        self.handle = handle

    def receive_frame(self, maximum, deadline):
        size, = struct.unpack('!I', self.read_exactly(4, deadline))
        if not 0 < size <= maximum:
            raise ProbeError('IPC_SIZE')
        return self.read_exactly(size, deadline)

    def read_exactly(self, size, deadline):
        result = bytearray()
        while len(result) < size:
            if monotonic() >= deadline:
                raise TimeoutError()
            chunk = self.native.read_available(self.handle, size - len(result))
            if chunk:
                result.extend(chunk)
            else:
                sleep(0.01)
        return bytes(result)

    def authenticated_peer(self):
        return self.native.peer(self.handle)

    def send_frame(self, frame, deadline):
        message = struct.pack('!I', len(frame)) + frame
        position = 0
        while position < len(message):
            if monotonic() >= deadline:
                raise TimeoutError()
            count = self.native.write_available(self.handle, message[position:])
            if count:
                position += count
            else:
                sleep(0.01)

    def close(self):
        self.native.disconnect(self.handle)
