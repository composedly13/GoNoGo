"""Train and replay PC models; 15s draft labels, no MCU engine conversion."""
import csv
import io
import json
from pathlib import Path
import platform
import numpy as np
from learning.metrics import evaluate, select_threshold
from .bundle import dumps, sha, validate_bundle
from .features import SPEC
from .labels import POLICY
from .models import fit_model, predict, quantized_output


def load_rows(data):
    validate_bundle(data)
    return [json.loads(line) for line in (Path(data)/'samples.jsonl').read_text(encoding='utf-8').splitlines()]


def xy(rows):
    return np.asarray([r['q'] for r in rows],dtype=float)/127, np.asarray([r['label'] for r in rows],dtype=float)


def rule_score(row):
    """Causal baseline matching the N5 CASE comparator rule using wire features."""
    run=0; previous=None
    for i in range(8):
        slot=row['q'][i*8:i*8+8]
        if not any(slot[:3]): continue
        if slot[0]==127 or slot[2]==127:
            previous=None;run=0;continue
        if slot[1]!=127: continue
        if slot[6]!=127:
            # A CASE no-op updates the comparison direction but does not count.
            previous=slot[4]
            continue
        opposed=previous is not None and slot[3]==0 and slot[4]!=previous
        run=run+1 if opposed else 0
        previous=slot[4]
    return float(run>=2)


def prediction_csv(models,rows):
    x=np.asarray([r['q'] for r in rows],dtype=float)/127
    scores={name:predict(model,x) for name,model in models.items()}
    stream=io.StringIO(newline='')
    fields=['episode_id','group_id','split','seq','label','label_reason','model','p_repeat','p_q','c_q','prediction']
    writer=csv.DictWriter(stream,fields,lineterminator='\n');writer.writeheader()
    for name,model in models.items():
        for r,p in zip(rows,scores[name]):
            p_q,c_q=quantized_output(float(p))
            writer.writerow({**{k:r[k] for k in fields[:6]},'model':name,'p_repeat':format(float(p),'.17g'),
                             'p_q':p_q,'c_q':c_q,'prediction':int(p>=model['threshold'])})
    return stream.getvalue()


def metric_rows(model,rows):
    known=[r for r in rows if r['label'] is not None]
    if not known: return None
    x,y=xy(known);p=predict(model,x)
    result=evaluate(y,p,model['threshold'])
    result['wire_quantized']=evaluate(y,np.floor(p*255+.5)/255,model['threshold'])
    return result


def choose_threshold(y,p):
    """On validation, balance overall correctness and repeat recall explicitly."""
    candidates=np.unique(np.concatenate(([0.,1.],p)))
    return float(max(candidates,key=lambda t:(
        min(evaluate(y,p,float(t))['accuracy'],evaluate(y,p,float(t))['recall']),
        evaluate(y,p,float(t))['balanced_accuracy'],
        -evaluate(y,p,float(t))['fpr'],float(t))))


def code_hashes():
    root=Path(__file__).resolve().parents[1]
    files=list((root/'handoff68').glob('*.py'))+list((root/'traceprep').glob('*.py'))
    files += [root/'learning/models.py',root/'learning/metrics.py',root/'learning/features.py']
    return {str(p.relative_to(root)).replace('\\','/'):sha(p.read_bytes()) for p in sorted(files)}


