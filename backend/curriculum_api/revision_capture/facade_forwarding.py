"""Keep ``curriculum_api.versioning`` a single patch point after code moves out of it.

``versioning.py`` is a compatibility facade: names that moved into
``curriculum_api/revision_capture/{domain,application,infrastructure,api}/`` are
re-exported from it. Tests still replace attributes on ``curriculum_api.versioning``
with ``mock.patch`` (``history_available``, ``metadata_columns_available``,
``qualified``, ``trim_superseded``, ``audit_context``...). Before the split there was
one binding; after it, the moved code looks names up in its own module.

``forward_attribute_writes`` makes a write to ``versioning.<name>`` also land on
every loaded layer module of the given contexts that holds the *same object*
under that name, and a restore puts the original back in the same places.
Behaviour is therefore identical to the single-module layout. Same mechanism as
the ``views_compat`` modules in audit_api, engagement_api and quiz_api.
"""
import re
import sys
import types

_LAYER_MODULE = re.compile(r"^curriculum_api\.[a-z_]+\.(domain|application|infrastructure|api)\.[a-z_]+$")
_MISSING = object()


def _layer_modules(contexts):
    return [
        module
        for name, module in list(sys.modules.items())
        if module is not None
        and _LAYER_MODULE.match(name)
        and (contexts is None or name.split(".")[1] in contexts)
    ]


class _ForwardingModule(types.ModuleType):
    _contexts = None

    def __setattr__(self, name, value):
        current = self.__dict__.get(name, _MISSING)
        if current is not _MISSING and not name.startswith("__"):
            for module in _layer_modules(type(self)._contexts):
                if module.__dict__.get(name, _MISSING) is current:
                    module.__dict__[name] = value
        super().__setattr__(name, value)


def forward_attribute_writes(module_name, contexts=None):
    cls = _ForwardingModule
    if contexts is not None:
        cls = type("_ForwardingModule", (_ForwardingModule,), {"_contexts": frozenset(contexts)})
    sys.modules[module_name].__class__ = cls
