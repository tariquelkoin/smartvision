from __future__ import annotations

from .base import AnalyticsModule

_REGISTRY: dict[str, type[AnalyticsModule]] = {}


def register(cls: type[AnalyticsModule]) -> type[AnalyticsModule]:
    if cls.name in _REGISTRY:
        raise ValueError(f"module {cls.name!r} registered twice")
    _REGISTRY[cls.name] = cls
    return cls


def get_module(name: str) -> type[AnalyticsModule]:
    _load_builtin()
    try:
        return _REGISTRY[name]
    except KeyError:
        raise KeyError(f"unknown module {name!r}; available: {sorted(_REGISTRY)}") from None


def available_modules() -> dict[str, type[AnalyticsModule]]:
    _load_builtin()
    return dict(_REGISTRY)


def _load_builtin() -> None:
    # importing a module file registers it
    from . import activity  # noqa: F401
