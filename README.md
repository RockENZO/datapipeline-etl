# Sydney spatial ETL and search

Docker application that indexes user-supplied Sydney GeoJSON datasets into Elasticsearch and serves an interactive map. A separate address API submits PostgreSQL searches through Redis to a Celery worker.

![Static demo recording](docs/demo.gif)

## Live demo (GitHub Pages)

**https://rockenzo.github.io/datapipeline-etl/** runs the extract, transform, load and query steps in the browser, so it needs no Docker, Elasticsearch or backend. It uses real open data (inner-Sydney extract of [Knia-data-repo](https://github.com/RockENZO/Knia-data-repo), see [demo/data/README.md](demo/data/README.md)) and an in-memory index in place of Elasticsearch. A **Live buses** layer polls the Spatial NSW real-time feed from the browser every 30 seconds (there is no indexer on Pages); if the feed can't be reached cross-origin, the layer shows as unavailable and the rest of the demo is unaffected. The Docker application below is still the full system; Pages cannot host Elasticsearch, Redis, Celery or PostgreSQL.

Deploys come from `.github/workflows/pages.yml` on pushes to `main` that touch `demo/`. In the repository settings, set Pages to build from **GitHub Actions** (Settings > Pages > Source). Run it locally with `tools/build_pages.sh && python3 -m http.server -d _site`. The output directory must be new. To build again, choose a fresh path with `tools/build_pages.sh PATH` and serve that path. Re-record the GIF with `node tools/demo/record.mjs` (see [tools/demo](tools/demo/README.md)).

The demo data generator checks each source file for a `features` array at the expected location before writing any output. If a source is missing or malformed, the previous exports are preserved.

![Map screenshot](data/demo_image.png)

## Run the map

Requires Docker with Compose v2, Python 3, Bash and curl. The repository contains screenshots but does not distribute the original city data files. From the repository root:

```bash
./start-map.sh --demo           # create 13 labelled synthetic records and start the map
./start-map.sh --open           # use existing inputs and additionally open the browser
```

Open http://localhost:5002. Starting a new map search or clearing the search cancels the previous query. Only the active search can update markers and status. Startup fails when required input files are missing or indexing fails. Inspect `docker compose logs data_indexer web_map`. Configure `STARTUP_TIMEOUT` (default 180 seconds) and `INDEX_TIMEOUT` (300 seconds) for slower machines. The map `/health` returns HTTP 503 when Elasticsearch is unavailable.

```bash
docker compose ps
docker compose logs -f gnaf_worker
docker compose down            # retain data volumes
```

## Address search

Address services are opt-in: `COMPOSE_PROFILES=address ./start-map.sh`. Live bus indexing is separately opt-in with `COMPOSE_PROFILES=live`. The GNAF loader image and its database are an external prerequisite. Set `GNAF_SCHEMA` to the populated schema containing `address_principals`; the default is `gnaf_202502`. Database readiness does not imply GNAF data has been loaded. Set `POSTGRES_PASSWORD` consistently using an untracked `.env` file. PostgreSQL, Redis and Elasticsearch are bound to loopback on the host; this demo has no public-service authentication.

```bash
curl 'http://localhost:5001/search?address=95%20Balo%20Street&state=NSW'
curl 'http://localhost:5001/search?address=95%20Balo%20Street&state=NSW&async=true'
# Poll the returned results_url on port 5001.
```

Synchronous search returns a JSON array, 400 for invalid input, 504 for timeout, or 503 for unavailable dependencies. Async search returns 202 and a task identifier; `/results/<task_id>` returns 200 when complete, 503 on failure, or 202 while pending/unknown. Results expire after one hour. Searches return at most 100 rows. Multiword street names and optional street numbers are supported; this is substring search, not a postal address parser.

## Dataset search API

The separate service on port 5003 exposes `/es_search/<dataset>` routes. Backend failures return HTTP 500 with `{"error":"Search service unavailable"}`; exception details, internal URLs and backend response bodies are not returned to clients. Successful hit/geometry arrays and existing input-validation responses are unchanged. The direct Python entry point disables Flask's interactive debugger. This remains an unauthenticated development service; disabling debugging does not make it suitable for public exposure.

