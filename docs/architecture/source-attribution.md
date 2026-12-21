# Source Attribution

## Target

Identify an authenticated Matter Controller at this level:

```text
Fabric context + authenticated CASE Peer Node ID
```

Required source classes are `CASE`, `LOCAL`, and `GROUP`.

## Limits

- A Controller identity does not reveal which internal Routine emitted a Command.
- An A-to-automation mapping is valid only when the experiment owns the automation engine or the A process and Controller are configured one-to-one.
- Groupcast has different attribution properties and must not be treated as CASE-unicast.
- Fake or inferred Source labels are not acceptable for the demonstration.

## First Kill Test

Send `A -> B -> A` repeatedly for 30 rounds and verify the device-side log.

Acceptance criteria:

- zero source misclassifications;
- zero missing records;
- CASE-unicast and Groupcast are distinguishable;
- LOCAL interactions are independently recorded.

If the high-level ESP-Matter callback does not expose the needed metadata, investigate a lower connectedhomeip hook. If the target remains unavailable, reduce or revisit the source-aware architecture rather than manufacturing labels.
