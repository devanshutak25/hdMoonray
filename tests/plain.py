# Shared by tests/test_*.py: loads modules of the extension in plain Python, without Blender.
import importlib
import sys
import types
from pathlib import Path


# The extension's folder: the first argument (tests/run.py gives one), or the working tree.
ADDON_PARENT = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / 'dcc/blender'


def load(*names, addon_parent=ADDON_PARENT):
    package = types.ModuleType('moonray_hydra')  # a stand-in: its real __init__.py registers with Blender
    package.__path__ = [str(Path(addon_parent) / 'moonray_hydra')]
    sys.modules['moonray_hydra'] = package
    return [importlib.import_module(f'moonray_hydra.{name}') for name in names]


class Block(types.SimpleNamespace):
    """A stand-in for a Blender ID, compared by identity."""
    __eq__, __hash__ = object.__eq__, object.__hash__

    def __init__(self, name, address, id_type='OBJECT', **kw):
        super().__init__(name=name, as_pointer=lambda: address, id_type=id_type, **kw)
