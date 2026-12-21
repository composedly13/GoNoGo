import copy
import math
import unittest
from handoff68.features import extract, quantize, convert_episode
from handoff68.labels import label_at


def event(t, src='A', state=True, before=False, kind='CASE', seq=1):
    return dict(device_id='dev', boot_id='boot', resolved_target='light', seq=seq,
                mono_ms=t, source_class=kind, source_token=src, command_kind='ON' if state else 'OFF',
                pre_state=before, post_state=state, delta_t=0.)


def history(rows):
    for i, e in enumerate(rows):
        e['seq'] = i+1
        e['delta_t'] = (e['mono_ms']-rows[i-1]['mono_ms'])/1000 if i else 0.
    return rows


def episode(rows, until=20000, pause=None):
    return dict(events=history(rows), observed_until_ms=until, intervention_ms=pause)


class FeatureTests(unittest.TestCase):
    def test_padding_and_literal_one_on(self):
        self.assertEqual(extract([event(0)]), [0]*56 + [0,127,0,0,127,0,127,0] + [0,32,127,8])
    def test_half_up_and_invalid(self):
        self.assertEqual(quantize(.5),64)
        for v in [-.1, 1.1, math.nan, math.inf]:
            with self.assertRaises(ValueError): quantize(v)
    def test_case_filter_group_toggle_and_same_source(self):
        rows=history([event(0),event(1000,'G',False,True,'GROUP'),event(2000,'B')])
        rows[-1]['command_kind']='TOGGLE'
        q=extract(rows)
        self.assertEqual(q[48:51],[0,0,127])
        self.assertEqual(q[60:64],[127,0,127,21])
        self.assertEqual(q[64:],[18,64,127,24])
        rows[1]['source_class']='LOCAL'
        self.assertEqual(extract(rows)[66],16)
    def test_history_window_vs_rate_and_first_same(self):
        rows=history([event(i*1000) for i in range(10)])
        q=extract(rows)
        self.assertEqual(q[3],0)
        self.assertEqual(q[11],127)
        self.assertEqual(q[67],79)
        self.assertEqual(q[7],21)  # delta from outside K8 is retained
    def test_rate_boundary_scope_and_local_outside_window(self):
        rows=history([event(0,'L',False,True,'LOCAL')]+[event(30000+i) for i in range(8)])
        self.assertEqual(extract(rows)[66:], [127,64])
        rows=history([event(0),event(30000)])
        self.assertEqual(extract(rows)[67],16)
        rows[0]['resolved_target']='other'
        self.assertEqual(extract(rows)[67],8)
    def test_identity_rename_and_future_independence(self):
        rows=history([event(0),event(1000,'B',False,True),event(2000)])
        renamed=copy.deepcopy(rows)
        for e in renamed: e['source_token']='renamed-'+e['source_token']
        self.assertEqual(extract(rows),extract(renamed))
        self.assertEqual(extract(rows[:1]),extract([rows[0]]))
    def test_invalid_input_rejected(self):
        for key,value in [('source_class','UNKNOWN'),('delta_t',-1),('post_state',0),('source_token','')]:
            e=event(0); e[key]=value
            with self.assertRaises(ValueError): extract([e])
        with self.assertRaises(ValueError): extract([])
    def test_boot_boundary(self):
        rows=history([event(0),event(1000)])
        rows[0]['boot_id']='old'
        self.assertEqual(extract(rows)[67],8)


class LabelTests(unittest.TestCase):
    def test_two_oppositions_and_inclusive_15s(self):
        ep=episode([event(0),event(7000,'B',False,True),event(15000)],until=15000)
        self.assertEqual(label_at(ep,0)['value'],1)
        ep['events'][2]['mono_ms']=15001
        self.assertEqual(label_at(ep,0)['value'],0)
    def test_noops_not_oppositions(self):
        ep=episode([event(0),event(1000,'B',True,True),event(2000,'C',True,True)])
        self.assertEqual(label_at(ep,0)['value'],0)
    def test_noop_updates_comparator_without_counting(self):
        ep=episode([event(0),event(1000,'B',True,True),event(2000,'B',False,True),event(3000)])
        self.assertEqual(label_at(ep,0)['value'],0)
    def test_noop_case_anchor_initializes_comparator(self):
        ep=episode([event(0,'A',True,True),event(1000,'B',False,True),event(2000,'A')])
        self.assertEqual(label_at(ep,0)['value'],1)
    def test_local_group_reset(self):
        for kind in ['LOCAL','GROUP']:
            ep=episode([event(0),event(1000,'B',False,True),event(1500,'L',False,False,kind),event(2000)])
            self.assertIsNone(label_at(ep,0)['value'])
    def test_group_anchor_is_not_controller_aware(self):
        ep=episode([event(0,'G',True,False,'GROUP'),event(1000,'B',False,True),event(2000,'A')])
        self.assertIsNone(label_at(ep,0)['value'])
    def test_incomplete_observation_pause_unknown_gap(self):
        ep=episode([event(0)],until=14999)
        self.assertIsNone(label_at(ep,0)['value'])
        ep['observed_until_ms']=15000
        self.assertEqual(label_at(ep,0)['value'],0)
        ep['intervention_ms']=100
        self.assertIsNone(label_at(ep,0)['value'])
        for key,value in [('source_class','UNKNOWN'),('seq',4),('boot_id','new')]:
            ep=episode([event(0),event(1000,'B',False,True)])
            ep['events'][1][key]=value
            self.assertIsNone(label_at(ep,0)['value'])
    def test_proven_positive_before_pause_retained(self):
        ep=episode([event(0),event(1000,'B',False,True),event(2000)],until=2500,pause=2300)
        self.assertEqual(label_at(ep,0)['value'],1)
        ep['intervention_ms']=2000
        self.assertIsNone(label_at(ep,0)['value'])
    def test_gap_straddling_horizon_cannot_prove_negative(self):
        ep=episode([event(0),event(16000)],until=20000)
        ep['events'][1]['seq']=4
        self.assertIsNone(label_at(ep,0)['value'])
    def test_anchor_at_pause_and_no_past_borrow(self):
        ep=episode([event(0),event(1000,'B',False,True),event(2000)],pause=1000)
        self.assertIsNone(label_at(ep,1)['value'])
        ep['intervention_ms']=None
        self.assertEqual(label_at(ep,1)['value'],0)

if __name__=='__main__': unittest.main()
