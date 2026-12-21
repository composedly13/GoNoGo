import copy
import json
from pathlib import Path
import tempfile
import unittest
from traceprep.generate import generate_episodes
from handoff68.bundle import write_bundle
from handoff68.experiment import train, validate_artifacts, rule_score

class ExperimentTests(unittest.TestCase):
    def test_causal_rule_uses_noop_as_comparator_without_counting_it(self):
        q=[0]*68
        # CASE slots: A ON, B OFF, a no-op B OFF, then A ON.
        slots=[
            [0,127,0,0,127,0,127,0],
            [0,127,0,0,0,127,127,10],
            [0,127,0,127,0,127,0,10],
            [0,127,0,0,127,0,127,10],
        ]
        for i,slot in enumerate(slots): q[i*8:(i+1)*8]=slot
        self.assertEqual(rule_score({'q':q}),1.0)

    def test_test_data_never_selects_model_and_saved_replay(self):
        episodes=generate_episodes(20261009,10)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); write_bundle(root/'data1',episodes,{})
            train(root/'data1',root/'out1',epochs=2)
            self.assertTrue(validate_artifacts(root/'out1',root/'data1')['valid'])
            modified=copy.deepcopy(episodes)
            # Change only held-out future availability, leaving train/validation untouched.
            for ep in modified:
                if ep['split']=='test': ep['observed_until_ms']=max(ep['events'][-1]['mono_ms'],ep['intervention_ms'] or 0)
            write_bundle(root/'data2',modified,{})
            train(root/'data2',root/'out2',epochs=2)
            for name in ['logistic.json','mlp8.json','mlp16.json','mlp32.json','selection.json']:
                self.assertEqual((root/'out1'/name).read_bytes(),(root/'out2'/name).read_bytes())
            with self.assertRaises(FileExistsError): train(root/'data1',root/'out1',epochs=2)
            model=root/'out1/mlp8.json'; m=json.loads(model.read_text()); m['threshold']=.123
            model.write_text(json.dumps(m))
            with self.assertRaises(ValueError): validate_artifacts(root/'out1',root/'data1')
