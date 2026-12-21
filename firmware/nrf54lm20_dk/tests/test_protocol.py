import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from protocol import Decoder, encode, decode_payload
PING=bytes.fromhex('A5 01 02 01 00 00 00 87 79')
RESP=bytes.fromhex('A5 01 81 2A 00 0A 00 00 01 01 D9 B3 00 9C 01 00 00 67 E8')
class ProtocolTests(unittest.TestCase):
    def test_literal_ping_and_fixture(self):
        self.assertEqual(encode(2,1),PING)
        frame=Decoder().feed(RESP,0)[0]
        self.assertEqual(frame['req_id'],42)
        row=decode_payload(frame)['results'][0]
        self.assertEqual((row['engine'],row['p_q'],row['c_q'],row['infer_us']),(1,217,179,412))
    def test_all_splits_and_concatenation(self):
        for i in range(len(RESP)+1):
            d=Decoder(); result=d.feed(RESP[:i],0)+d.feed(RESP[i:],1)
            self.assertEqual(len(result),1)
        self.assertEqual(len(Decoder().feed(b'noise'+PING+RESP,0)),2)
    def test_crc_drop_and_stalled_length_recovery(self):
        d=Decoder(); self.assertEqual(d.feed(PING[:-1]+b'\x00',0),[])
        self.assertEqual(len(d.feed(PING,1)),1)
        d=Decoder(); self.assertEqual(d.feed(bytes.fromhex('A5 01 01 00 00 EB 00')+RESP,0),[])
        self.assertEqual(len(d.feed(b'',50)),1)
    def test_header_deadline_and_oversized(self):
        d=Decoder(); d.feed(PING[:3],0); self.assertEqual(d.feed(b'',50),[])
        self.assertEqual(len(d.feed(PING,51)),1)
        self.assertEqual(len(Decoder().feed(bytes.fromhex('A5 01 01 00 00 FF FF')+PING,0)),1)
    def test_new_partial_frame_keeps_its_own_deadline(self):
        d=Decoder()
        d.feed(bytes.fromhex('A5 01 01 00 00 EB 00'),0)
        d.feed(PING[:4],49)
        self.assertEqual(d.feed(b'',50),[])
        self.assertEqual(len(d.feed(PING[4:],51)),1)
        d=Decoder()
        d.feed(bytes.fromhex('A5 01 01 00 00 EB 00'),0)
        d.feed(PING[:4],49)
        d.feed(b'',50)
        d.feed(b'',99)  # new candidate expires at its own 50ms limit
        self.assertEqual(d.feed(PING[4:],100),[])
        self.assertEqual(len(d.feed(PING,101)),1)
    def test_encode_rejects_invalid_fields(self):
        for args in [(2,-1),(2,65536),(256,1),(2,1,b'x'*236)]:
            with self.assertRaises(ValueError): encode(*args)
    def test_semantically_invalid_responses_rejected(self):
        for payload in [b'',bytes([0,0]),bytes([0,1,1,217,0,0])+bytes(4),bytes([1,1,1,217,179,0])+bytes(4)]:
            with self.assertRaises(ValueError): decode_payload({'type':0x81,'payload':payload,'req_id':1,'version':1})
    def test_status_and_info_no_model(self):
        status=decode_payload({'type':0x82,'payload':bytes([1,1,68,0])+bytes(10),'version':1,'req_id':1})
        self.assertEqual(status['models'],0)
        with self.assertRaises(ValueError): decode_payload({'type':0x83,'payload':bytes(11),'version':1,'req_id':1})
    def test_status_and_info_report_axon_model_identity(self):
        status=decode_payload({'type':0x82,'payload':bytes([1,1,68,2])+bytes(10),'version':1,'req_id':1})
        info=decode_payload({'type':0x83,'payload':bytes.fromhex('02 04 00 00 00 00 00 00 04 2F F4 61'),'version':1,'req_id':1})
        self.assertEqual(status['models'],2)
        self.assertEqual(info,{'fw_build':0x402,'neuton_model_id':0,'axon_model_id':0x61F42F04})
if __name__=='__main__': unittest.main()
