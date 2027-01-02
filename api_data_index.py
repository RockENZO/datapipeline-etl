"""Index the City of Sydney hourly pedestrian counts into Elasticsearch."""
import json
import logging
import os
import tempfile
import time
from datetime import datetime, timezone

import requests
import schedule
from elasticsearch import Elasticsearch, ElasticsearchException, helpers

# Initialize Elasticsearch client
es_host = os.getenv('ELASTICSEARCH_HOST', 'localhost')
es = Elasticsearch(hosts=[f"http://{es_host}:9200"])

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
# The client logs every request at INFO, which is hundreds of bulk lines per refresh.
logging.getLogger("elasticsearch").setLevel(logging.WARNING)

PEDESTRIAN_LAYER_URL = "https://services1.arcgis.com/cNVyNtjGVZybOQWZ/arcgis/rest/services/Automatic_Hourly_Pedestrian_Count/FeatureServer/0"
INDEX = "pedestrian_counts"
ID_FIELD = "ObjectId"
# Indexed document field -> source field.
FIELDS = {
    "location_code": "Location_code",
    "location_name": "Location_Name",
    "date": "Date",
    "total_count": "TotalCount",
    "hour": "Hour",
    "day": "Day",
    "day_no": "DayNo",
    "week": "Week",
    "last_week": "LastWeek",
    "previous_4_day_time_avg": "Previous4DayTimeAvg",
    "last_year": "LastYear",
    "previous_52_day_time_avg": "Previous52DayTimeAvg",
}
PAGE_SIZE = 32000  # The layer's standardMaxRecordCount; a lower server cap still works.
MAX_RECORDS = 1_000_000
REFRESH_BUDGET_SECONDS = 300

# Source edit time and index document count after the last complete refresh in this process.
_last_refresh = None


