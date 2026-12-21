import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SOURCE = ROOT / "scripts" / "tv-ssa.py"


def load():
    found = sys.modules.get("tv_ssa")
    if found is not None:
        return found
    spec = importlib.util.spec_from_file_location("tv_ssa", SOURCE)
    module = importlib.util.module_from_spec(spec)
    sys.modules["tv_ssa"] = module
    spec.loader.exec_module(module)
    return module


tv = load()
