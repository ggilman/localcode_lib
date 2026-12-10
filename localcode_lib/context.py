# runtime context: the project's EngineAdapter and Brand, registered once by
# the entry script after brand.configure(). Library modules below the seam
# (server, system, setup_ui, ...) reach the adapter through here instead of
# importing project code directly.
from localcode_lib import brand as _brand

_ADAPTER = None


def configure(adapter):
    """Register the project's EngineAdapter instance. Must run after
    brand.configure() and before any module that calls adapter()."""
    global _ADAPTER
    _ADAPTER = adapter


def adapter():
    if _ADAPTER is None:
        raise RuntimeError("localcode_lib context not configured: the entry script "
                           "must call localcode_lib.context.configure(<adapter>)")
    return _ADAPTER


def brand():
    return _brand.get()
