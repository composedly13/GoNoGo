# Safety Gate policy

Implementation note: this page records the baseline policy. Current [Rule/Safety code](../../src/README.md) uses Rule-confirmed No-Go plus permission, low-risk target, recent LOCAL, linked automation, and verified Source conditions. Nordic confidence is currently supporting data, not an independently calibrated numeric auto-pause threshold. The demo Hold subset is ignore/wait/notify; the maximum baseline choices below remain unchanged.

## Decision semantics

- Go: low repeat risk; continue and record; no LLM call.
- No-Go: high repeat risk, high confidence, and all safety conditions satisfied.
- Hold: insufficient device-level certainty; use structured evidence and a permitted action subset.

## No-Go invariant

The current Matter Command is processed normally. The Gate may only pause the next Command generation of an automation that is explicitly linked and pausable.

## Automatic pause prerequisites

All must be true:

1. User opt-in exists.
2. The target is low risk.
3. A recent LOCAL interaction exists.
4. The decision is No-Go with high confidence.
5. The linked automation can be paused.

Initial eligible classes: light, smart plug, switch, fan.

Never auto-adjust: door lock, gas valve, fire-safety device, critical heating, or another life-safety device.

## Hold choices

The Small LLM receives only the Safety-Gate-approved subset of:

```text
ignore
wait
pause
notify
```

It does not invent devices or free-form actions.
