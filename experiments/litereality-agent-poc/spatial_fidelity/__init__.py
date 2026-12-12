"""Deterministic, provider-independent Room Twin spatial fidelity checks."""

from .core import (
    BaselineError,
    Policy,
    compare,
    from_room_layout,
    from_roomplan,
    load_baseline,
    normalize_transform,
    save_baseline,
)

__all__ = ["BaselineError", "Policy", "compare", "from_room_layout", "from_roomplan", "load_baseline", "normalize_transform", "save_baseline"]