def train(data,out,seed=20261009,epochs=200):
    out=Path(out);data=Path(data)
    if out.exists(): raise FileExistsError(out)
    rows=load_rows(data)
    known={s:[r for r in rows if r['split']==s and r['label'] is not None] for s in ('train','validation','test')}
    tx,ty=xy(known['train']);vx,vy=xy(known['validation'])
    models={};histories={};validation={}
    # This stage cannot see test inputs/labels. Freeze selection before test scoring.
    candidate_kinds=('logistic','mlp8','mlp16','mlp32','mlp64','mlp128')
    for kind in candidate_kinds:
        model,history=fit_model(kind,tx,ty,vx,vy,seed=seed,epochs=epochs)
        vp=predict(model,vx)
        model['threshold']=choose_threshold(vy,vp)
        models[kind]=model;histories[kind]=history
        validation[kind]=evaluate(vy,vp,model['threshold'])
    selected=max(models,key=lambda k:(min(validation[k]['accuracy'],validation[k]['recall']),
                                     validation[k]['balanced_accuracy'],-validation[k]['fpr'],
                                     -models[k]['parameter_count']))
    selection=dict(selected=selected,criteria='validation minimum(accuracy,repeat recall), balanced accuracy, lower FPR, fewer parameters',
                   thresholds={k:m['threshold'] for k,m in models.items()},validation=validation)
    prior=float(ty.mean())
    results={kind:{split:metric_rows(model,[r for r in rows if r['split']==split]) for split in known}
             for kind,model in models.items()}
    baseline={}
    for split,rr in known.items():
        if not rr: baseline[split]=None;continue
        _,y=xy(rr)
        baseline[split]={'train_prior':evaluate(y,np.full(len(y),prior)),
                         'causal_rule':evaluate(y,np.asarray([rule_score(r) for r in rr]))}
    by_family={family:metric_rows(models[selected],[r for r in known['test'] if r['family']==family])
               for family in sorted({r['family'] for r in known['test']})}
    summary=dict(scope='PC NumPy / synthetic / draft labels; not Nordic or real-home performance',
                 feature_spec=SPEC,label_policy=POLICY,confidence_calibrated=False,board_ready=False,
                 selected=selected,counts={s:dict(all=sum(r['split']==s for r in rows),known=len(rr),
                                                positive=sum(r['label']==1 for r in rr)) for s,rr in known.items()},
                 metrics=results,baselines=baseline,test_by_family=by_family)
    artifacts={f'{k}.json':dumps(m) for k,m in models.items()}
    artifacts.update({'history.json':dumps(histories),'selection.json':dumps(selection),'summary.json':dumps(summary),
                      'predictions.csv':prediction_csv(models,rows), 'REPORT.md':report(summary,models)})
    manifest=dict(schema='pc-handoff68-experiment-v1',data_manifest_sha256=sha((data/'manifest.json').read_bytes()),
                  code_sha256=code_hashes(),python=platform.python_version(),numpy=np.__version__,
                  seed=seed,max_epochs=epochs,artifacts={k:sha(v.encode('utf-8')) for k,v in artifacts.items()})
    out.mkdir(parents=True)
    for name,content in artifacts.items(): (out/name).write_bytes(content.encode('utf-8'))
    (out/'manifest.json').write_text(dumps(manifest),encoding='utf-8')
    return summary


