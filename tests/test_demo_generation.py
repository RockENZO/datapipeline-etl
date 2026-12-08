import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from make_demo_data import FILES, generate


class DemoGenerationTests(unittest.TestCase):
    def test_preserves_input_created_after_initial_check(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / FILES[0][0]
            open_path = Path.open
            competing_content = '{"features":[]}\n'

            def open_after_competing_writer(path, mode="r", *args, **kwargs):
                if path == destination and mode in {"w", "x"}:
                    with open_path(path, "x", encoding="utf-8") as other_writer:
                        other_writer.write(competing_content)
                return open_path(path, mode, *args, **kwargs)

            with patch.object(Path, "open", open_after_competing_writer):
                with self.assertRaises(FileExistsError):
                    generate(directory)

            self.assertEqual(destination.read_text(encoding="utf-8"), competing_content)
            self.assertEqual(list(Path(directory).iterdir()), [destination])
