"""List/debug/flash an explicitly selected DK using installed nRF Connect tools."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def device_tool():
    extensions = Path(os.environ["USERPROFILE"]) / ".vscode/extensions"
    candidates = sorted(extensions.glob("nordic-semiconductor.nrf-connect-*-win32-x64"),
                        key=lambda path: path.stat().st_mtime, reverse=True)
    if not candidates:
        raise RuntimeError("nRF Connect for VS Code extension not found")
    package = candidates[0] / "platform/nrfutil"
    target = ROOT / ".tools/nrfutil"
    target.mkdir(parents=True, exist_ok=True)
    for source in (package / "bin/nrfutil-device.exe",
                   package / "lib/nrfutil-device/plugin-probe-worker.exe"):
        dest = target / source.name
        if not dest.exists() or source.stat().st_mtime != dest.stat().st_mtime:
            shutil.copy2(source, dest)
    return target / "nrfutil-device.exe"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["list", "info", "flash", "reset"])
    parser.add_argument("--serial", help="Explicit J-Link serial number; required except list")
    args = parser.parse_args()
    if args.action != "list" and not args.serial:
        parser.error("--serial is required; use 'list' first")
    tool = str(device_tool())
    if args.action == "list":
        command = [tool, "list"]
    elif args.action == "info":
        command = [tool, "device-info", "--serial-number", args.serial]
    elif args.action == "reset":
        command = [tool, "reset", "--serial-number", args.serial]
    else:
        paths = [ROOT / "build/merged.hex", ROOT / "build/nordic_link/zephyr/zephyr.hex",
                 ROOT / "build/zephyr/zephyr.hex"]
        firmware = next((path for path in paths if path.is_file()), None)
        if firmware is None:
            raise RuntimeError("No firmware found. Run tools/build.py first.")
        print(f"Replacing firmware on J-Link {args.serial} with {firmware}", flush=True)
        subprocess.run([
            tool, "program", "--firmware", str(firmware), "--serial-number", args.serial,
            "--options", "chip_erase_mode=ERASE_RANGES_TOUCHED_BY_FIRMWARE,verify=VERIFY_READ",
        ], check=True)
        command = [tool, "reset", "--serial-number", args.serial]
    # No recover, full-chip erase, or automatic selection of an attached board.
    subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
