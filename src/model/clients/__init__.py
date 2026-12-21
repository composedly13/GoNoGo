"""nRF54 inference client over the agreed USB virtual serial link."""

from .frame import (
    Engine,
    Frame,
    FrameDecoder,
    FrameType,
    ModelSelect,
    crc16_ccitt_false,
    encode_frame,
)
from .nrf import (
    AiSource,
    FallbackEstimator,
    InferenceResult,
    NrfInferenceClient,
    Transport,
    fallback_result,
)

__all__ = (
    "AiSource",
    "Engine",
    "FallbackEstimator",
    "Frame",
    "FrameDecoder",
    "FrameType",
    "InferenceResult",
    "ModelSelect",
    "NrfInferenceClient",
    "Transport",
    "crc16_ccitt_false",
    "encode_frame",
    "fallback_result",
)
