"""GhostXPS scientific interface. Heavy dependencies load on first use."""

__version__ = "0.1.0"
API_VERSION = "1.0"


def __getattr__(name):
    from importlib import import_module

    modules = {
        "Spectrum": "model",
        "XPSError": "model",
        "fit": "fitting",
        "baseline": "fitting",
        "read": "readers",
        "analyze": "api",
        "lookup": "reference",
        "survey": "quantification",
        "quantify": "quantification",
        "Analysis": "api",
    }
    if name not in modules:
        raise AttributeError(name)
    return getattr(import_module("." + modules[name], __name__), name)
