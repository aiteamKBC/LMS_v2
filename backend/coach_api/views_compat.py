"""Keep ``coach_api.views`` a single patch point after code moves out of it.

``views.py`` is a compatibility facade: names that moved into
``coach_api/<context>/{domain,application,infrastructure,api}/`` are re-exported
from it. Tests (and a few callers) still replace attributes on
``coach_api.views`` with ``mock.patch``. Before the split there was one binding;
after it, the moved code looks names up in its own module.

``forward_attribute_writes`` makes a write to ``views.<name>`` also land on every
loaded layer module that holds the *same object* under that name, and a restore
puts the original back in the same places. Behaviour is therefore identical to
the single-module layout. Modules holding a different object under the same
name (their own ``logger``, say) are left alone.
"""
import re
import sys
import types

from ._moved_modules import MOVED, MOVED_SPLITS

_LAYER_MODULE = re.compile(r"^coach_api\.[a-z_]+\.(domain|application|infrastructure|api)\.[a-z_]+$")
_MISSING = object()
# Whole root modules that moved into a context keep their own bindings, as they did at the root;
# so do the layer modules later carved out of them.
_WHOLE_MODULES = frozenset(MOVED.values()) | MOVED_SPLITS


def _layer_modules():
    return [
        module
        for name, module in list(sys.modules.items())
        if module is not None and _LAYER_MODULE.match(name) and name not in _WHOLE_MODULES
    ]


class _ForwardingModule(types.ModuleType):
    def __setattr__(self, name, value):
        current = self.__dict__.get(name, _MISSING)
        if current is not _MISSING and not name.startswith("__"):
            for module in _layer_modules():
                if module.__dict__.get(name, _MISSING) is current:
                    module.__dict__[name] = value
        super().__setattr__(name, value)


def forward_attribute_writes(module_name):
    sys.modules[module_name].__class__ = _ForwardingModule