def report(summary,models):
    lines=['# 68개 입력·15초 임시 기준 학습 결과','',
           '**합성 데이터의 PC 실험입니다. 최종 팀 정답 기준, 실제 집 성능, Nordic 추론 결과가 아닙니다.**','',
           f"선택 모델: {summary['selected']} (validation에서만 선택).",'',
           '| 모델 | 파라미터 | 임계값 | test 정확도 | 반복 재현율 | 오탐률 |','|---|---:|---:|---:|---:|---:|']
    for name,m in models.items():
        r=summary['metrics'][name]['test']
        if r: lines.append(f"| {name} | {m['parameter_count']} | {m['threshold']:.2f} | {r['accuracy']:.2%} | {r['recall'] or 0:.2%} | {r['fpr'] or 0:.2%} |")
    lines += ['', '입력은 계약의 68바이트(q/127)이며, 정규화 통계는 정답이 있는 train에서만 계산했습니다.',
              'group 분할을 유지하고 null 정답은 학습·평가에서 제외했습니다. 같은 세션의 여러 행은 독립 시행이 아닙니다.',
              '체크포인트·임계값·모델 선택은 validation만 사용했습니다. test를 보고 재조정하지 않았습니다.',
              '정답은 handoff15-n5-review-comment-v2: (t,t+15초]에서 직전 CASE와 출처·방향이 모두 다른 성공 상태변화 2건을 확인하면 1입니다.',
              'CASE no-op은 비교자를 갱신하지만 횟수에는 넣지 않습니다. LOCAL/GROUP 경계, pause, 미래 누락은 반복 확정 전이면 null이며, GROUP anchor는 null입니다.',
              '0은 개입 없이 15초 전체를 관측하고 반복이 없을 때만 부여합니다. 먼저 반복이 확인된 1은 이후 pause/수집 종료에도 유지합니다.',
              '이 임시 정답 세부 규칙은 팀 최종 합의가 필요합니다. 이전 18개·6초 결과와 직접 성능 비교하지 마세요.',
              '출력 p는 보정되지 않았으며 c_q=abs(2*p_q-255)는 점수의 치우침입니다. 정확할 확률이 아닙니다.',
              'summary.json에 출력 8비트 양자화 전후 결과, 단순 규칙·상수 기준선, 상황별 결과가 있습니다.',
              '입력만 전송 형식으로 양자화했으며, 가중치와 PC 계산은 부동소수입니다. TFLite/Axon/Neuton 변환은 하지 않았습니다.',
              'Neuton/Axon engine 번호를 PC 모델에 붙이지 않았고 보드에 탑재하지 않았습니다.',
              '팀 골든 벡터와 실제 ESP/Pi 기록에 대한 검증은 남아 있습니다.','']
    return '\n'.join(lines)


def validate_artifacts(out,data):
    out=Path(out);data=Path(data);m=json.loads((out/'manifest.json').read_text(encoding='utf-8'))
    model_names=('logistic','mlp8','mlp16','mlp32','mlp64','mlp128')
    expected={f'{k}.json' for k in model_names}|{'history.json','selection.json','summary.json','predictions.csv','REPORT.md'}
    if m.get('schema')!='pc-handoff68-experiment-v1' or set(m.get('artifacts',{}))!=expected:
        raise ValueError('invalid experiment manifest')
    if sha((data/'manifest.json').read_bytes())!=m['data_manifest_sha256']:
        raise ValueError('dataset manifest differs')
    if m['code_sha256']!=code_hashes(): raise ValueError('training code differs; rerun to new output folder')
    for name,digest in m['artifacts'].items():
        if sha((out/name).read_bytes())!=digest: raise ValueError('artifact hash mismatch: '+name)
    rows=load_rows(data)
    models={k:json.loads((out/f'{k}.json').read_text(encoding='utf-8')) for k in model_names}
    if prediction_csv(models,rows).encode('utf-8')!=(out/'predictions.csv').read_bytes():
        raise ValueError('saved model prediction replay mismatch')
    summary=json.loads((out/'summary.json').read_text(encoding='utf-8'))
    for kind,model in models.items():
        for split in ('train','validation','test'):
            actual=metric_rows(model,[r for r in rows if r['split']==split])
            if actual!=summary['metrics'][kind][split]: raise ValueError('metric replay mismatch')
    return dict(valid=True,prediction_rows=len(rows)*len(models),scope='hashes, data semantics, saved models and metrics replay')


def replay(out,data,dest):
    validate_artifacts(out,data)
    from traceprep.generate import demo_examples
    from .bundle import samples_from_episodes
    dest=Path(dest)
    if dest.exists(): raise FileExistsError(dest)
    selected=json.loads((Path(out)/'selection.json').read_text(encoding='utf-8'))['selected']
    models={selected:json.loads((Path(out)/f'{selected}.json').read_text(encoding='utf-8'))}
    rows=samples_from_episodes(demo_examples())
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_bytes(prediction_csv(models,rows).encode('utf-8'))
    return dict(anchors=len(rows),models=1,selected=selected,output=str(dest),scope='synthetic demo, no board inference')
