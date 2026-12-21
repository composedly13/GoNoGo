"""Host codec for proposed gonogo-infer/1; no model or Gate logic."""
import binascii
import struct


def encode(kind, req_id, payload=b'', version=1):
    for value, limit in ((kind, 255), (req_id, 65535), (version, 255)):
        if type(value) is not int or not 0 <= value <= limit:
            raise ValueError('integer field out of range')
    if not isinstance(payload, bytes) or len(payload) > 235:
        raise ValueError('payload must be bytes, at most 235 bytes')
    body = struct.pack('<BBHH', version, kind, req_id, len(payload)) + payload
    return b'\xa5' + body + struct.pack('<H', binascii.crc_hqx(body, 0xffff))


class Decoder:
    """Bounded stream decoder; incomplete frame expires after 50 ms."""
    def __init__(self):
        self.errors = 0
        self.buffer = bytearray()
        self.arrived = []

    def _discard(self, n):
        del self.buffer[:n]
        del self.arrived[:n]

    def _parse(self):
        result = []
        while self.buffer:
            if self.buffer[0] != 0xa5:
                self._discard(1)
                continue
            if len(self.buffer) < 7:
                break
            version, kind, req_id, length = struct.unpack('<BBHH', self.buffer[1:7])
            if length > 235:
                self.errors += 1
                self._discard(1)
                continue
            size = length + 9
            if len(self.buffer) < size:
                break
            frame = bytes(self.buffer[:size])
            if binascii.crc_hqx(frame[1:-2], 0xffff) != int.from_bytes(frame[-2:], 'little'):
                self.errors += 1
                self._discard(1)
                continue
            result.append(dict(version=version, type=kind, req_id=req_id, payload=frame[7:-2]))
            self._discard(size)
        return result

    def feed(self, data, now_ms):
        result = []
        while self.buffer and now_ms - self.arrived[0] >= 50:
            self.errors += 1
            self._discard(1)
            result.extend(self._parse())
        for byte in data:
            self.arrived.append(now_ms)
            self.buffer.append(byte)
            result.extend(self._parse())
        return result


def decode_payload(frame):
    if frame['version'] != 1:
        raise ValueError('unsupported protocol version')
    kind, payload = frame['type'], frame['payload']
    if kind == 0x81:
        if len(payload) < 2 or payload[0] != 0 or payload[1] not in (1, 2) or len(payload) != 2 + 8 * payload[1]:
            raise ValueError('invalid INFER_RESP length/status/count')
        results = []
        for offset in range(2, len(payload), 8):
            engine, p, c, reserved, elapsed = struct.unpack('<BBBBI', payload[offset:offset+8])
            if engine not in (1, 2) or reserved or c != abs(2*p-255) or any(r['engine'] == engine for r in results):
                raise ValueError('invalid INFER_RESP result')
            results.append(dict(engine=engine, p_q=p, c_q=c, infer_us=elapsed))
        return dict(status=0, results=results)
    if kind == 0x82 and len(payload) == 14:
        proto, spec, n, models, uptime, count, errors = struct.unpack('<BBBBIIH', payload)
        if proto != 1 or spec != 1 or n != 68 or models & ~3:
            raise ValueError('incompatible STATUS')
        return dict(proto=proto, spec=spec, n_features=n, models=models, uptime_s=uptime, infer_count=count, error_count=errors)
    if kind == 0x83 and len(payload) == 12:
        build, neuton, axon = struct.unpack('<III', payload)
        return dict(fw_build=build, neuton_model_id=neuton, axon_model_id=axon)
    if kind == 0xee and len(payload) == 2 and 2 <= payload[0] <= 7:
        return dict(error=payload[0], detail=payload[1])
    raise ValueError('invalid response type or length')
