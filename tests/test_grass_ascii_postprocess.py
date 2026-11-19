import json
import tempfile
import unittest
from pathlib import Path

from scripts.grass_ascii_postprocess import RasterError, read_ascii, summarize, write_new_json


class PostprocessTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        header = "north: 2\nsouth: 0\neast: 2\nwest: 0\nrows: 2\ncols: 2\n"
        inputs = {
            "dem.asc": "1 2\n* 4\n",
            "basin.asc": "2 2\n2 4\n",
            "flow.asc": "1 2\n3 4\n",
            "accumulation.asc": "-1 -2\n-3 -4\n",
        }
        rasters = {}
        for name, values in inputs.items():
            path = root / name
            path.write_text(header + values, encoding="ascii")
            rasters[name] = read_ascii(path)
        self.dem = rasters["dem.asc"]
        self.basin = rasters["basin.asc"]
        self.flow = rasters["flow.asc"]
        self.accum = rasters["accumulation.asc"]

    def tearDown(self):
        self.temporary.cleanup()

    def test_mask_units_and_negative_warning(self):
        result = summarize(self.dem, self.basin, self.flow, self.accum)
        self.assertEqual(result["grid"]["dem_valid_cells"], 3)
        self.assertEqual(result["mask_policy"]["flow_valid_cells_before_mask"], 4)
        self.assertEqual(result["mask_policy"]["flow_valid_cells_after_mask"], 3)
        self.assertEqual(result["accumulation"]["negative_cells_after_mask"], 3)
        self.assertIsNone(result["flow_length"]["design_longest_flow_length"])
        self.assertTrue(all(row["area"] is None for row in result["basins"]))
        self.assertTrue(any("negative accumulation" in warning for warning in result["warnings"]))

    def test_strict_token_count(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.asc"
            path.write_text("north: 1\nsouth: 0\neast: 2\nwest: 0\nrows: 1\ncols: 2\n1\n", encoding="ascii")
            with self.assertRaisesRegex(RasterError, "token count"):
                read_ascii(path)

    def test_fractional_dimensions_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for index, invalid in enumerate(("1.5", "1.0", "1e0")):
                with self.subTest(invalid=invalid):
                    path = Path(folder) / f"invalid-{index}.asc"
                    path.write_text(f"north: 1\nsouth: 0\neast: 2\nwest: 0\nrows: {invalid}\ncols: 2\n1 2\n", encoding="ascii")
                    with self.assertRaisesRegex(RasterError, "positive integer"):
                        read_ascii(path)

    def test_nodata_comparison_does_not_collapse_large_decimal_tokens(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "precise-nodata.asc"
            path.write_text(
                "ncols 1\nnrows 1\nxllcorner 0\nyllcorner 0\ncellsize 1\nNODATA_value 9007199254740992\n9007199254740993\n",
                encoding="ascii",
            )
            self.assertIsNotNone(read_ascii(path).values[0])

    def test_numeric_nodata_sentinel_equivalence(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nodata.asc"
            path.write_text(
                "ncols 2\nnrows 1\nxllcorner 0\nyllcorner 0\ncellsize 1\nNODATA_value -9999\n-9999.0 2\n",
                encoding="ascii",
            )
            raster = read_ascii(path)
            self.assertEqual(raster.values, (None, 2.0))

    def test_nonfinite_nodata_sentinel_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nodata.asc"
            path.write_text(
                "ncols 1\nnrows 1\nxllcorner 0\nyllcorner 0\ncellsize 1\nNODATA_value NaN\n1\n",
                encoding="ascii",
            )
            with self.assertRaisesRegex(RasterError, "finite"):
                read_ascii(path)

    def test_existing_output_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.json"
            path.write_text("existing", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                write_new_json(path, {"x": 1})
            self.assertEqual(path.read_text(encoding="utf-8"), "existing")

    def test_nonconforming_basin_id_is_refused(self):
        bad_values = list(self.basin.values)
        bad_values[next(i for i, value in enumerate(bad_values) if value is not None)] = 3.0
        bad_basin = type(self.basin)(
            self.basin.path, self.basin.raw_sha256, self.basin.rows, self.basin.cols,
            self.basin.north, self.basin.south, self.basin.east, self.basin.west,
            tuple(bad_values),
        )
        with self.assertRaisesRegex(RasterError, "positive even"):
            summarize(self.dem, bad_basin, self.flow, self.accum)


if __name__ == "__main__":
    unittest.main()