## Real data inputs

Place the eleven filenames listed in `make_demo_data.py` under `data/`, using the original source GeoJSON exports and the indicated wrapper structure. The demo generator creates each input exclusively and stops if a file already exists or appears during generation. If a run stops partway through, use a fresh directory for the next run. Synthetic data is for exercising the application, not evidence of infrastructure coverage or ETL throughput. Original city data acquisition, licensing and freshness must be documented for a real-data deployment. The Elasticsearch indexer rejects duplicate document IDs before writing that dataset and reports both source row numbers. Rows whose ID field is missing or empty fall back to their row number; a source ID of zero is kept as-is. A feature with `"properties": null` (allowed by GeoJSON) is indexed with empty properties and its row number as ID. A point whose coordinates are missing, non-numeric or outside WGS84 ranges (for example, latitude and longitude swapped) is skipped as unusable geometry, and the indexer logs the skipped row numbers. The rest of the dataset is still indexed; the Pages demo lists such rows as rejected. Resolve duplicate source IDs or collisions with the row-number fallback before retrying.

## Verify

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
python -m unittest discover -s tests -p 'test_*.py' -v   # includes the Node checks for popups and the Pages demo
docker compose config --quiet
docker compose -f compose.test.yml up --build --abort-on-container-exit --exit-code-from integration
docker compose -f compose.test.yml down -v
```

The map integration runs `make_demo_data.py` then `docker compose -f compose.map-test.yml run --build --rm integration` and verifies every visible dataset search. Clean up with `docker compose -f compose.map-test.yml down -v`.

The address integration stack uses a two-row synthetic PostgreSQL fixture and a real Redis broker plus a separate Celery worker. It proves task execution without downloading the full GNAF database. CI runs both API failure tests and this integration. It does not claim full GNAF import validation, live bus availability, production load capacity, or current dataset freshness.

## Architecture

- `es_index_multi_docker.py`: validates required supplied inputs, transforms geometry and bulk indexes; failures exit nonzero. Library and waste-recovery rows with null geometry remain searchable by attributes. They have no map marker or shape and are excluded by bounding-box filters.
  The indexer and browser demo check each geometry against the dataset mapping. Point fields accept points. Shape fields support LineString, Polygon and MultiPolygon with bounded longitude/latitude pairs and optional finite elevation. Lines need at least two positions. Every ring needs at least four positions and matching endpoints. One malformed hole or polygon rejects the entire feature. Check skipped row numbers before relying on coverage. The indexer stops before creating the index if no usable rows remain. These structural checks do not detect self-intersections, overlapping polygons or misplaced holes. Elasticsearch can still reject a bulk write.
- `web_map/app.py`: map, bounded searches, GeoJSON response and dependency health.
- `es_search_api.py`: immutable dataset-query registry, shared request/response boundary; [preserved search contracts](docs/SEARCH_API.md).
- `GNAF_search_api.py`: validated address requests, bounded synchronous wait and asynchronous polling.
- `docker-compose.yml`: map, Elasticsearch, address API, worker, Redis, GNAF database and optional live bus indexing.
- `compose.test.yml`: reproducible address integration fixture.

Source data and upstream GNAF loader retain their respective licensing and attribution requirements. Before a hosted deployment, add authentication, TLS, rate limits, secret management, backups, monitoring and capacity tests.

Elasticsearch is pinned to [7.17.29](https://www.elastic.co/blog/elastic-stack-7-17-29-released), retaining the 7.x client/index API while updating the bundled runtime used by the container.

### Live bus input validation

The browser demo and indexer preserve fractional speeds from the Spatial NSW layer in km/h. The popup shows a real zero as stationary. Missing, invalid or out-of-range speed values are treated as unavailable.

The live indexer accepts stable upstream vehicle IDs (including numeric zero) and finite WGS84 coordinates in latitude/longitude bounds. Missing IDs and invalid geometry are logged and skipped rather than assigned process-dependent hashes or sent to Elasticsearch. Zero coordinates are valid. Both GeoJSON Point and ArcGIS x/y points are supported; requests specify outSR=4326 and explicitly different spatial references are rejected, including those declared on the enclosing ArcGIS feature set. If even one fetched record cannot be transformed, or multiple records resolve to the same vehicle ID, the entire refresh performs no bulk write or stale-record deletion. Per-record validation still logs/skips invalid inputs for diagnostics, but the indexer only publishes a complete, distinct-vehicle batch. A bulk operation itself is not transactional: Elasticsearch may accept some documents before reporting a bulk failure; stale-record deletion is not run on that failure. The fetcher first enumerates ArcGIS object IDs, then requests batches of 250 and verifies every enumerated ID appears exactly once. Truncated, malformed, failed or missing batches discard the whole refresh before any writes or expiry. Empty feeds preserve the existing index. The safety limits are 10,000 IDs and a 120-second request budget (individual requests up to 30 seconds). The fetcher discards refreshes that finish at or after the deadline, before any index writes or expiry. Requests timeouts limit connection/read inactivity, so an in-flight request can still return after the deadline. This follows the [ArcGIS ID-query approach](https://developers.arcgis.com/rest/services-reference/enterprise/query-feature-service-layer/). Membership is checked against the initial enumeration; positions are observed at different request times, so this is not a transactionally frozen live snapshot or proof that the upstream enumeration itself is complete. A vehicle disappearing during retrieval aborts that cycle and is retried at the next scheduled refresh.

### Pedestrian count indexing

`api_data_index.py` loads the City of Sydney [hourly pedestrian counts](https://services1.arcgis.com/cNVyNtjGVZybOQWZ/arcgis/rest/services/Automatic_Hourly_Pedestrian_Count/FeatureServer/0) into the `pedestrian_counts` index that the dataset search API reads. It isn't part of the Compose stacks. With Elasticsearch running, start it with:

```bash
ELASTICSEARCH_HOST=localhost python api_data_index.py
```

The source caps each response, so the script pages by object ID and compares the result with the source's own row count (188,720 rows on 2026-12-23). A short, failed or malformed fetch, or a source edit during the read, writes nothing. The source is checked every hour and downloaded again only after its edit time changes or if rows are missing from the index. The source was last edited on 2025-08-10, so these are historical counts, not a live feed. If the source ever shrinks, documents for the removed rows stay in the index.

The indexer stages converted actions in a temporary JSON Lines file before sending them to the Elasticsearch bulk helper. Allow temporary disk space proportional to the full converted dataset (set `TMPDIR` to choose a volume). Memory scales with a response page and a bulk chunk for fixed-size rows. A staging write failure aborts before indexing. Once bulk writes start, failures can leave partial updates. The scheduler retries using the same object IDs and only caches a refresh after checking the bulk totals and visible document count. A shard failure during refresh or counting fails the check even if historical rows make the count look sufficient. The dataset search API also returns HTTP 500 for timed-out searches or failed shards instead of serving partial hits. This count cannot detect equal-sized substitutions.

To measure the trade-off offline, run `PYTHONPATH=.:tests python tools/benchmark_pedestrians.py 188720` from the repository root with development dependencies. The harness generates synthetic rows and hashes the ordered actions in place of submitting them. In single Python 3.12 runs with 32,000-row pages, peak traced allocations fell from 219.82 to 21.04 MiB and elapsed time rose from 8.56 to 15.07 seconds compared with `76925e3`. The action digest matched. This measures Python allocations with tracing enabled and excludes network, Elasticsearch and OS file cache costs.

### HTTP dependency security maintenance

Service images use Python 3.12, matching the tested runtime. Flask 3.1.3 and Requests 2.33.0 address the advisories found in the previous pins. Elasticsearch Python client 7.17.13 permits urllib3 2.x on Python 3.10+, allowing urllib3 2.8.0 while retaining the existing Elasticsearch 7 server protocol. Runtime and development requirement sets pin that HTTP transport; the map dependency set also updates Gunicorn to 26.2.0. Known-vulnerability auditing is a point-in-time Python dependency check, not a security certification of containers or live upstream services. Real PostgreSQL/Celery/Redis and Elasticsearch/map integration checks must pass before merge.
