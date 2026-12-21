import argparse
import json
from pathlib import Path
from .bundle import write_bundle, validate_bundle, sha

def main():
    p=argparse.ArgumentParser(description='68-byte proposed contract, 15s draft-label PC experiments')
    sub=p.add_subparsers(dest='cmd',required=True)
    g=sub.add_parser('prepare');g.add_argument('--source',type=Path,required=True);g.add_argument('--out',type=Path,required=True)
    g=sub.add_parser('train');g.add_argument('--data',type=Path,required=True);g.add_argument('--out',type=Path,required=True)
    g.add_argument('--seed',type=int,default=20261009);g.add_argument('--epochs',type=int,default=200)
    g=sub.add_parser('augment');g.add_argument('--source',type=Path,required=True);g.add_argument('--out',type=Path,required=True)
    g.add_argument('--seed',type=int,required=True);g.add_argument('--per-family',type=int,default=100)
    g=sub.add_parser('augment-families');g.add_argument('--source',type=Path,required=True);g.add_argument('--out',type=Path,required=True)
    g.add_argument('--seed',type=int,required=True);g.add_argument('--per-family',type=int,default=100)
    g.add_argument('--families',nargs='+',required=True)
    g=sub.add_parser('validate');g.add_argument('--data',type=Path,required=True);g.add_argument('--model',type=Path)
    g=sub.add_parser('replay');g.add_argument('--data',type=Path,required=True);g.add_argument('--model',type=Path,required=True);g.add_argument('--out',type=Path,required=True)
    args=p.parse_args()
    if args.cmd=='prepare':
        from traceprep.bundle import validate_bundle as validate_raw
        validate_raw(args.source)
        episodes=[json.loads(l) for l in (args.source/'episodes.jsonl').read_text(encoding='utf-8').splitlines()]
        result=write_bundle(args.out,episodes,dict(source_manifest_sha256=sha((args.source/'manifest.json').read_bytes()),
                                                  source_raw_sha256=sha((args.source/'episodes.jsonl').read_bytes()),
                                                  note='raw observations unchanged; labels recomputed, groups preserved'))
        result=result['summary']
    elif args.cmd=='augment':
        from .augmentation import augment
        result=augment(args.source,args.out,args.seed,args.per_family)
    elif args.cmd=='augment-families':
        from .augmentation import augment_families
        result=augment_families(args.source,args.out,args.seed,args.per_family,args.families)
    elif args.cmd=='train':
        from .experiment import train
        result=train(args.data,args.out,args.seed,args.epochs)
    elif args.cmd=='replay':
        from .experiment import replay
        result=replay(args.model,args.data,args.out)
    else:
        result=validate_bundle(args.data)
        if args.model:
            from .experiment import validate_artifacts
            result['model']=validate_artifacts(args.model,args.data)
    print(json.dumps(result,indent=2,ensure_ascii=True))

if __name__=='__main__': main()
