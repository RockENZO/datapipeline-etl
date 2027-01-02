# Dataset search boundary

`es_search_api.py` serves 17 literal dataset routes. Requests flow through the
immutable `SEARCHES` registry, `build_query`, the shared Elasticsearch transport
and a hit/geometry projection. `SearchSpec` holds only dataset configuration;
query construction does not open connections. The existing shared client and
container startup remain unchanged.

The registry replaces repeated handlers while preserving HTTP paths, Flask
endpoint names, required query/field validation, untrimmed query values, search
fields, `match` versus `multi_match`, optional match-all queries, `_source`, result
limits and geometry-only responses. The LGA/DZN `type` filter keeps precedence
over text queries and retains each dataset's original term/match behavior.
Unknown paths remain 404. Backend exceptions, search timeouts and failed
shards produce the same generic HTTP 500 response. Partial hits are discarded
before projection. The interactive debugger remains disabled. This refactor does not add a new API,
authentication or production deployment.

## Which routes have data

The Compose stack's `data_indexer` loads eleven datasets, and each has a route
here. It stores ambulance stations as `nsw_ambulance_stations`, the name the map
uses, and adds the alias `ambulance_stations` for this API. If a separate index
named `ambulance_stations` already exists, it is left alone and searched instead.

Compose does not load `pedestrian_counts` (run `api_data_index.py`),
`bicycle_network`, `ucl`, `parking_permits_areas`, `lga_ndd_total` or `dzn`. A
route whose index is missing answers with the same generic HTTP 500.

## Verification and extension

`tests/fixtures/search_contract.json` captures 102 request cases from reviewed
baseline `9f7848be262c89b1538997a56409db3ac50482d9`, using a labelled synthetic
backend response. Tests compare response status/body, exact Elasticsearch keyword
arguments and endpoint identity. Existing failure tests cover all routes and
ensure backend details stay private. The fixture is a compatibility baseline,
not real city data or a performance result.

To add a dataset, explicitly add its immutable specification and independent
expected contract tests; do not regenerate the old fixture to hide a behavior
change. There is no automatic dataset discovery. Real Elasticsearch/map and
address-service integration CI still verifies the surrounding application.
