"""Immutable local 68-byte experimental bundles; no cloud upload."""
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import binascii
import struct
from traceprep.bundle import _validate_episodes
from .features import SPEC, convert_episode, extract
from .labels import LEGACY_POLICY, POLICY, label_at

SCHEMA='handoff68-draft-bundle-v1'
FILES={'episodes.jsonl','samples.jsonl','features_v1.csv','summary.json','local_vectors.json'}

def sha(data): return hashlib.sha256(data).hexdigest()
def dumps(obj): return json.dumps(obj,ensure_ascii=False,sort_keys=True,allow_nan=False,indent=2)+'\n'
def jsonl(rows): return ''.join(json.dumps(r,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n' for r in rows)


def request_bytes(q,ident):
    body=struct.pack('<BBHHBBB',1,1,ident,71,1,0,68)+bytes(q)
    return b'\xa5'+body+struct.pack('<H',binascii.crc_hqx(body,0xffff))


def _check_policy(label_policy):
    if label_policy not in (POLICY, LEGACY_POLICY):
        raise ValueError('unsupported label policy')


def samples_from_episodes(episodes, label_policy=POLICY):
    _check_policy(label_policy)
    _validate_episodes(episodes)
    result=[]
    for raw in episodes:
        ep=convert_episode(raw)
        for i,e in enumerate(ep['events']):
            q=extract(ep['events'][:i+1])
            target=label_at(ep,i,label_policy)
            result.append(dict(episode_id=ep['episode_id'],group_id=ep['group_id'],split=ep['split'],
                               origin='synthetic',family=ep['scenario_family'],seq=e['seq'],mono_ms=e['mono_ms'],
                               device_id=e['device_id'],boot_id=e['boot_id'],q=q,
                               label=target['value'],label_reason=target['reason'],
                               request_hex=request_bytes(q,e['seq']%65536).hex(' ')))
    return result


def derive(episodes,label_policy=POLICY):
    _check_policy(label_policy)
    samples=samples_from_episodes(episodes,label_policy)
    counts={}
    for split in ['train','validation','test']:
        rows=[r for r in samples if r['split']==split]; c=Counter(r['label'] for r in rows)
        counts[split]=dict(samples=len(rows),positive=c[1],negative=c[0],unknown=c[None],
                           groups=len({r['group_id'] for r in rows}))
    summary=dict(origin='synthetic',episodes=len(episodes),groups=len({e['group_id'] for e in episodes}),
                 splits=counts,unknown_reasons=dict(Counter(r['label_reason'] for r in samples if r['label'] is None)),
                 feature_spec=SPEC,label_policy=label_policy,team_golden_verified=False)
    stream=io.StringIO(newline='')
    fields=['device_id','boot_id','seq','timestamp','session_id']+[f'f{i:02}' for i in range(68)]+['label']
    writer=csv.DictWriter(stream,fields,lineterminator='\n'); writer.writeheader()
    for r in samples:
        writer.writerow(dict(device_id=r['device_id'],boot_id=r['boot_id'],seq=r['seq'],timestamp=r['mono_ms'],
                             session_id=r['episode_id'],label=r['label'],**{f'f{i:02}':v for i,v in enumerate(r['q'])}))
    vectors=[]
    for ep in episodes[:3]:
        canonical=convert_episode(ep)
        i=min(2,len(canonical['events'])-1)
        q=extract(canonical['events'][:i+1])
        vectors.append(dict(trace=canonical['events'][:i+1],q=q,request_hex=request_bytes(q,42).hex(' ')))
    artifacts={'episodes.jsonl':jsonl(episodes),'samples.jsonl':jsonl(samples),'features_v1.csv':stream.getvalue(),
               'summary.json':dumps(summary),
               'local_vectors.json':dumps(dict(scope='locally generated checks, NOT independent Pi/team goldens',vectors=vectors))}
    return {k:v.encode('utf-8') for k,v in artifacts.items()},summary


def write_bundle(out,episodes,provenance,label_policy=POLICY):
    out=Path(out)
    if out.exists(): raise FileExistsError(out)
    _check_policy(label_policy)
    artifacts,summary=derive(episodes,label_policy)
    manifest=dict(schema=SCHEMA,feature_spec=SPEC,label_policy=label_policy,provenance=provenance,
                  artifacts={k:sha(v) for k,v in artifacts.items()},summary=summary)
    out.mkdir(parents=True)
    for name,data in artifacts.items(): (out/name).write_bytes(data)
    (out/'manifest.json').write_text(dumps(manifest),encoding='utf-8')
    return manifest


def validate_bundle(path):
    path=Path(path); m=json.loads((path/'manifest.json').read_text(encoding='utf-8'))
    label_policy=m.get('label_policy')
    if (m.get('schema')!=SCHEMA or m.get('feature_spec')!=SPEC or
            label_policy not in (POLICY,LEGACY_POLICY) or set(m.get('artifacts',{}))!=FILES):
        raise ValueError('invalid draft bundle manifest')
    data={name:(path/name).read_bytes() for name in FILES}
    for name,content in data.items():
        if sha(content)!=m['artifacts'][name]: raise ValueError('artifact hash mismatch: '+name)
    episodes=[json.loads(line) for line in data['episodes.jsonl'].decode('utf-8').splitlines()]
    expected,summary=derive(episodes,label_policy)
    if data!=expected or summary!=m['summary']: raise ValueError('semantic regeneration mismatch')
    return dict(valid=True,summary=summary)
