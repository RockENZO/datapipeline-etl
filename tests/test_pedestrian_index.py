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

    def run_index(self, source, stored=0):
        with (patch.object(pedestrians.requests, 'get', side_effect=source.get),
              patch.object(pedestrians.helpers, 'bulk') as bulk,
              patch.object(pedestrians, 'es') as client):
            client.count.return_value = {'count': stored}
            result = pedestrians.index_api_data()
        return result, [action for call in bulk.call_args_list for action in call.args[1]]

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

    def test_unchanged_source_is_not_downloaded_again(self):
        source = Source([row(1), row(2), row(3)])
        self.run_index(source)
        source.queries.clear()
        self.assertEqual(self.run_index(source, stored=3), (True, []))
        self.assertEqual(source.queries, [])

    def test_lost_index_or_new_edit_is_indexed_again(self):
        source = Source([row(1), row(2)])
        self.run_index(source)
        self.assertEqual(len(self.run_index(source, stored=0)[1]), 2)
        source.edits = [2]
        self.assertEqual(len(self.run_index(source, stored=2)[1]), 2)

    def test_failed_write_is_retried(self):
        source = Source([row(1)])
        with (patch.object(pedestrians.requests, 'get', side_effect=source.get),
              patch.object(pedestrians, 'es'),
              patch.object(pedestrians.helpers, 'bulk',
                           side_effect=pedestrians.helpers.BulkIndexError('no', [{'index': {}}])),
              self.assertLogs(pedestrians.logger, 'ERROR')):
            self.assertFalse(pedestrians.index_api_data())
        self.assertEqual(len(self.run_index(source, stored=1)[1]), 1)


if __name__ == '__main__':
    unittest.main()
