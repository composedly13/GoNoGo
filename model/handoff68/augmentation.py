"""Create an additive synthetic scenario batch with independent group IDs."""
import json
from pathlib import Path
from traceprep.generate import FAMILIES, generate_episodes
from .bundle import sha, write_bundle


def augment(source,out,seed,per_family):
    source=Path(source);out=Path(out)
    if out.exists(): raise FileExistsError(out)
    manifest=source/'manifest.json'
    existing=[json.loads(line) for line in (source/'episodes.jsonl').read_text(encoding='utf-8').splitlines()]
    added=generate_episodes(seed,per_family)
    old_groups={e['group_id'] for e in existing}
    new_groups={e['group_id'] for e in added}
    if old_groups & new_groups: raise ValueError('augmentation group collision')
    result=write_bundle(out,existing+added,dict(parent_manifest_sha256=sha(manifest.read_bytes()),
                                              method='existing raw synthetic episodes plus new independent seeded groups',
                                              added_seed=seed,added_per_family=per_family,
                                              added_groups=len(new_groups),raw_observations_extended=False))
    return result['summary']


def augment_families(source, out, seed, per_family, families):
    """Add independent groups from selected synthetic families only.

    Each selected family keeps the generator's 80/10/10 group split so newly
    generated validation and test groups remain disjoint from training.
    """
    source, out = Path(source), Path(out)
    if out.exists():
        raise FileExistsError(out)
    selected = tuple(families)
    if (type(seed) is not int or seed < 0 or type(per_family) is not int
            or per_family < 10 or per_family % 10 or not selected
            or len(set(selected)) != len(selected)
            or any(family not in FAMILIES for family in selected)):
        raise ValueError("invalid seed, per-family count, or selected family")
    manifest = source / "manifest.json"
    existing = [json.loads(line) for line in
                (source / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
    added = [episode for episode in generate_episodes(seed, per_family)
             if episode["scenario_family"] in selected]
    old_groups = {episode["group_id"] for episode in existing}
    new_groups = {episode["group_id"] for episode in added}
    if old_groups & new_groups:
        raise ValueError("augmentation group collision")
    result = write_bundle(
        out, existing + added,
        dict(parent_manifest_sha256=sha(manifest.read_bytes()),
             method="selected synthetic families added with independent group IDs",
             added_seed=seed, added_per_family=per_family,
             added_families=list(selected), added_groups=len(new_groups),
             raw_observations_extended=False))
    return result["summary"]
