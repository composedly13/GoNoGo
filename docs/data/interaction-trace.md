# Interaction Trace contract

State changes alone are insufficient. A Controller may send ON while the target is already ON; the unchanged state does not erase the command intent.

The minimum trace fields are:

```text
timestamp
source_class
source_token
fabric_context
auth_mode
command_kind
resolved_target
pre_state
post_state
result
delta_t
```

`source_class` begins with `CASE`, `LOCAL`, and `GROUP`. `command_kind` begins with `ON`, `OFF`, and `TOGGLE`.

The machine-readable minimum contract is [interaction_trace.schema.json](../../configs/interaction_trace.schema.json). As of 2026-10-16, [the ESP trace/1 parser](../../src/README.md) validates the extended device profile, and [the SQLite recorder](../../src/README.md) stores raw receipts and derived records. The original eleven required fields remain unchanged. Recorded Interactions are not automatically a labeled training dataset.

Hidden automation context must remain separate from model-visible endpoint traces when future experiments generate data.
