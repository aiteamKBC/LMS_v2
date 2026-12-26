"""Keep ``config.blob_storage`` a single patch point.

``blob_storage.py`` is a compatibility facade: its code moved into the modules of
``config/object_storage/`` and is re-exported from it. Tests still replace attributes on
``config.blob_storage`` with ``mock.patch`` (``s3_client``, ``s3_enabled``, ``s3_bucket``,
``SINGLE_PUT_MAX_BYTES``, ``MULTIPART_PART_BYTES``...). Before the split there was one
binding; after it, the moved code looks names up in its own module.

``forward_attribute_writes`` makes a write to ``blob_storage.<name>`` also land on every
loaded ``config.object_storage`` module that holds the *same object* under that name, and a
restore puts the original back in the same places. Modules elsewhere that imported the same
objects keep their own bindings, as they did before.
Same mechanism as ``coach_api/ai_feedback/facade_forwarding.py``.
"""
import re
import sys
import types

_STORAGE_MODULE = re.compile(r"^config\.object_storage\.[a-z0-9_]+$")
_MISSING = object()


def _storage_modules():
    return [
        module
        for name, module in list(sys.modules.items())
        if module is not None and _STORAGE_MODULE.match(name)
    ]


class _ForwardingModule(types.ModuleType):
    def __setattr__(self, name, value):
        current = self.__dict__.get(name, _MISSING)
        if current is not _MISSING and not name.startswith("__"):
            for module in _storage_modules():
                if module.__dict__.get(name, _MISSING) is current:
                    module.__dict__[name] = value
        super().__setattr__(name, value)


def forward_attribute_writes(module_name):
    sys.modules[module_name].__class__ = _ForwardingModule
