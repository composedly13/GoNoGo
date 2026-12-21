# Architecture overview

This is the conceptual boundary view. The implemented code is described in [src](../../src/README.md) and [rpi5](../../rpi5/README.md). The rule and safety gates decide the pause of A and the Nordic inference is recorded as supporting evidence; this diagram must not be read as a model directly controlling Matter commands. Results on the hardware are in [experiments/registry.csv](../../experiments/registry.csv).

Go/No-Go sits between observed Matter Interactions and the home-side Coordinator.

```text
Controller A / Fabric A ----+
Controller B / Fabric B ----+--> Matter Device
LOCAL input ----------------+       |
                                   v
                           Standard processing
                                   |
                                   v
                         Interaction Trace
                    Source + Command + State + Timing
                                   |
                                   v
                     Rule / Tiny AI assessment
                          p_repeat + confidence
                            /       |       \
                          Go     No-Go     Hold
                          |         |         |
                          |         |         v
                          |         |   Structured context
                          |         |   + allowed choices
                          |         |         |
                          |         |   Local Small LLM
                          +---------+---------+
                                    |
                               Safety Gate
                                    |
                              Coordinator
                                    |
                     linked pause and/or notification
```

The current Matter Command always follows standard processing. A No-Go result concerns only whether a linked automation may generate its next Command.

## Scenario identity

- A: `occupancy=true AND ambient_dark=true`; when the light is OFF, request ON.
- B: `sleep_mode=true`; when the light is ON, request OFF.
- LOCAL: physical-button OFF.

Each automation is individually valid. The interaction risk emerges across Controllers/Fabrics.
