"""Small value types the S3 clients return or read: Azure-shaped blob properties, content
settings and upload arguments, and readers over iterables, byte strings and limited
streams.
"""
from __future__ import annotations

import io
from azure.storage.blob import ContentSettings


class _Props:
    """Attribute object that also supports dict-style reads, like the SDK models.

    Not a dict subclass: fields such as ``copy`` must not resolve to dict methods.
    """

    def __init__(self, **fields):
        self.__dict__.update(fields)

    def __getitem__(self, name):
        try:
            return getattr(self, name)
        except AttributeError:
            raise KeyError(name) from None

    def __setitem__(self, name, value):
        setattr(self, name, value)

    def __contains__(self, name):
        return name in self.__dict__

    def get(self, name, default=None):
        return getattr(self, name, default)

    def keys(self):
        return self.__dict__.keys()

    def __repr__(self):
        return f'{type(self).__name__}({self.__dict__!r})'


def _content_settings_from(response) -> ContentSettings:
    return ContentSettings(
        content_type=response.get('ContentType'),
        content_encoding=response.get('ContentEncoding'),
        content_language=response.get('ContentLanguage'),
        content_disposition=response.get('ContentDisposition'),
        cache_control=response.get('CacheControl'),
    )


def _blob_properties(container, blob_name, response, *, size=None) -> _Props:
    last_modified = response.get('LastModified')
    return _Props(
        name=blob_name,
        container=container,
        size=int(response.get('ContentLength') or 0) if size is None else size,
        etag=response.get('ETag'),
        last_modified=last_modified,
        creation_time=last_modified,
        content_settings=_content_settings_from(response),
        metadata=dict(response.get('Metadata') or {}),
        blob_type='BlockBlob',
        copy=_Props(status='success', id=None, progress=None, source=None),
    )


def _put_args(content_settings=None, metadata=None) -> dict:
    args = {'ContentType': 'application/octet-stream'}
    if content_settings is not None:
        for attribute, name in (('content_type', 'ContentType'), ('content_encoding', 'ContentEncoding'),
                                ('content_language', 'ContentLanguage'),
                                ('content_disposition', 'ContentDisposition'),
                                ('cache_control', 'CacheControl')):
            value = getattr(content_settings, attribute, None)
            if value:
                args[name] = value
    if metadata:
        args['Metadata'] = {str(k): str(v) for k, v in metadata.items()}
    return args


class _IterReader(io.RawIOBase):
    """File-like reader over an iterable of bytes (e.g. Django's ``.chunks()``)."""

    def __init__(self, iterable):
        self._iterator = iter(iterable)
        self._buffer = b''

    def readable(self):
        return True

    def readinto(self, target):
        while not self._buffer:
            try:
                chunk = next(self._iterator)
            except StopIteration:
                return 0
            self._buffer = chunk.encode('utf-8') if isinstance(chunk, str) else bytes(chunk)
        size = min(len(target), len(self._buffer))
        target[:size] = self._buffer[:size]
        self._buffer = self._buffer[size:]
        return size


class _LimitedReader(io.RawIOBase):
    def __init__(self, stream, limit):
        self._stream = stream
        self._remaining = int(limit)

    def readable(self):
        return True

    def readinto(self, target):
        if self._remaining <= 0:
            return 0
        data = self._stream.read(min(len(target), self._remaining))
        if not data:
            return 0
        target[:len(data)] = data
        self._remaining -= len(data)
        return len(data)


def _as_reader(data, length=None, encoding='UTF-8'):
    if isinstance(data, str):
        data = data.encode(encoding)
    if isinstance(data, (bytes, bytearray, memoryview)):
        reader = io.BytesIO(bytes(data))
    elif hasattr(data, 'read'):
        reader = data
    elif hasattr(data, '__iter__'):
        reader = _IterReader(data)
    else:
        raise TypeError(f'Unsupported upload data type: {type(data).__name__}')
    return _LimitedReader(reader, length) if length is not None else reader


def _read_exactly(reader, size) -> bytes:
    parts, remaining = [], size
    while remaining > 0:
        chunk = reader.read(remaining)
        if not chunk:
            break
        if isinstance(chunk, str):
            chunk = chunk.encode('utf-8')
        parts.append(chunk)
        remaining -= len(chunk)
    return b''.join(parts)
