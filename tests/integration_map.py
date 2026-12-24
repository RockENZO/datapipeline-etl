"""Verify indexed fixtures through the actual Flask/Elasticsearch integration."""
import sys
sys.path.insert(0, '/app')
from app import app, DATASETS
client = app.test_client()
assert client.get('/health').status_code == 200
page = client.get('/')
assert page.status_code == 200
assert '/static/popup_safety.js' in page.get_data(as_text=True)
helper = client.get('/static/popup_safety.js')
assert helper.status_code == 200, 'Built web image must include popup safety assets'
assert 'function escapeHtml' in helper.get_data(as_text=True)
missing = client.get('/api/stairs/nonexistent-integration-record')
assert missing.status_code == 404, missing.get_data(as_text=True)
assert missing.json['error'] == 'Item not found'
for dataset in DATASETS:
    if dataset == 'live_buses':
        continue
    response = client.get('/api/search/' + dataset + '?query=SYNTHETIC%20DEMO')
    assert response.status_code == 200, (dataset, response.json)
    assert response.json['total'] == 1, (dataset, response.json)
    feature = response.json['data']['features'][0]
    assert feature['geometry']['type'] in ('Point', 'Polygon'), feature
for dataset in ('library_details', 'residential_waste_recovery'):
    endpoint = '/api/search/' + dataset
    text = client.get(endpoint, query_string={'query': 'NONSPATIAL'})
    assert text.status_code == 200, (dataset, text.json)
    assert text.json['total'] == 1, (dataset, text.json)
    assert text.json['data']['features'][0]['geometry'] is None, (dataset, text.json)
    spatial = client.get(endpoint, query_string={'bbox': '151.1,-34,151.3,-33.8'})
    assert spatial.status_code == 200, (dataset, spatial.json)
    assert spatial.json['total'] == 1, (dataset, spatial.json)
    assert spatial.json['data']['features'][0]['geometry'] is not None, (dataset, spatial.json)

# The dataset search API must find every index this stack's indexer creates.
import es_search_api
api = es_search_api.app.test_client()
indexed = {name for name in DATASETS if name != 'live_buses'} - {'nsw_ambulance_stations'} | {'ambulance_stations'}
for spec in es_search_api.SEARCHES:
    if spec.index not in indexed:
        continue
    response = api.get('/es_search/' + spec.index + spec.suffix, query_string={'query': 'SYNTHETIC DEMO', 'field': 'Name'})
    assert response.status_code == 200, (spec.index, response.json)
stations = api.get('/es_search/ambulance_stations?query=SYNTHETIC').json
assert [hit['_index'] for hit in stations] == ['nsw_ambulance_stations'], stations
print('PASS: dependency health, rendered map, spatial search, attribute-only records and dataset search API')