def _get_json(path, params, deadline):
    """Return one ArcGIS JSON object. ArcGIS reports errors in a 200 response."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError(f"refresh exceeded its {REFRESH_BUDGET_SECONDS}-second request budget")
    response = requests.get(PEDESTRIAN_LAYER_URL + path, params={'f': 'json', **params},
                            timeout=min(60, remaining))
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or 'error' in result:
        raise ValueError("invalid pedestrian API response or upstream error")
    return result


def fetch_edit_time(deadline):
    """Return when the source rows last changed, after checking the fields still exist."""
    layer = _get_json('', {}, deadline)
    names = {field.get('name') for field in layer.get('fields') or [] if isinstance(field, dict)}
    missing = sorted({ID_FIELD, *FIELDS.values()} - names)
    if missing:
        raise ValueError(f"pedestrian layer no longer has fields: {', '.join(missing)}")
    edited = (layer.get('editingInfo') or {}).get('dataLastEditDate')
    if type(edited) is not int:
        raise ValueError("pedestrian layer reports no data edit time")
    return edited


def fetch_count(deadline):
    count = _get_json('/query', {'where': '1=1', 'returnCountOnly': 'true'}, deadline).get('count')
    if type(count) is not int or not 0 < count <= MAX_RECORDS:
        raise ValueError(f"unusable pedestrian row count: {count!r}")
    return count


def fetch_rows(expected, deadline):
    """Yield rows ordered by ID. Exhaust the iterator before publishing any row.

    The service caps each response and only sets ``exceededTransferLimit`` when it
    does, so the result is checked against the separately queried row count.
    """
    fetched = 0
    last_id = -1
    while True:
        page = _get_json('/query', {
            'where': f'{ID_FIELD} > {last_id}',
            'outFields': ','.join([ID_FIELD, *FIELDS.values()]),
            'orderByFields': ID_FIELD,
            'resultRecordCount': PAGE_SIZE,
            'resultType': 'standard',
        }, deadline)
        features = page.get('features')
        if not isinstance(features, list):
            raise ValueError("pedestrian API features must be a list")
        for feature in features:
            row = feature.get('attributes') if isinstance(feature, dict) else None
            row_id = row.get(ID_FIELD) if isinstance(row, dict) else None
            if type(row_id) is not int or row_id <= last_id:
                raise ValueError("pedestrian rows must have increasing object IDs")
            # An explicit null is a real missing value; an absent field is a broken response.
            if not row.keys() >= set(FIELDS.values()):
                raise ValueError(f"pedestrian row {row_id} is missing requested fields")
            last_id = row_id
            fetched += 1
            if fetched > expected:
                raise ValueError(f"pedestrian rows exceed expected count {expected}")
            yield row
        if not features or not page.get('exceededTransferLimit', False):
            break
        del page, features  # Release this page before decoding the next.
    if fetched != expected:
        raise ValueError(f"fetched {fetched} pedestrian rows, expected {expected}")


def _date(milliseconds):
    # The source stores Sydney wall-clock time as if it were UTC (13:00 has Hour 13),
    # so the value is indexed as local time without an offset.
    if milliseconds is None:
        return None
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).replace(tzinfo=None).isoformat()


def transform_api_data(rows):
    """Yield one Elasticsearch bulk action per source row."""
    for row in rows:
        source = {name: row[field] for name, field in FIELDS.items()}
        source["date"] = _date(source["date"])
        yield {"_index": INDEX, "_id": row[ID_FIELD], "_source": source}


def _require_complete(response):
    """A successful HTTP status can still carry a partial shard result."""
    if response.get('_shards', {}).get('failed') != 0:
        raise ValueError("incomplete Elasticsearch shard result")
    return response


def _already_indexed(edited):
    """True when this process already indexed this source edit and no document has gone since.

    The count is compared with the index as it was after that refresh, not with the
    source: documents for rows the source removed stay in the index, and would
    otherwise hide the loss of the same number of current ones.
    """
    if _last_refresh is None or _last_refresh[0] != edited:
        return False
    response = es.count(index=INDEX, ignore_unavailable=True)
    return _require_complete(response)['count'] >= _last_refresh[1]


def index_api_data():
    """Index the full source once per source edit. Returns whether the index is current.

    No index writes occur unless every row was fetched and the source did not change
    while it was being read.
    """
    global _last_refresh
    deadline = time.monotonic() + REFRESH_BUDGET_SECONDS
    try:
        edited = fetch_edit_time(deadline)
        if _already_indexed(edited):
            logger.info("Pedestrian counts unchanged at the source; nothing to index")
            return True
        expected = fetch_count(deadline)
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as staged:
            for action in transform_api_data(fetch_rows(expected, deadline)):
                staged.write(json.dumps(action, allow_nan=False) + "\n")
            staged.seek(0)  # Flush buffered writes before the first bulk request.
            if fetch_edit_time(deadline) != edited:
                raise ValueError("source changed while it was being read; retrying next cycle")
            if time.monotonic() >= deadline:
                raise ValueError(f"refresh exceeded its {REFRESH_BUDGET_SECONDS}-second request budget")

            # A partial write must invalidate even the previous edit's cache entry.
            _last_refresh = None
            indexed, rejected = helpers.bulk(es, map(json.loads, staged), stats_only=True)
            if rejected or indexed != expected:
                raise ValueError(f"indexed {indexed} of {expected} pedestrian rows, rejected {rejected}")
            _require_complete(es.indices.refresh(index=INDEX))
            stored = _require_complete(es.count(index=INDEX))['count']
            if stored < expected:
                raise ValueError(f"only {stored} documents visible after indexing {expected} rows")
    except (requests.RequestException, ValueError, TypeError, OverflowError, OSError) as error:
        logger.error("Incomplete pedestrian refresh: %s", error)
        return False
    except helpers.BulkIndexError as error:
        logger.error("%d pedestrian rows were rejected; first: %s", len(error.errors), error.errors[:1])
        return False
    except ElasticsearchException as error:
        logger.error("Pedestrian index access failed: %s", error)
        return False
    _last_refresh = (edited, stored)
    logger.info("Indexed all %d pedestrian rows", expected)
    return True


def schedule_api_updates():
    """Check the source for changes every hour."""
    schedule.every().hour.do(index_api_data)
    logger.info("Scheduler started. The pedestrian source is checked every hour.")
    try:
        while True:
            schedule.run_pending()
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped.")


if __name__ == "__main__":
    if not index_api_data():
        raise SystemExit("The first pedestrian refresh failed; see the log above.")
    schedule_api_updates()
