"""Synthetic fixtures only. No hardware, network or installed toolkit required."""

import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ascend_preflight as app

SAMPLES = Path(__file__).resolve().parents[1] / "examples"
BASE = SAMPLES / "baseline.json"
GOOD = SAMPLES / "complete.json"


def run(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = app.main([str(arg) for arg in args] + ["--json"])
    return code, json.loads(output.getvalue())


class PreflightTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.temp = Path(folder.name)
        self.source = json.loads(GOOD.read_text(encoding="utf-8"))

    def sample(self):
        file = self.temp / "test.json"
        file.write_text(json.dumps(self.source), encoding="utf-8")
        return run("--sample", file, "--baseline", BASE)

    def test_full_inventory_is_only_an_offline_match(self):
        with patch.object(app, "collect", side_effect=AssertionError):
            code, report = self.sample()
        self.assertEqual((code, report["source"], report["status"]), (0, "offline", "MATCH"))
        self.assertEqual(report["observed"], json.loads(BASE.read_text(encoding="utf-8")))
        self.assertEqual(len(report["inventory_sha256"]), 64)
        self.assertEqual(report["runtime"], "NOT VERIFIED")
        self.assertEqual(report["inference"], "NOT VERIFIED")

    def test_missing_firmware(self):
        code, report = run("--sample", SAMPLES / "missing.json", "--baseline", BASE)
        self.assertEqual((code, report["status"], report["missing"]), (3, "INCOMPLETE", ["firmware"]))
        self.assertEqual(report["observed"]["firmware"], "UNKNOWN")
        self.assertEqual(report["inventory_sha256"], "UNKNOWN")

    def test_changed_firmware(self):
        code, report = run("--sample", SAMPLES / "changed.json", "--baseline", BASE)
        self.assertEqual((code, report["status"], report["changed"]), (4, "RECHECK", ["firmware"]))
        self.assertNotEqual(report["inventory_sha256"], self.sample()[1]["inventory_sha256"])

    def test_missing_and_changed_are_both_visible(self):
        self.source["toolkit"] = ""
        self.source["chip"] = self.source["chip"].replace("V9", "V8")
        code, report = self.sample()
        self.assertEqual((code, report["missing"], report["changed"]), (3, ["toolkit"], ["revision"]))

    def test_inventory_without_baseline(self):
        code, report = run("--sample", GOOD)
        self.assertEqual((code, report["status"]), (6, "INVENTORY_ONLY"))

    def test_conflict_overrides_exact_version_match(self):
        self.source["board"] = self.source["board"].replace("OK", "NOK")
        code, report = self.sample()
        self.assertEqual((code, report["status"]), (5, "CONFLICT"))

    def test_unknown_pair_never_matches(self):
        self.source["board"] = self.source["board"].replace("OK", "NOT SUPPORT")
        code, report = self.sample()
        self.assertEqual((code, report["missing"]), (3, ["driver_firmware"]))

    def test_device_or_chip_mismatch(self):
        for key, original, replacement in (
            ("board", "NPU ID : 0", "NPU ID : 1"),
            ("chip", "Chip ID : 0", "Chip ID : 1"),
            ("chip", "Chip Type : Ascend", "Chip Type : MCU"),
        ):
            with self.subTest(key=key, field=original):
                saved = self.source[key]
                self.source[key] = saved.replace(original, replacement)
                self.assertEqual(self.sample()[0], 3)
                self.source[key] = saved

    def test_duplicate_fields_are_ambiguous(self):
        self.source["board"] += "\nSoftware Version : 99.1.0"
        self.source["toolkit"] += "\nversion=99.0.2"
        self.assertEqual(self.sample()[1]["missing"], ["driver", "toolkit"])

    def test_private_data_never_echoed(self):
        marker = "NOT_FOR_OUTPUT"
        self.source["board"] += f"\nSerial Number : {marker}\nHost : {marker}"
        self.source["chip"] += f"\nDie ID : {marker}"
        self.source["toolkit"] = f"version=99.3.0/{marker}\npath=/{marker}"
        code, report = self.sample()
        self.assertEqual(code, 3)
        self.assertNotIn(marker, json.dumps(report))
        self.assertNotIn(marker, str(run("--sample", self.temp / marker)))

    def test_invalid_input_and_duplicate_keys(self):
        bad = self.temp / "bad.json"
        for data in ('{"board":"","board":"","chip":"","toolkit":""}', "[]", "{", "x" * 65537):
            bad.write_text(data, encoding="utf-8")
            self.assertEqual(run("--sample", bad), (2, {"status": "INVALID_INPUT"}))
        self.assertEqual(run("--sample", GOOD, "--baseline", GOOD)[0], 2)
        self.assertEqual(run("--sample", GOOD, "--chip", 1)[0], 2)

    def test_fixed_read_only_commands_and_error_handling(self):
        with patch.object(app.subprocess, "run") as runner:
            runner.return_value.stdout = b"example"
            self.assertEqual(app.query(app.SMI_PATHS[0], 3, 1), "example")
            args, kwargs = runner.call_args
            self.assertEqual(args[0], [str(app.SMI_PATHS[0]), "info", "-t", "board",
                                       "-i", "3", "-c", "1"])
            self.assertFalse(kwargs["shell"])
            self.assertEqual(kwargs["timeout"], 5)
            for failure in (PermissionError(), subprocess.TimeoutExpired("mock", 5),
                            subprocess.CalledProcessError(1, "mock")):
                runner.side_effect = failure
                self.assertEqual(app.query(app.SMI_PATHS[0], 0), "")

    def test_fake_device_and_explicit_install_record(self):
        info = self.temp / "ascend_toolkit_install.info"
        info.write_text(self.source["toolkit"], encoding="utf-8")
        with patch.object(app.sys, "platform", "linux"), patch.object(app, "SMI_PATHS", ()), \
                patch.object(app, "query", side_effect=[self.source["board"], self.source["chip"]]):
            code, report = run("--device", 0, "--toolkit-info", info, "--baseline", BASE)
        self.assertEqual((code, report["source"]), (0, "device"))
        self.assertEqual(report["runtime"], "NOT VERIFIED")

    def test_invalid_device_never_launches_a_command(self):
        with patch.object(app, "collect", side_effect=AssertionError):
            self.assertEqual(run("--device", -1)[0], 2)
            self.assertEqual(run("--device", 0, "--chip", 65536)[0], 2)


if __name__ == "__main__":
    unittest.main()
