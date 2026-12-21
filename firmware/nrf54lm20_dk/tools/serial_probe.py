"""PC/USB contract probe. FE is a fixture, never an AI performance test."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import threading
import time

from protocol import Decoder, encode, decode_payload


class Client:
    def __init__(self, port):
        self.port=port
        self.port.timeout=.005
        self.port.write_timeout=.05
        self.decoder=Decoder()
        self.next_id=0
        self.lock=threading.Lock()

    def request(self, kind, payload=b'', *, raw=None, req_id=None):
        if not self.lock.acquire(blocking=False):
            raise RuntimeError('only one in-flight request allowed')
        try:
            ident=self.next_id if req_id is None else req_id
            wire=encode(kind,ident,payload) if raw is None else raw
            self.next_id=(ident+1)&65535
            started=time.monotonic()
            self.port.write(wire)
            while time.monotonic()-started < .150:
                chunk=self.port.read(min(244,max(1,getattr(self.port,'in_waiting',0))))
                now=time.monotonic()
                frames=self.decoder.feed(chunk,now*1000)
                if now-started >= .150: break
                for frame in frames:
                    if frame['req_id']!=ident: continue  # discard late response
                    if frame['type'] not in (kind|0x80,0xee): continue
                    decoded=decode_payload(frame)
                    if frame['type']==0xee and decoded['detail']!=kind: continue
                    return dict(frame=frame,decoded=decoded,rtt_ms=(now-started)*1000)
            raise TimeoutError('150 ms response deadline; no retry')
        finally:
            self.lock.release()


def open_port(name):
    import serial
    port=serial.Serial(port=None,baudrate=115200,timeout=.005,write_timeout=.05,
                       bytesize=8,parity='N',stopbits=1,rtscts=False,dsrdtr=False,xonxoff=False)
    port.dtr=True; port.rts=False; port.port=name; port.open()
    return port


def probe(name):
    with open_port(name) as port:
        port.reset_input_buffer()
        client=Client(port)
        initial=client.request(2)['decoded']
        info=client.request(3)['decoded']
        source_hash=json.loads((Path(__file__).resolve().parents[1]/'axon_n5/export-report.json').read_text(encoding='utf-8'))['source_model_sha256']
        expected_axon_id=int.from_bytes(bytes.fromhex(source_hash)[:4],'little')
        assert initial['models']==2 and info['neuton_model_id']==0 and info['axon_model_id']==expected_axon_id
        timings=[client.request(2)['rtt_ms'] for _ in range(100)]
        fixture=client.request(1,bytes.fromhex('FE 01 04 7F 00 40 64'),req_id=42)
        assert fixture['frame']['payload']==bytes.fromhex('00 01 01 D9 B3 00 9C 01 00 00')
        missing_neuton=client.request(1,bytes([1,1,68])+bytes(68))['decoded']
        assert missing_neuton==dict(error=6,detail=1)
        bad=bytearray(encode(2,client.next_id)); bad[-1]^=1
        try: client.request(2,raw=bytes(bad))
        except TimeoutError: pass
        else: raise AssertionError('CRC corruption must have no response')
        recovered=client.request(2)['decoded']
        # A stalled candidate ahead of a full PING must recover without host retry.
        ident=client.next_id
        stalled=bytes.fromhex('A5 01 01 00 00 EB 00')+encode(2,ident)
        stall=client.request(2,raw=stalled)
        # New partial PING spans the older candidate's expiration. It must keep
        # its own assembly deadline (25ms old when stale candidate expires).
        partial_recovery=[]
        for _ in range(3):
            ident=client.next_id
            ping=encode(2,ident)
            port.write(bytes.fromhex('A5 01 01 00 00 EB 00'))
            time.sleep(.025)
            port.write(ping[:4])
            time.sleep(.035)
            partial_recovery.append(client.request(2,raw=ping[4:])['rtt_ms'])
        client.next_id=65535
        wrap=[client.request(2)['frame']['req_id'],client.request(2)['frame']['req_id']]
        assert wrap==[65535,0]
        assert recovered['infer_count']==initial['infer_count']
    uptimes=[]
    for _ in range(5):
        with open_port(name) as port:
            uptimes.append(Client(port).request(2)['decoded']['uptime_s'])
        time.sleep(.25)
    assert all(b>=a for a,b in zip([initial['uptime_s']]+uptimes,uptimes))
    root=Path(__file__).resolve().parents[1]
    firmware=root/'build/nordic_link/zephyr/zephyr.hex'
    return dict(scope='Windows USB protocol and model metadata; inference is separately tested, no Raspberry Pi test',
                port=name, baud=115200, dtr=True, rts=False, info=info, initial_status=initial,
                ping_count=100, rtt_mean_ms=statistics.mean(timings),rtt_max_ms=max(timings),
                fixture_only=True,fixture_checked=True,missing_neuton=missing_neuton,
                bad_crc_silent=True,stall_recovery_ms=stall['rtt_ms'],req_id_wrap=wrap,
                newer_partial_recovery_count=len(partial_recovery),newer_partial_rtt_ms=partial_recovery,
                reopen_uptimes_s=uptimes,reset_observed=False,
                firmware_sha256=hashlib.sha256(firmware.read_bytes()).hexdigest())


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    result=probe(args.port)
    args.out.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))
