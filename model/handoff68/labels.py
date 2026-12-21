"""Versioned, explicitly provisional labels for the 68-feature experiment."""
from .features import scope


LEGACY_POLICY = dict(
    name='handoff15-review-draft-v1', provisional=True, horizon_ms=15000,
    positive='two consecutive opposed-source/opposed-direction CASE state changes after anchor',
    anchor='changing CASE initializes comparator; no events before anchor borrowed',
    local_group='reset comparator and run',
    noop='skip, retain last changing CASE comparator',
    same_source_change='reset run, replace comparator',
    censor='end/pause/UNKNOWN/sequence gap/scope change; proven earlier positive retained',
    negative='only fully observed, uninterrupted horizon')

POLICY = dict(
    name='handoff15-n5-review-comment-v2', provisional=True, horizon_ms=15000,
    positive='at least two consecutive successful CASE state changes whose source and direction oppose the preceding CASE command',
    anchor='current CASE initializes comparator even if state did not change; LOCAL starts without comparator; no past events borrowed',
    local_group='future LOCAL/GROUP censors sample as null unless positive was already proven; GROUP anchor is null',
    noop='update comparator, do not increment run',
    same_source_change='update comparator and reset run; other non-opposed state changes also reset run',
    censor='end/pause/UNKNOWN/sequence gap/scope change; proven earlier positive retained',
    negative='only fully observed, uninterrupted horizon without repeat or LOCAL/GROUP boundary')


def _answer(value, reason):
    return dict(value=value, reason=reason)


def _label_at_v1(ep, index):
    """Compatibility path for the preserved, older synthetic experiment."""
    events = ep['events']
    anchor = events[index]
    end = anchor['mono_ms'] + 15000
    pause = ep['intervention_ms']
    until = ep['observed_until_ms']
    if pause is not None and pause <= anchor['mono_ms']:
        return _answer(None, 'intervention_at_or_before_anchor')
    if anchor['source_class'] not in ('CASE', 'LOCAL', 'GROUP'):
        return _answer(None, 'unknown_anchor')
    previous = anchor if anchor['source_class'] == 'CASE' and anchor['pre_state'] != anchor['post_state'] else None
    run = 0
    last = anchor
    for event in events[index + 1:]:
        if (scope(event) != scope(anchor) or event['seq'] != last['seq'] + 1 or
                event['mono_ms'] < last['mono_ms']):
            return _answer(None, 'missing_or_unusable_future')
        if event['mono_ms'] > end:
            break
        if event['mono_ms'] > until or (pause is not None and event['mono_ms'] >= pause):
            break
        last = event
        if event['source_class'] in ('LOCAL', 'GROUP'):
            previous = None
            run = 0
            continue
        if event['source_class'] not in ('CASE', 'LOCAL', 'GROUP'):
            return _answer(None, 'missing_or_unusable_future')
        if event['pre_state'] == event['post_state']:
            continue
        opposed = (previous is not None and
                   event['source_token'] != previous['source_token'] and
                   event['post_state'] != previous['post_state'])
        run = run + 1 if opposed else 0
        previous = event
        if run >= 2:
            return _answer(1, 'two_opposed_changes_observed')
    if pause is not None and pause <= end:
        return _answer(None, 'intervened_future')
    if until < end:
        return _answer(None, 'short_future')
    return _answer(0, 'fully_observed_without_repeat')


def label_at(ep, index, policy=POLICY):
    """Label a future 15s outcome, not an online decision or model feature."""
    if policy == LEGACY_POLICY:
        return _label_at_v1(ep, index)
    if policy != POLICY:
        raise ValueError('unsupported label policy')

    events = ep['events']
    anchor = events[index]
    end = anchor['mono_ms'] + policy['horizon_ms']
    pause = ep['intervention_ms']
    until = ep['observed_until_ms']

    if pause is not None and pause <= anchor['mono_ms']:
        return _answer(None, 'intervention_at_or_before_anchor')
    if anchor['source_class'] not in ('CASE', 'LOCAL', 'GROUP'):
        return _answer(None, 'unknown_anchor')
    if anchor['source_class'] == 'GROUP':
        return _answer(None, 'group_anchor_not_controller_aware')

    previous = anchor if anchor['source_class'] == 'CASE' else None
    run = 0
    last = anchor
    for event in events[index + 1:]:
        # A sequence gap before the next known event could hide an interaction
        # inside the label horizon, even when that next event is after it.
        if (scope(event) != scope(anchor) or event['seq'] != last['seq'] + 1 or
                event['mono_ms'] < last['mono_ms']):
            return _answer(None, 'missing_or_unusable_future')
        if event['mono_ms'] > end:
            break
        if event['mono_ms'] > until or (pause is not None and event['mono_ms'] >= pause):
            break
        if event['source_class'] not in ('CASE', 'LOCAL', 'GROUP'):
            return _answer(None, 'missing_or_unusable_future')
        last = event
        if event['source_class'] in ('LOCAL', 'GROUP'):
            # User/group action changes the process being measured. If the
            # repeat was not already established, this sample is censored.
            return _answer(None, 'local_group_boundary')

        if event['pre_state'] == event['post_state']:
            # The command becomes the immediate CASE comparator, but does not
            # add a state change to the repetition count.
            previous = event
            continue

        opposed = (previous is not None and
                   event['source_token'] != previous['source_token'] and
                   event['post_state'] != previous['post_state'])
        run = run + 1 if opposed else 0
        previous = event
        if run >= 2:
            return _answer(1, 'two_opposed_changes_observed')

    if pause is not None and pause <= end:
        return _answer(None, 'intervened_future')
    if until < end:
        return _answer(None, 'short_future')
    return _answer(0, 'fully_observed_without_repeat')
