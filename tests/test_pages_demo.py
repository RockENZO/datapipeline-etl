import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class StaticDemoTests(unittest.TestCase):
    def test_browser_pipeline_matches_indexer_and_search_semantics(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required for the static demo checks")
        result = subprocess.run([node, str(Path(__file__).with_name("pipeline.test.cjs"))],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_docker_map_search_suppresses_stale_responses(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required for the map search checks")
        result = subprocess.run([node, str(Path(__file__).with_name("map_search_order.cjs"))],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_live_bus_parser_follows_the_indexer_rules(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required for the static demo checks")
        result = subprocess.run([node, str(Path(__file__).with_name("livebus.test.cjs"))],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_demo_data_matches_what_the_indexer_reads(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("build_demo_data", ROOT / "tools/build_demo_data.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for name, wrapper in module.FILES:
            payload = json.loads((ROOT / "demo/data" / name).read_text())
            collection = payload[wrapper] if wrapper else payload
            self.assertEqual(collection["type"], "FeatureCollection", name)
            self.assertTrue(collection["features"], name + " is empty")

    def test_demo_uses_the_same_wrappers_as_the_indexer(self):
        import es_index_multi_docker as indexer
        import inspect
        source = inspect.getsource(indexer.index_all_datasets)
        self.assertIn("'NSW Ambulance Station'", source)
        self.assertIn("'BuildingComplexPoint'", source)

    def test_demo_data_documents_its_provenance(self):
        readme = (ROOT / "demo/data/README.md").read_text()
        self.assertIn("Knia-data-repo", readme)
        self.assertIn("not synthetic", readme.lower())

    def test_demo_scroll_list_and_search_controls_are_reachable(self):
        # The "Not on the map" list scrolls (max-height in style.css) but its rows are not
        # focusable, so the list itself must take focus and carry a name. Safari does not
        # make scroll containers focusable on its own.
        from html.parser import HTMLParser

        class Collect(HTMLParser):
            def __init__(self):
                super().__init__()
                self.by_id, self.text, self._open = {}, {}, None

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs, tag=tag)
                if "id" in attrs:
                    self.by_id[attrs["id"]] = attrs
                    self._open = attrs["id"]

            def handle_data(self, data):
                if self._open:
                    self.text[self._open] = self.text.get(self._open, "") + data

            def handle_endtag(self, tag):
                self._open = None

        page = Collect()
        page.feed((ROOT / "demo/index.html").read_text(encoding="utf-8"))
        rows = page.by_id["tableRows"]
        self.assertEqual(rows.get("tabindex"), "0")
        self.assertEqual(rows.get("role"), "region")
        heading = page.by_id[rows["aria-labelledby"]]
        self.assertEqual(heading["tag"], "h2")
        self.assertEqual(page.text[rows["aria-labelledby"]].strip(), "Not on the map")
        # aria-label on a plain div is ignored by screen readers; the chips need a role.
        self.assertEqual(page.by_id["chips"].get("role"), "group")
        self.assertNotIn("role", page.by_id["searchForm"], "one search landmark wraps the form and the chips")

    def test_pages_build_includes_shared_escape_helper(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "nested" / "site"
            subprocess.run([str(ROOT / "tools/build_pages.sh"), str(out)], check=True, capture_output=True)
            self.assertTrue((out / "index.html").is_file())
            self.assertTrue((out / "popup_safety.js").is_file())
            self.assertTrue((out / ".nojekyll").is_file())

    def test_pages_build_refuses_an_existing_output_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "existing"
            out.mkdir()
            sentinel = out / "keep.txt"
            sentinel.write_text("keep")
            link = root / "symlink"
            link.symlink_to(out, target_is_directory=True)

            for destination in (out, link):
                with self.subTest(destination=destination):
                    result = subprocess.run([str(ROOT / "tools/build_pages.sh"), str(destination)],
                                            text=True, capture_output=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(sentinel.read_text(), "keep")
                    self.assertTrue(link.is_symlink())


class IndexerRealDataTests(unittest.TestCase):
    """Behaviours the real Knia-data-repo exports require of the indexer."""

    def _index(self, name, payload, data_path=None):
        from unittest.mock import Mock, patch
        import es_index_multi_docker as indexer
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.json"
            path.write_text(json.dumps(payload))
            bulk = Mock()
            with patch.object(indexer, "es", Mock()), patch.object(indexer.helpers, "bulk", bulk):
                indexer.index_dataset(name, str(path), "OBJECTID", data_path)
        return bulk

    def test_public_nonspatial_records_remain_searchable(self):
        for index, filename, field in [
            ("library_details", "Library_details.geojson", "Name"),
            ("residential_waste_recovery", "Residential_waste_recovery.geojson", "All_"),
        ]:
            with self.subTest(index=index):
                table = json.loads((ROOT / "demo" / "data" / filename).read_text())
                self.assertTrue(table["features"])
                self.assertTrue(all(row["geometry"] is None for row in table["features"]))
                bulk = self._index(index, table)
                bulk.assert_called_once()
                actions = bulk.call_args.args[1]
                self.assertEqual([action["_source"]["properties"][field] for action in actions],
                                 [row["properties"][field] for row in table["features"]])
                self.assertTrue(all(action["_source"]["geometry"] is None for action in actions))

    def test_duplicate_document_ids_abort_before_bulk_indexing(self):
        from unittest.mock import Mock, patch
        import es_index_multi_docker as indexer

        for first_id, second_id in [(9, "9"), (None, 1)]:
            with self.subTest(first_id=first_id, second_id=second_id), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "stairs.geojson"
                features = [
                    {"geometry": {"type": "Point", "coordinates": [151.2, -33.9]},
                     "properties": {"OBJECTID": source_id}}
                    for source_id in (first_id, second_id)
                ]
                path.write_text(json.dumps({"features": features}))
                client = Mock()
                with patch.object(indexer, "es", client), patch.object(indexer.helpers, "bulk") as bulk:
                    with self.assertRaisesRegex(ValueError, "Duplicate document ID.*rows 1 and 2"):
                        indexer.index_dataset("stairs", str(path), "OBJECTID")
                    client.indices.create.assert_not_called()
                    bulk.assert_not_called()

    def test_zero_source_id_is_kept_not_replaced_by_row_number(self):
        point = {"type": "Point", "coordinates": [151.2, -33.9]}
        for ids, expected in [((0, 1), [0, 1]), ((5, 0), [5, 0]), (("", 7), [1, 7])]:
            with self.subTest(ids=ids):
                table = {"features": [{"geometry": point, "properties": {"OBJECTID": source_id}}
                                      for source_id in ids]}
                bulk = self._index("stairs", table)
                self.assertEqual([action["_id"] for action in bulk.call_args.args[1]], expected)

    def test_points_with_unusable_coordinates_are_skipped_not_bulk_indexed(self):
        # Elasticsearch rejects a geo_point with a null, string or out-of-range coordinate, which
        # would fail the whole dataset's bulk request; such rows are skipped and reported instead.
        bad_coordinates = [[151.2, None], ["151.2", "-33.9"], [-33.9, 151.2], [200, -33.9],
                           [151.2, float("nan")], [True, -33.9]]
        features = [{"geometry": {"type": "Point", "coordinates": c}, "properties": {"OBJECTID": i}}
                    for i, c in enumerate(bad_coordinates, start=1)]
        features.append({"geometry": {"type": None, "coordinates": [151.2, -33.9]}, "properties": {"OBJECTID": 90}})
        features.append({"geometry": {"type": "Point", "coordinates": [151.2, -33.9, 4]}, "properties": {"OBJECTID": 99}})
        with self.assertLogs("es_index_multi_docker", level="WARNING") as logs:
            actions = self._index("stairs", {"features": features}).call_args.args[1]
        self.assertEqual([(a["_id"], a["_source"]["geometry"]) for a in actions],
                         [(99, {"lat": -33.9, "lon": 151.2})])
        self.assertIn("Skipped 7 row(s) in stairs without usable geometry: rows 1, 2, 3, 4, 5, 6, 7", logs.output[0])
        with self.assertRaisesRegex(ValueError, "No valid documents"):
            self._index("stairs", {"features": features[:1]})

    def test_null_properties_are_indexed_as_empty_with_row_number_id(self):
        # RFC 7946 allows "properties": null; it must not abort indexing of the whole dataset.
        point = {"type": "Point", "coordinates": [151.2, -33.9]}
        table = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": point, "properties": {"OBJECTID": 5, "Name": "A"}},
            {"type": "Feature", "geometry": point, "properties": None},
        ]}
        actions = self._index("stairs", table).call_args.args[1]
        self.assertEqual([(a["_id"], a["_source"]["properties"]) for a in actions],
                         [(5, {"OBJECTID": 5, "Name": "A"}), (2, {})])
        nonspatial = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": None, "properties": None}]}
        actions = self._index("library_details", nonspatial).call_args.args[1]
        self.assertEqual([(a["_id"], a["_source"]["properties"]) for a in actions], [(1, {})])

    def test_nonspatial_index_still_rejects_empty_or_invalid_input(self):
        empty = {"type": "FeatureCollection", "features": []}
        with self.assertRaises(ValueError):
            self._index("library_details", empty)
        broken = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": []}, "properties": {}}]}
        with self.assertRaises(ValueError):
            self._index("library_details", broken)
        falsy = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {}, "properties": {}}]}
        with self.assertRaises(ValueError):
            self._index("library_details", falsy)

    def test_spatial_dataset_with_no_usable_geometry_is_still_fatal(self):
        table = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": None, "properties": {"Name": "x"}}]}
        with self.assertRaises(ValueError):
            self._index("stairs", table)

    def test_ambulance_stations_are_read_from_their_wrapper_key(self):
        point = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [151.2, -33.9, 0]}, "properties": {"OBJECTID": 1}}
        payload = {"Hospital": {"features": []}, "NSW Ambulance Station": {"features": [point]}}
        bulk = self._index("nsw_ambulance_stations", payload, "NSW Ambulance Station")
        self.assertEqual(len(bulk.call_args.args[1]), 1)
