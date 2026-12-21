-- Proposed Pi-side normalized contract, not an installed or populated database.
-- Interaction wire fields remain governed by the baseline and ESP handoff PR.
PRAGMA foreign_keys = ON;

CREATE TABLE raw_receipts (
    receipt_id TEXT PRIMARY KEY,
    received_at_utc TEXT NOT NULL,
    transport TEXT NOT NULL CHECK (transport IN ('mqtt', 'usb', 'mock')),
    payload BLOB NOT NULL
);

CREATE TABLE interaction_traces (
    interaction_id TEXT PRIMARY KEY,
    first_receipt_id TEXT NOT NULL UNIQUE REFERENCES raw_receipts(receipt_id),
    device_id TEXT NOT NULL,
    boot_id TEXT NOT NULL,
    seq INTEGER NOT NULL CHECK (seq > 0),
    timestamp_utc TEXT NOT NULL,
    mono_ms INTEGER NOT NULL CHECK (mono_ms >= 0),
    time_synced INTEGER NOT NULL CHECK (time_synced IN (0, 1)),
    source_class TEXT NOT NULL CHECK (source_class IN ('CASE', 'LOCAL', 'GROUP')),
    source_token TEXT NOT NULL CHECK (length(source_token) > 0),
    fabric_context TEXT,
    case_peer_node_id TEXT,
    group_id TEXT,
    auth_mode TEXT NOT NULL,
    command_kind TEXT NOT NULL CHECK (command_kind IN ('ON', 'OFF', 'TOGGLE')),
    resolved_target TEXT NOT NULL,
    pre_state INTEGER NOT NULL CHECK (pre_state IN (0, 1)),
    post_state INTEGER NOT NULL CHECK (post_state IN (0, 1)),
    result TEXT NOT NULL,
    delta_t_s REAL NOT NULL CHECK (delta_t_s >= 0),
    UNIQUE (device_id, boot_id, seq),
    CHECK (auth_mode = source_class),
    CHECK (
        (source_class = 'CASE' AND fabric_context IS NOT NULL
            AND case_peer_node_id IS NOT NULL AND group_id IS NULL)
        OR (source_class = 'LOCAL' AND fabric_context IS NULL
            AND case_peer_node_id IS NULL AND group_id IS NULL)
        OR (source_class = 'GROUP' AND fabric_context IS NOT NULL
            AND case_peer_node_id IS NULL AND group_id IS NOT NULL)
    )
);

CREATE TABLE receipt_assessments (
    receipt_id TEXT PRIMARY KEY REFERENCES raw_receipts(receipt_id),
    interaction_id TEXT REFERENCES interaction_traces(interaction_id),
    validity TEXT NOT NULL CHECK (validity IN ('valid', 'invalid')),
    sequence_status TEXT,
    unresolved_gap_count INTEGER CHECK (unresolved_gap_count >= 0),
    rejection_code TEXT,
    source_evidence TEXT NOT NULL DEFAULT 'device_claim_only'
        CHECK (source_evidence = 'device_claim_only'),
    CHECK (
        (validity = 'valid' AND interaction_id IS NOT NULL AND rejection_code IS NULL)
        OR (validity = 'invalid' AND interaction_id IS NULL AND rejection_code IS NOT NULL)
    )
);

-- A/B here are configured aliases for *our* Controllers, not Routine identity.
-- Rows do not independently prove CASE authentication; P0 evidence is external.
CREATE TABLE source_bindings (
    binding_id TEXT PRIMARY KEY,
    registry_version TEXT NOT NULL,
    fabric_context TEXT NOT NULL,
    case_peer_node_id TEXT NOT NULL,
    controller_alias TEXT NOT NULL CHECK (controller_alias IN ('A', 'B')),
    evidence_status TEXT NOT NULL CHECK (evidence_status IN ('pending', 'p0_verified')),
    UNIQUE (registry_version, fabric_context, case_peer_node_id)
);

CREATE TABLE episodes (
    episode_id TEXT PRIMARY KEY,
    scene_code TEXT CHECK (scene_code IN ('A', 'B', 'C')),
    started_at_utc TEXT NOT NULL,
    ended_at_utc TEXT
);

