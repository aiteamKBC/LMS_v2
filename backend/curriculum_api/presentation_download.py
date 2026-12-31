"""Bounded parallel reads of a single verified presentation object version."""
from concurrent.futures import ThreadPoolExecutor
from collections import deque
from azure.core.exceptions import ServiceRequestError, ServiceResponseError
from urllib3.exceptions import SSLError, ProtocolError, ReadTimeoutError

CHUNK_BYTES = 4 * 1024 * 1024
WORKERS = 8
TRANSPORT_ERRORS = (ServiceRequestError, ServiceResponseError, SSLError, ProtocolError, ReadTimeoutError, ConnectionError, TimeoutError)


def download(client, target):
    properties = client.get_blob_properties()
    size, etag = properties.size, properties.etag
    if not etag or not isinstance(size, int) or size <= 0:
        raise ValueError('Presentation file version is unavailable')

    def part(offset):
        length = min(CHUNK_BYTES, size-offset)
        for attempt in range(2):
            stream = None
            try:
                stream = client.download_blob(offset=offset, length=length)
                # Some blob readers expose bytes without response metadata.
                # The client-level version/size check after all reads remains
                # mandatory, including for these readers.
                response_properties = getattr(stream, 'properties', None)
                if response_properties is not None and response_properties.etag != etag:
                    raise ValueError('Presentation changed during download')
                data = stream.readall()
                if len(data) != length:
                    raise ValueError('Incomplete presentation download')
                return data
            except TRANSPORT_ERRORS:
                if attempt:
                    raise
            finally:
                close = getattr(stream, 'close', None)
                if close:
                    close()

    # Keep at most eight ranges in memory and refill as ordered reads finish.
    # A slow final range must not hold the next whole batch off the network.
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        offsets = iter(range(0, size, CHUNK_BYTES))
        pending = deque(pool.submit(part, offset) for _, offset in zip(range(WORKERS), offsets))
        while pending:
            target.write(pending.popleft().result())
            offset = next(offsets, None)
            if offset is not None:
                pending.append(pool.submit(part, offset))
    current = client.get_blob_properties()
    if current.etag != etag or current.size != size:
        raise ValueError('Presentation changed during download')
