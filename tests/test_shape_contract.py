"""Exercise the Python bulk adapter and the Pages transform with identical inputs."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import es_index_multi_docker as indexer


ROOT = Path(__file__).resolve().parents[1]
RING = [[0, 0], [2, 0], [2, 2], [0, 0]]


class ShapeContract(unittest.TestCase):
    def check_batch(self, dataset, geometries, accepted):
        payload = json.dumps({"features": [{"geometry": g} for g in geometries]})
        expected = [(i, geometries[i - 1]) for i in accepted]
        script = """
            const { transform } = require('./demo/pipeline.js');
            const data = JSON.parse(require('fs').readFileSync(0, 'utf8'));
            console.log(JSON.stringify(transform(process.argv[1], data)));
        """
        result = json.loads(subprocess.check_output(
            ["node", "-e", script, dataset], input=payload, cwd=ROOT, text=True))
        self.assertEqual([(d["_id"], d["geometry"]) for d in result["docs"]], expected)
        rejected = [i for i in range(1, len(geometries) + 1) if i not in accepted]
        self.assertEqual([r["row"] for r in result["rejected"]], rejected)

        with (tempfile.TemporaryDirectory() as tmp, patch.object(indexer, "es", Mock()) as es,
              patch.object(indexer.helpers, "bulk") as bulk,
              self.assertLogs(indexer.logger, level="WARNING") as logs):
            path = Path(tmp) / "source.json"
            path.write_text(payload)
            if accepted:
                indexer.index_dataset(dataset, path)
                self.assertEqual([(a["_id"], a["_source"]["geometry"])
                                  for a in bulk.call_args.args[1]], expected)
            else:
                with self.assertRaisesRegex(ValueError, "No valid documents"):
                    indexer.index_dataset(dataset, path)
                es.indices.create.assert_not_called()
                bulk.assert_not_called()
        self.assertIn(f"Skipped {len(rejected)} row(s)", logs.output[0])

    def test_shapes_and_nested_rejections(self):
        line = [[-180, -90, 1], [180, 90, 2]]
        bad = [[0, 0], [0, None], [1, 0], [0, 0]]
        self.check_batch("business_rate_category", [
            {"type": "LineString", "coordinates": line},
            {"type": "Polygon", "coordinates": [RING]},
            {"type": "MultiPolygon", "coordinates": [[RING], [RING]]},
            {"type": "Polygon", "coordinates": [RING, bad]},
            {"type": "Polygon", "coordinates": [RING[:-1] + [[1, 1]]]},
            {"type": "Polygon", "coordinates": [[[0, 0]] * 3]},
            {"type": "MultiPolygon", "coordinates": [[RING], []]},
            {"type": "MultiPolygon", "coordinates": [[RING], [bad]]},
            {"type": "LineString", "coordinates": [[1, 2]]},
            {"type": "LineString", "coordinates": [[0, 0], [1, 91]]},
            {"type": "LineString", "coordinates": [[0, 0], [1, 2, "z"]]},
            {"type": "LineString", "coordinates": [[0, 0], [1, True]]},
            {"type": "Polygon", "coordinates": "invalid"},
        ], [1, 2, 3])

    def test_mapping_and_null_contract(self):
        self.check_batch("stairs", [{"type": "Polygon", "coordinates": [RING]}], [])
        self.check_batch("residential_waste_recovery", [
            None, False, {"type": "Point", "coordinates": [1, 2]},
            {"type": "Polygon", "coordinates": [[]]},
        ], [1])

    def test_extreme_numbers(self):
        for value in (10**400, float("inf"), float("nan")):
            shape = {"type": "LineString", "coordinates": [[0, 0], [value, 0]]}
            self.assertIsNone(indexer.process_geometry(shape))
