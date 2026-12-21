"""PR10 9ba5039 section 5: exact 68 nonnegative int8 wire features."""
import math

SPEC = {'name': 'handoff-spec1-pr10-9ba5039', 'n': 68, 'k': 8,
        'scale': 1/127, 'zero_point': 0, 'status': 'proposal', 'quantizer': 'floor(x*127+0.5)'}


def quantize(x):
    if not isinstance(x, (int, float)) or not math.isfinite(x) or not 0 <= x <= 1:
        raise ValueError('feature outside [0,1]')
    return min(127, math.floor(x*127+.5))


def scope(e):
    return e['device_id'], e['boot_id'], e['resolved_target']


def validate_event(e):
    for name in ('device_id', 'boot_id', 'resolved_target', 'source_token'):
        if not isinstance(e.get(name), str) or not e[name]:
            raise ValueError('missing identity: '+name)
    if e.get('source_class') not in ('LOCAL', 'CASE', 'GROUP'):
        raise ValueError('unknown source class; cannot encode as padding')
    if e.get('command_kind') not in ('ON', 'OFF', 'TOGGLE'):
        raise ValueError('unsupported command')
    if any(type(e.get(name)) is not bool for name in ('pre_state', 'post_state')):
        raise ValueError('states must be booleans')
    if e['command_kind'] != 'TOGGLE' and e['post_state'] != (e['command_kind'] == 'ON'):
        raise ValueError('command and resulting state disagree')
    if e['command_kind'] == 'TOGGLE' and e['pre_state'] == e['post_state']:
        raise ValueError('toggle must change state')
    for name in ('seq', 'mono_ms'):
        if type(e.get(name)) is not int or e[name] < (1 if name == 'seq' else 0):
            raise ValueError('invalid '+name)
    dt=e.get('delta_t')
    if type(dt) not in (int,float) or not math.isfinite(dt) or dt < 0:
        raise ValueError('delta_t must be finite seconds >= 0')


def extract(history):
    """History includes anchor last; all 30s interactions required, not just K8."""
    if not history:
        raise ValueError('empty history')
    rows=[e for e in history if scope(e) == scope(history[-1])]
    for i,e in enumerate(rows):
        validate_event(e)
        if i and (e['mono_ms'] < rows[i-1]['mono_ms'] or e['seq'] <= rows[i-1]['seq']):
            raise ValueError('unordered scope history')
    window=rows[-8:]
    values=[0.]*(8-len(window))*8
    for i,e in enumerate(window):
        values.extend([float(e['source_class']==kind) for kind in ('LOCAL','CASE','GROUP')])
        values.extend([float(i>0 and e['source_token']==window[i-1]['source_token']),
                       float(e['post_state']), float(not e['post_state']),
                       float(e['pre_state']!=e['post_state']), min(1.,math.log2(1+e['delta_t'])/6)])
    cases=[e['source_token'] for e in window if e['source_class']=='CASE']
    now=rows[-1]['mono_ms']
    locals_=[e for e in window if e['source_class']=='LOCAL']
    values.extend([sum(a!=b for a,b in zip(cases,cases[1:]))/7,
                   min(1.,len(set(cases))/4),
                   min(1.,math.log2(1+(now-locals_[-1]['mono_ms'])/1000)/8) if locals_ else 1.,
                   min(1.,sum(0 <= now-e['mono_ms'] <= 30000 for e in rows)/16)])
    return [quantize(x) for x in values]


def convert_episode(ep):
    """Adapter only for validated local synthetic raw schema, not real Recorder."""
    from traceprep.schema import validate_episode
    import json
    errors=validate_episode(ep)
    if errors: raise ValueError('; '.join(errors))
    result=[]
    for e in ep['events']:
        kind={'CASE_UNICAST':'CASE','LOCAL':'LOCAL','UNKNOWN':'UNKNOWN'}[e['source_kind']]
        token=json.dumps([kind,e['fabric_context'],e['peer_node_id']],separators=(',',':'))
        previous=result[-1] if result and result[-1]['boot_id']==e['boot_id'] else None
        result.append(dict(device_id='synthetic-device', boot_id=e['boot_id'], resolved_target='light',
                           seq=e['seq'], mono_ms=e['mono_ms'], source_class=kind, source_token=token,
                           command_kind=e['command'], pre_state=e['state_before'], post_state=e['state_after'],
                           delta_t=(e['mono_ms']-previous['mono_ms'])/1000 if previous else 0.))
    return {**ep,'events':result}
