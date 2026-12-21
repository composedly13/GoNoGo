import copy
import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
from handoff68.models import fit_model, predict, validate_model, quantized_output, _initial_params
from handoff68.bundle import write_bundle, validate_bundle, samples_from_episodes
from handoff68.labels import LEGACY_POLICY
from handoff68.augmentation import augment, augment_families
from traceprep.generate import generate_episodes

class ModelTests(unittest.TestCase):
    def data(self):
        q=np.random.default_rng(3).integers(0,128,(32,68)); y=(q[:,0]>63).astype(float)
        return q/127,y
    def test_shapes_and_serialization(self):
        x,y=self.data()
        for kind,parameters in [('logistic',69),('mlp8',561),('mlp16',1121),('mlp32',2241),
                                ('mlp64',4481),('mlp128',8961)]:
            m,h=fit_model(kind,x,y,x,y,epochs=2)
            self.assertEqual(m['parameter_count'],parameters)
            self.assertEqual(m['normalizer']['mean'],x.mean(axis=0).tolist())
            self.assertFalse(m['board_ready'])
            self.assertTrue(m['label_policy']['provisional'])
            restored=json.loads(json.dumps(m))
            np.testing.assert_array_equal(predict(m,x),predict(restored,x))
            self.assertTrue(np.isfinite(predict(m,np.zeros((1,68)))).all())
    def test_wrong_input_or_model_rejected(self):
        x,y=self.data(); m,_=fit_model('logistic',x,y,x,y,epochs=1)
        for bad in [np.zeros((1,18)),np.full((1,68),-.1),np.full((1,68),.1),np.full((1,68),np.nan)]:
            with self.assertRaises(ValueError): predict(m,bad)
        bad=copy.deepcopy(m); bad['params']['w']=[0]*18
        with self.assertRaises(ValueError): validate_model(bad)
        bad=copy.deepcopy(m); bad['label_policy']['provisional']=False
        with self.assertRaises(ValueError): validate_model(bad)
    def test_train_only_scaler(self):
        x,y=self.data(); v=np.full_like(x,1.)
        m,_=fit_model('logistic',x,y,v,y,epochs=1)
        np.testing.assert_array_equal(m['normalizer']['mean'],x.mean(axis=0))

    def test_finetune_initial_params_are_copied_from_pretrained_model(self):
        x,y=self.data()
        pretrained,_=fit_model('mlp8',x,y,x,y,epochs=2)
        before=copy.deepcopy(pretrained)
        initial=_initial_params('mlp8',np.random.default_rng(42),pretrained)
        self.assertEqual(set(initial),set(pretrained['params']))
        for key,value in initial.items():
            np.testing.assert_array_equal(value,pretrained['params'][key])
            self.assertFalse(np.shares_memory(value,np.asarray(pretrained['params'][key])))
        self.assertEqual(pretrained,before)

    def test_finetune_uses_pretrained_weights_and_scaler(self):
        x,y=self.data()
        pretrained,_=fit_model('mlp8',x,y,x,y,epochs=2)
        before=copy.deepcopy(pretrained)
        tuned,_=fit_model('mlp8',x,y,x,y,initial_model=pretrained,
                          learning_rate=.001,epochs=2)
        self.assertEqual(tuned['normalizer'],pretrained['normalizer'])
        self.assertEqual(tuned['training']['initialization'],'pretrained_model')
        self.assertEqual(tuned['training']['learning_rate'],.001)
        self.assertEqual(pretrained,before)

    def test_finetune_rejects_incompatible_initial_model(self):
        x,y=self.data()
        pretrained,_=fit_model('logistic',x,y,x,y,epochs=1)
        with self.assertRaises(ValueError):
            fit_model('mlp8',x,y,x,y,initial_model=pretrained,epochs=1)
    def test_wire_confidence(self):
        self.assertEqual(quantized_output(.5),(128,1))
        self.assertEqual(quantized_output(217/255),(217,179))
        for p in [-1,2,np.nan]:
            with self.assertRaises(ValueError): quantized_output(p)

class BundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.episodes=generate_episodes(20261009,10)
    def test_split_null_and_input_causality(self):
        rows=samples_from_episodes(self.episodes)
        groups={}
        for row in rows:
            self.assertEqual(len(row['q']),68)
            self.assertEqual(len(bytes.fromhex(row['request_hex'])),80)
            self.assertEqual(groups.setdefault(row['group_id'],row['split']),row['split'])
        changed=copy.deepcopy(self.episodes)
        changed[0]['observed_until_ms']+=15000
        rows2=samples_from_episodes(changed)
        self.assertEqual([r['q'] for r in rows],[r['q'] for r in rows2])
        self.assertTrue(any(r['label'] is None for r in rows))
    def test_output_refusal_and_integrity(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'out'
            write_bundle(p,self.episodes,{'test':True})
            self.assertTrue(validate_bundle(p)['valid'])
            with self.assertRaises(FileExistsError): write_bundle(p,self.episodes,{})
            f=p/'samples.jsonl'; f.write_bytes(f.read_bytes()+b' ')
            with self.assertRaises(ValueError): validate_bundle(p)
    def test_legacy_policy_bundle_remains_validatable(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'legacy'
            write_bundle(p,self.episodes,{'legacy':True},label_policy=LEGACY_POLICY)
            self.assertEqual(validate_bundle(p)['summary']['label_policy'],LEGACY_POLICY)
    def test_group_leakage_rejected(self):
        eps=copy.deepcopy(self.episodes)
        eps[1]['group_id']=eps[0]['group_id']; eps[1]['split']='test' if eps[0]['split']!='test' else 'train'
        with self.assertRaises(ValueError): samples_from_episodes(eps)
    def test_augmentation_is_additive_reproducible_and_group_safe(self):
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)/'src';a=Path(td)/'a';b=Path(td)/'b'
            write_bundle(src,self.episodes,{})
            augment(src,a,99,10);augment(src,b,99,10)
            self.assertEqual((a/'episodes.jsonl').read_bytes(),(b/'episodes.jsonl').read_bytes())
            self.assertEqual(validate_bundle(a)['summary']['episodes'],len(self.episodes)+120)
            with self.assertRaises(FileExistsError): augment(src,a,99,10)
    def test_targeted_augmentation_adds_only_selected_families_and_keeps_groups_split(self):
        selected={"opposing_pair", "delayed_opposing_pair"}
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)/'src';out=Path(td)/'targeted'
            write_bundle(src,self.episodes,{})
            summary=augment_families(src,out,100,10,sorted(selected))
            augmented=[json.loads(line) for line in (out/'episodes.jsonl').read_text(encoding='utf-8').splitlines()]
            old_groups={episode['group_id'] for episode in self.episodes}
            added=[episode for episode in augmented if episode['group_id'] not in old_groups]
            self.assertEqual({episode['scenario_family'] for episode in added},selected)
            self.assertEqual(len({episode['group_id'] for episode in added}),20)
            self.assertEqual(summary['episodes'],len(self.episodes)+40)
            by_group={}
            for episode in augmented:
                by_group.setdefault(episode['group_id'],set()).add(episode['split'])
            self.assertTrue(all(len(splits)==1 for splits in by_group.values()))
            self.assertTrue(validate_bundle(out)['valid'])
            with self.assertRaises(ValueError): augment_families(src,Path(td)/'bad',101,10,['not_a_family'])

if __name__=='__main__': unittest.main()