CREATE TABLE inference_results (
    inference_id TEXT PRIMARY KEY,
    interaction_id TEXT NOT NULL REFERENCES interaction_traces(interaction_id),
    engine TEXT NOT NULL CHECK (engine IN ('nrf_neuton', 'nrf_axon', 'pi_fallback')),
    model_id TEXT NOT NULL,
    p_repeat REAL NOT NULL CHECK (p_repeat BETWEEN 0 AND 1),
    confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    infer_us INTEGER CHECK (infer_us >= 0),
    rtt_ms REAL CHECK (rtt_ms >= 0),
    observed_at_utc TEXT NOT NULL,
    -- nRF model_id = INFO frame u32 as "0x" + 8 uppercase hex digits (e.g. 0x0000F00D).
    -- A Pi fallback names its own estimator and is exempt.
    CHECK (
        engine = 'pi_fallback'
        OR model_id GLOB '0x[0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F]'
    )
);

CREATE TABLE gate_decisions (
    decision_id TEXT PRIMARY KEY,
    trigger_receipt_id TEXT NOT NULL REFERENCES receipt_assessments(receipt_id),
    interaction_id TEXT NOT NULL REFERENCES interaction_traces(interaction_id),
    episode_id TEXT REFERENCES episodes(episode_id),
    inference_id TEXT REFERENCES inference_results(inference_id),
    source_binding_id TEXT REFERENCES source_bindings(binding_id),
    decision_label TEXT NOT NULL CHECK (decision_label IN ('Go', 'No-Go', 'Hold')),
    reason_code TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    decided_at_utc TEXT NOT NULL
);

CREATE TABLE hold_requests (
    request_id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL UNIQUE REFERENCES gate_decisions(decision_id),
    created_mono_s REAL NOT NULL,
    deadline_mono_s REAL NOT NULL CHECK (deadline_mono_s > created_mono_s),
    CHECK (created_mono_s >= 0)
);

CREATE TABLE hold_allowed_actions (
    request_id TEXT NOT NULL REFERENCES hold_requests(request_id),
    action TEXT NOT NULL CHECK (action IN ('ignore', 'wait', 'pause', 'notify')),
    PRIMARY KEY (request_id, action)
);

CREATE TABLE hold_responses (
    response_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES hold_requests(request_id),
    received_mono_s REAL NOT NULL,
    action_text TEXT,
    reason_text TEXT,
    model_id TEXT,
    runtime_version TEXT,
    resolution_status TEXT NOT NULL CHECK (
        resolution_status IN ('accepted', 'timeout', 'invalid', 'stale', 'superseded_by_no_go')
    ),
    applied INTEGER NOT NULL DEFAULT 0 CHECK (applied IN (0, 1))
);

CREATE TABLE automation_actions (
    action_id TEXT PRIMARY KEY,
    decision_id TEXT REFERENCES gate_decisions(decision_id),
    automation_key TEXT NOT NULL CHECK (automation_key = 'A'),
    action_kind TEXT NOT NULL CHECK (action_kind IN ('pause_next_generation', 'release_pause')),
    requested_at_utc TEXT NOT NULL,
    applied_at_utc TEXT,
    status TEXT NOT NULL,
    CHECK (action_kind != 'pause_next_generation' OR decision_id IS NOT NULL)
);

CREATE TABLE operation_markers (
    marker_id TEXT PRIMARY KEY,
    episode_id TEXT REFERENCES episodes(episode_id),
    marker_kind TEXT NOT NULL CHECK (marker_kind IN ('scene_reset', 'manual_a_release')),
    recorded_at_utc TEXT NOT NULL,
    note TEXT
);

-- The exact feature bytes the hub built online for this Interaction (contract
-- section 5). Training export uses these bytes, so training data matches what
-- the Tiny AI saw, including window restarts at scene reset and A release.
-- lookback_first_interaction_id = earliest record that influenced the vector.
CREATE TABLE feature_vectors (
    interaction_id TEXT PRIMARY KEY REFERENCES interaction_traces(interaction_id),
    feature_spec INTEGER NOT NULL CHECK (feature_spec BETWEEN 1 AND 255),
    features BLOB NOT NULL CHECK (length(features) BETWEEN 1 AND 255),
    history_len INTEGER NOT NULL CHECK (history_len >= 1),
    lookback_first_interaction_id TEXT NOT NULL REFERENCES interaction_traces(interaction_id),
    built_at_utc TEXT NOT NULL
);

CREATE INDEX ix_interaction_target_time ON interaction_traces(device_id, resolved_target, mono_ms);
CREATE INDEX ix_receipt_interaction ON receipt_assessments(interaction_id);
CREATE INDEX ix_inference_interaction ON inference_results(interaction_id);
CREATE INDEX ix_decision_episode ON gate_decisions(episode_id, decided_at_utc);
CREATE INDEX ix_response_request ON hold_responses(request_id);
