"""Compatibility exports for the former Barrier manager module.

The implementation now lives in app.infrastructure.input_engines.barrier.
Keep this module temporarily so older internal imports do not break.
"""

from app.infrastructure.input_engines.barrier.manager import (
    BARRIER_PORT,
    BarrierError,
    BarrierManager,
    build_server_config,
    normalize_screen_name,
    screen_name_for_token,
)

__all__ = [
    "BARRIER_PORT",
    "BarrierError",
    "BarrierManager",
    "build_server_config",
    "normalize_screen_name",
    "screen_name_for_token",
]
