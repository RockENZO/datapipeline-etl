"""A capped, failed or changing pedestrian source must never look like a full refresh."""
import unittest
from unittest.mock import Mock, patch

import api_data_index as pedestrians


def row(object_id, **values):
    return {'ObjectId': object_id, 'Location_code': 'A004', 'Location_Name': 'Park Street',
            'Date': 1751634000000, 'TotalCount': 3234, 'Hour': 13, 'Day': 'Friday', 'DayNo': 5,
            'Week': 2025.27, 'LastWeek': 4241, 'Previous4DayTimeAvg': 3906, 'LastYear': 3242,
            'Previous52DayTimeAvg': 3735, **values}


class Source:
    """Answers like the ArcGIS layer, including its silent cap on rows per response."""

    def __init__(self, rows, cap=2, edits=(1,)):
        self.rows, self.cap, self.edits = rows, cap, list(edits)
        self.count, self.queries, self.timeouts = len(rows), [], []
        self.fields = [{'name': name} for name in row(1)]

    def get(self, url, params, timeout):
        self.timeouts.append(timeout)
        response = Mock()
        response.json.return_value = self.answer(url, params)
        return response

    def answer(self, url, params):
        if not url.endswith('/query'):
            edited = self.edits.pop(0) if len(self.edits) > 1 else self.edits[0]
            return {'fields': self.fields, 'editingInfo': {'dataLastEditDate': edited}}
        if 'returnCountOnly' in params:
            return {'count': self.count}
        self.queries.append(params['where'])
        after = int(params['where'].removeprefix('ObjectId > '))
        rows = [r for r in self.rows if r['ObjectId'] > after]
        page = {'features': [{'attributes': r} for r in rows[:self.cap]]}
        return {**page, 'exceededTransferLimit': True} if len(rows) > self.cap else page


