# Hub tests

322 tests with the standard library only, run from the repository root:

```bash
python -m unittest discover -s tests
```

| Area | Files |
|---|---|
| Contracts, settings, schema | `test_repository_contracts`, `test_handoff_examples`, `test_hub_config`, `test_internal_schema` |
| Traces, sources, recorder | `test_trace_ingest`, `test_trace_receipts`, `test_source_review`, `test_sqlite_trace_recorder` |
| Controllers, automations, gates | `test_chip_tool_session`, `test_automations`, `test_gate_rules`, `test_hub_demo` |
| Features, Nordic | `test_interfaces`, `test_nrf_client`, `test_nrf_link` |
| Hold, LLM | `test_hold_contracts`, `test_hold_service`, `test_llm_prefix_cache`, `test_llm_supervisor`, `test_llm_bench` |
| Assembly, pages, tools | `test_live_assembly`, `test_dashboard`, `test_smoke_faults`, `test_pi_tools`, `test_deploy_files` |
| Labels, export | `test_train_labels`, `test_feature_export` |

They use mock devices, local HTTP servers, child processes and temporary databases; no Matter device, model download
or LLM is started. Where sockets on localhost are not allowed, the HTTP tests fail; on Windows the tests that need a
POSIX pseudo-terminal are skipped. The model and Nordic tests live in `model/tests/` and `firmware/nrf54lm20_dk/tests/`.
