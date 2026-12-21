import sys
from pathlib import Path
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from protocol import encode
from serial_probe import Client

class Port:
    def __init__(self, chunks): self.chunks=iter(chunks); self.writes=[]
    def write(self,data): self.writes.append(data)
    def read(self,n): return next(self.chunks,b'')

class ClientTests(unittest.TestCase):
    def test_late_response_discard_and_wrap(self):
        status=bytes([1,1,68,0])+bytes(10)
        port=Port([encode(0x82,3,status),encode(0x82,65535,status),encode(0x82,0,status)])
        c=Client(port); c.next_id=65535
        self.assertEqual(c.request(2)['frame']['req_id'],65535)
        self.assertEqual(c.request(2)['frame']['req_id'],0)
        self.assertEqual(len(port.writes),2)
    def test_timeout_without_retry(self):
        port=Port([]); c=Client(port)
        with patch('serial_probe.time.monotonic',side_effect=[0,.01,.16,.17]):
            with self.assertRaises(TimeoutError): c.request(2)
        self.assertEqual(len(port.writes),1)
    def test_busy_does_not_write(self):
        port=Port([]); c=Client(port); c.lock.acquire()
        with self.assertRaises(RuntimeError): c.request(2)
        self.assertEqual(port.writes,[])