class PedestrianIndexTests(unittest.TestCase):
    def setUp(self):
        pedestrians._last_refresh = None
        self.addCleanup(setattr, pedestrians, '_last_refresh', None)

        self.index = set()  # document IDs held by the stand-in Elasticsearch

    def run_index(self, source):
        written = []

        def bulk(_, actions, **kwargs):
            written.extend(actions)
            self.index.update(action['_id'] for action in written)
            return len(written), 0

        with (patch.object(pedestrians.requests, 'get', side_effect=source.get),
              patch.object(pedestrians.helpers, 'bulk', side_effect=bulk),
              patch.object(pedestrians, 'es') as client):
            client.indices.refresh.return_value = {'_shards': {'failed': 0}}
            client.count.side_effect = lambda **_: {'count': len(self.index), '_shards': {'failed': 0}}
            result = pedestrians.index_api_data()
        return result, written

    def test_indexes_every_row_past_the_response_cap(self):
        source = Source([row(i) for i in (1, 2, 5, 6, 9)])
        result, actions = self.run_index(source)
        self.assertTrue(result)
        self.assertEqual([a['_id'] for a in actions], [1, 2, 5, 6, 9])
        self.assertEqual(source.queries, ['ObjectId > -1', 'ObjectId > 2', 'ObjectId > 6'])
        self.assertTrue(all(0 < t <= 60 for t in source.timeouts))

    def test_document_fields(self):
        _, [action] = self.run_index(Source([row(7, LastYear=None)]))
        self.assertEqual(action, {'_index': 'pedestrian_counts', '_id': 7, '_source': {
            'location_code': 'A004', 'location_name': 'Park Street', 'date': '2025-07-04T13:00:00',
            'total_count': 3234, 'hour': 13, 'day': 'Friday', 'day_no': 5, 'week': 2025.27,
            'last_week': 4241, 'previous_4_day_time_avg': 3906, 'last_year': None,
            'previous_52_day_time_avg': 3735}})

    def test_incomplete_or_untrustworthy_source_writes_nothing(self):
        rows = [row(1), row(2), row(3)]
        short = Source(rows)
        short.count = 4
        long = Source(rows)
        long.count = 2
        empty = Source([])
        renamed = Source(rows)
        renamed.fields = renamed.fields[:-1]
        cases = {
            'fewer rows than counted': short,
            'more rows than counted': long,
            'empty source': empty,
            'renamed field': renamed,
            'edited while reading': Source(rows, edits=(1, 2)),
            'repeated object ID': Source([row(1), row(1)]),
            'row without a requested field': Source([row(1), {'ObjectId': 2, 'TotalCount': 5}]),
            'unreadable date': Source([row(1), row(2, Date='yesterday')]),
        }
        for name, source in cases.items():
            with self.subTest(name), self.assertLogs(pedestrians.logger, 'ERROR'):
                self.assertEqual(self.run_index(source), (False, []))

    def test_error_payload_with_http_200_and_timeouts_write_nothing(self):
        broken = Source([row(1)])
        broken.answer = lambda url, params: {'error': {'code': 400}}
        late = Source([row(1)])
        late.get = Mock(side_effect=pedestrians.requests.Timeout('slow'))
        for source in (broken, late):
            with self.assertLogs(pedestrians.logger, 'ERROR'):
                self.assertEqual(self.run_index(source), (False, []))

    def test_last_response_after_the_deadline_writes_nothing(self):
        source, clock = Source([row(1)]), Mock(return_value=0)
        answer, layer_reads = source.answer, []

        def slow_final_answer(url, params):
            if not url.endswith('/query'):
                layer_reads.append(url)
                if len(layer_reads) == 2:  # the closing edit-time check starts in time, ends late
                    clock.return_value = pedestrians.REFRESH_BUDGET_SECONDS + 1
            return answer(url, params)

        source.answer = slow_final_answer
        with patch.object(pedestrians.time, 'monotonic', clock), self.assertLogs(pedestrians.logger, 'ERROR'):
            self.assertEqual(self.run_index(source), (False, []))
        self.assertEqual(len(layer_reads), 2)

    def test_unchanged_source_is_not_downloaded_again(self):
        source = Source([row(1), row(2), row(3)])
        self.run_index(source)
        source.queries.clear()
        self.assertEqual(self.run_index(source), (True, []))
        self.assertEqual(source.queries, [])

    def test_lost_index_or_new_edit_is_indexed_again(self):
        source = Source([row(1), row(2)])
        self.run_index(source)
        self.index.clear()
        self.assertEqual(len(self.run_index(source)[1]), 2)
        source.edits = [2]
        self.assertEqual(len(self.run_index(source)[1]), 2)

    def test_documents_the_source_removed_do_not_hide_lost_ones(self):
        self.run_index(Source([row(1), row(2), row(3)]))
        shrunk = Source([row(1), row(2)], edits=(2,))
        self.run_index(shrunk)
        self.assertEqual(self.index, {1, 2, 3})
        self.index.remove(1)
        self.run_index(shrunk)
        self.assertEqual(self.index, {1, 2, 3})

    def test_real_bulk_helper_consumes_multiple_chunks(self):
        source = Source([row(i) for i in range(1, 503)], cap=125)
        chunks = []

        def reply(body, **kwargs):
            size = len(body.splitlines()) // 2
            chunks.append(size)
            return {'items': [{'index': {'status': 201}} for _ in range(size)]}

        with (patch.object(pedestrians.requests, 'get', side_effect=source.get),
              patch.object(pedestrians.es, 'bulk', side_effect=reply),
              patch.object(pedestrians.es.indices, 'refresh', return_value={'_shards': {'failed': 0}}),
              patch.object(pedestrians.es, 'count', return_value={'count': 502, '_shards': {'failed': 0}})):
            self.assertTrue(pedestrians.index_api_data())
        self.assertEqual(chunks, [500, 2])

    def test_last_page_fails_before_any_bulk_request(self):
        for invalid in ({'Date': 'yesterday'}, {'TotalCount': float('nan')}):
            source = Source([row(1), row(2), row(3, **invalid)])
            with (patch.object(pedestrians.requests, 'get', side_effect=source.get),
                  patch.object(pedestrians.helpers, 'bulk') as bulk,
                  self.assertLogs(pedestrians.logger, 'ERROR')):
                self.assertFalse(pedestrians.index_api_data())
                bulk.assert_not_called()

    def test_staging_flush_error_closes_file_and_prevents_bulk(self):
        source = Source([row(1)])
        with (patch.object(pedestrians.requests, 'get', side_effect=source.get),
              patch.object(pedestrians.tempfile, 'TemporaryFile') as create,
              patch.object(pedestrians.helpers, 'bulk') as bulk,
              self.assertLogs(pedestrians.logger, 'ERROR')):
            staged = create.return_value.__enter__.return_value
            staged.seek.side_effect = OSError('disk full')
            self.assertFalse(pedestrians.index_api_data())
            staged.write.assert_called_once()
            create.return_value.__exit__.assert_called_once()
            bulk.assert_not_called()
        self.assertTrue(self.run_index(source)[0])

    def test_partial_shard_results_do_not_certify_a_refresh(self):
        # Retained historical rows can make even a partial count look sufficient.
        for stage in ('refresh', 'count', 'cached count'):
            pedestrians._last_refresh = (1, 2) if stage == 'cached count' else None
            source = Source([row(1), row(2)])
            with (self.subTest(stage=stage),
                  patch.object(pedestrians.requests, 'get', side_effect=source.get),
                  patch.object(pedestrians.helpers, 'bulk', return_value=(2, 0)) as bulk,
                  patch.object(pedestrians, 'es') as client):
                client.indices.refresh.return_value = {'_shards': {'failed': int(stage == 'refresh')}}
                client.count.return_value = {'count': 2, '_shards': {'failed': int(stage != 'refresh')}}
                self.assertFalse(pedestrians.index_api_data())
                if stage == 'cached count':
                    bulk.assert_not_called()
                else:
                    self.assertIsNone(pedestrians._last_refresh)
                    self.assertEqual(len(self.run_index(source)[1]), 2)

    def test_incomplete_bulk_or_visibility_invalidates_refresh_cache(self):
        for result, visible in [((1, 0), 10), ((2, 0), 1)]:
            pedestrians._last_refresh = (1, 10)
            source = Source([row(1), row(2)], edits=(2,))
            with (patch.object(pedestrians.requests, 'get', side_effect=source.get),
                  patch.object(pedestrians.helpers, 'bulk', return_value=result),
                  patch.object(pedestrians, 'es') as client,
                  self.assertLogs(pedestrians.logger, 'ERROR')):
                client.indices.refresh.return_value = {'_shards': {'failed': 0}}
                client.count.return_value = {'count': visible, '_shards': {'failed': 0}}
                self.assertFalse(pedestrians.index_api_data())
                self.assertIsNone(pedestrians._last_refresh)
            self.assertEqual(len(self.run_index(source)[1]), 2)

    def test_staging_preserves_unicode_and_embedded_newlines(self):
        name = 'Café\n北'
        ok, actions = self.run_index(Source([row(1, Location_Name=name)]))
        self.assertTrue(ok)
        self.assertEqual(actions[0]['_source']['location_name'], name)

    def test_failed_write_is_retried(self):
        source = Source([row(1)])
        with (patch.object(pedestrians.requests, 'get', side_effect=source.get),
              patch.object(pedestrians, 'es'),
              patch.object(pedestrians.helpers, 'bulk',
                           side_effect=pedestrians.helpers.BulkIndexError('no', [{'index': {}}])),
              self.assertLogs(pedestrians.logger, 'ERROR')):
            self.assertFalse(pedestrians.index_api_data())
        self.assertEqual(len(self.run_index(source)[1]), 1)


if __name__ == '__main__':
    unittest.main()
