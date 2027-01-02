"""Offline synthetic refresh benchmark. Run in a fresh Python process per sample."""
import hashlib
import json
import sys
import time
import tracemalloc
from unittest.mock import Mock, patch

import api_data_index as api
from test_pedestrian_index import row


def benchmark(size):
    def source(path, params, deadline):
        if not path:
            return {'fields': [{'name': key} for key in row(1)],
                    'editingInfo': {'dataLastEditDate': 1}}
        if 'returnCountOnly' in params:
            return {'count': size}
        first = max(1, int(params['where'].split()[-1]) + 1)
        stop = min(size + 1, first + params['resultRecordCount'])
        return {'features': [{'attributes': row(i)} for i in range(first, stop)],
                'exceededTransferLimit': stop <= size}

    digest = hashlib.sha256()
    stored = 0

    def consume(client, actions, **kwargs):
        nonlocal stored
        for action in actions:
            stored += 1
            digest.update(json.dumps(action, sort_keys=True).encode())
        return stored, 0

    client = Mock()
    client.indices.refresh.return_value = {'_shards': {'failed': 0}}
    client.count.side_effect = lambda **kwargs: {'count': stored, '_shards': {'failed': 0}}
    with (patch.object(api, '_get_json', source), patch.object(api, 'es', client),
          patch.object(api.helpers, 'bulk', consume), patch.object(api, '_last_refresh', None)):
        tracemalloc.start()
        start = time.perf_counter()
        if not api.index_api_data() or stored != size:
            raise RuntimeError('incomplete refresh')
        elapsed = time.perf_counter() - start
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    print(size, round(peak / 2**20, 2), 'MiB', round(elapsed, 2), 's', digest.hexdigest())


if __name__ == '__main__':
    benchmark(int(sys.argv[1]))
