"""Software pipeline registry.

Usage — registering a new software:

    from .registry import register
    from .base import BaseSynthPipeline

    @register("mysoftware")
    class MyPipeline(BaseSynthPipeline):
        def run(self): ...

Dispatching from pipeline.run_pipeline():

    from .software.registry import dispatch
    return dispatch(software, task_id=..., task_instruction=..., output_dir=..., **kwargs)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .base import BaseSynthPipeline
    from .base import PipelineResult

_REGISTRY: dict[str, type["BaseSynthPipeline"]] = {}


def register(software: str):
    """Class decorator that registers a pipeline class for a software name."""
    def decorator(cls: type["BaseSynthPipeline"]) -> type["BaseSynthPipeline"]:
        _REGISTRY[software] = cls
        return cls
    return decorator


def registered_software() -> list[str]:
    """Return sorted list of registered software names."""
    return sorted(_REGISTRY)


def dispatch_instance(software: str, **kwargs) -> "BaseSynthPipeline":
    """Instantiate the registered pipeline for *software* (without running it)."""
    _ensure_builtins_loaded()
    if software not in _REGISTRY:
        raise ValueError(
            f"Unknown software: {software!r}. "
            f"Registered: {registered_software()}"
        )
    return _REGISTRY[software](**kwargs)


def _ensure_builtins_loaded() -> None:
    """Import built-in pipeline modules so their @register decorators fire."""
    if "smplayer" not in _REGISTRY:
        from . import smplayer  # noqa: F401
    if "libreoffice" not in _REGISTRY:
        from . import libreoffice  # noqa: F401
    if "vscode" not in _REGISTRY:
        from . import vscode       # noqa: F401
    if "vlc" not in _REGISTRY:
        from . import vlc          # noqa: F401
    if "gimp" not in _REGISTRY:
        from . import gimp         # noqa: F401
    if "thunderbird" not in _REGISTRY:
        from . import thunderbird  # noqa: F401
    if "drawio" not in _REGISTRY:
        from . import drawio       # noqa: F401
    if "chrome" not in _REGISTRY:
        from . import chrome       # noqa: F401
    if "krita" not in _REGISTRY:
        from . import krita        # noqa: F401
    if "jupyterlab" not in _REGISTRY:
        from . import jupyterlab   # noqa: F401
