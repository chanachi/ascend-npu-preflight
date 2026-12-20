"""Read-only Ascend inventory and exact baseline comparison (Python 3.9+)."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys

UNKNOWN = "UNKNOWN"
MAX_BYTES = 65536
FIELDS = ("soc", "revision", "driver", "firmware", "toolkit")
VERSION = re.compile(
    r"[0-9]{1,5}(?:[.-](?:[0-9]{1,6}|(?:RC|SPC|alpha|beta|T)[0-9]{1,5})){1,8}",
    re.ASCII | re.IGNORECASE,
)
PATTERNS = {
    "soc": re.compile(r"Ascend[0-9]{3,4}[A-Z0-9]{0,6}"),
    "revision": re.compile(r"V[0-9]{1,3}(?:\.[0-9]{1,3})?"),
    "driver": VERSION,
    "firmware": VERSION,
    "toolkit": VERSION,
}
SMI_PATHS = tuple(Path(p) / "npu-smi" for p in (
    "/usr/local/sbin", "/usr/local/bin", "/usr/bin",
))
CODES = {"MATCH": 0, "INVALID_INPUT": 2, "INCOMPLETE": 3,
         "RECHECK": 4, "CONFLICT": 5, "INVENTORY_ONLY": 6}


def read_text(path):
    """Read a small local regular file. Never source an installation script."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError
    return data.decode("utf-8")


def unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def load_object(path, fields):
    data = json.loads(read_text(path), object_pairs_hook=unique_keys)
    if (not isinstance(data, dict) or set(data) != set(fields)
            or any(not isinstance(v, str) for v in data.values())):
        raise ValueError
    return data


def load_baseline(path):
    data = load_object(path, FIELDS)
    if any(not PATTERNS[k].fullmatch(v) for k, v in data.items()):
        raise ValueError
    return data


def field(text, key, separator=":"):
    values = []
    for line in text.splitlines():
        label, sep, value = line.partition(separator)
        if sep and label.strip() == key:
            values.append(value.strip())
    return values[0] if len(values) == 1 else UNKNOWN


def parse(board, chip, toolkit, device, chip_id):
    # A board may also expose a controller chip. Never use its firmware as NPU firmware.
    if field(board, "NPU ID") != str(device):
        board = ""
    if (field(chip, "NPU ID") != str(device)
            or field(chip, "Chip ID") != str(chip_id)
            or field(chip, "Chip Type") != "Ascend"):
        chip = ""
    name = field(chip, "Chip Name")
    observed = {
        "soc": name if name.startswith("Ascend") else "Ascend" + name,
        "revision": field(chip, "Chip Version"),
        "driver": field(board, "Software Version"),
        "firmware": field(board, "Firmware Version"),
        "toolkit": field(toolkit, "version", "="),
    }
    for key, value in observed.items():
        if not PATTERNS[key].fullmatch(value):
            observed[key] = UNKNOWN
    pair = field(board, "Compatibility")
    return observed, pair if pair in ("OK", "NOK") else UNKNOWN


def query(executable, device, chip_id=None):
    if executable is None:
        return ""
    args = [str(executable), "info", "-t", "board", "-i", str(device)]
    if chip_id is not None:
        args.extend(["-c", str(chip_id)])
    try:
        result = subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=5, check=True, shell=False,
        )
        if len(result.stdout) <= MAX_BYTES:
            return result.stdout.decode("utf-8")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return ""


def toolkit_info(explicit=None):
    try:
        if explicit is not None:
            return read_text(explicit)
        arch = platform.machine()
        if arch not in ("aarch64", "x86_64"):
            return ""
        files = set()
        for root in (Path("/usr/local/Ascend"), Path.home() / "Ascend"):
            for layout in ("ascend-toolkit/latest", "cann", "cann/latest"):
                info = root / layout / (arch + "-linux") / "ascend_toolkit_install.info"
                try:
                    files.add(info.resolve(strict=True))
                except FileNotFoundError:
                    continue
        if len(files) == 1:
            return read_text(files.pop())
    except (OSError, ValueError, RuntimeError):
        pass
    return ""


def collect(device, chip_id, info):
    if sys.platform != "linux":
        raise ValueError
    exe = next((p for p in SMI_PATHS if p.is_file() and os.access(p, os.X_OK)), None)
    return parse(query(exe, device), query(exe, device, chip_id),
                 toolkit_info(info), device, chip_id)


def assess(observed, pair, baseline, source):
    missing = [k for k in FIELDS if observed[k] == UNKNOWN]
    changed = [k for k in FIELDS if baseline and k not in missing
               and observed[k] != baseline[k]]
    if pair == UNKNOWN:
        missing.append("driver_firmware")
    if pair == "NOK":
        status = "CONFLICT"
    elif missing:
        status = "INCOMPLETE"
    elif changed:
        status = "RECHECK"
    elif baseline is None:
        status = "INVENTORY_ONLY"
    else:
        status = "MATCH"
    digest = UNKNOWN
    if UNKNOWN not in observed.values():
        encoded = json.dumps(observed, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode("ascii")).hexdigest()
    return {
        "source": source, "status": status, "observed": observed,
        "driver_firmware": pair, "missing": missing, "changed": changed,
        "inventory_sha256": digest, "runtime": "NOT VERIFIED",
        "inference": "NOT VERIFIED",
    }


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default error can include private paths or user-provided text.
        self.exit(2, "INVALID_INPUT (see --help)\n")


def main(argv=None):
    cli = Parser(description=__doc__, allow_abbrev=False)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--sample", type=Path, help="offline JSON with board, chip, toolkit")
    source.add_argument("--device", type=int, help="Linux NPU ID for live queries")
    cli.add_argument("--chip", type=int, help="chip ID, default 0 for a live device")
    cli.add_argument("--toolkit-info", type=Path, help="explicit ascend_toolkit_install.info")
    cli.add_argument("--baseline", type=Path, help="exact five-field JSON inventory")
    cli.add_argument("--json", action="store_true", help="machine-readable output")
    args = cli.parse_args(argv)
    try:
        expected = load_baseline(args.baseline) if args.baseline else None
        if args.sample:
            if args.chip is not None or args.toolkit_info is not None:
                raise ValueError
            sample = load_object(args.sample, ("board", "chip", "toolkit"))
            observed, pair = parse(**sample, device=0, chip_id=0)
            mode = "offline"
        else:
            chip_id = args.chip if args.chip is not None else 0
            if not (0 <= args.device <= 65535 and 0 <= chip_id <= 65535):
                raise ValueError
            observed, pair = collect(args.device, chip_id, args.toolkit_info)
            mode = "device"
        report = assess(observed, pair, expected, mode)
    except (OSError, ValueError, RecursionError):
        report = {"status": "INVALID_INPUT"}
    if args.json:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        print(report["status"])
        if "observed" in report:
            print("source=" + report["source"], "driver_firmware=" + pair)
            print(" ".join(f"{k}={v}" for k, v in observed.items()))
            for key in ("missing", "changed"):
                if report[key]:
                    print(key + "=" + ",".join(report[key]))
            print("inventory_sha256=" + report["inventory_sha256"])
            print("runtime=NOT VERIFIED  inference=NOT VERIFIED")
    return CODES[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
