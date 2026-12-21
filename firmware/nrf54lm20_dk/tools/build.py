"""Build using the already installed, matching Nordic SDK/toolchain pair."""
import argparse
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=Path(r"C:\ncs\v3.4.0"))
    parser.add_argument("--toolchain", type=Path,
                        default=Path(r"C:\ncs\toolchains\dcbdc366a1"))
    parser.add_argument("--edge-ai-addon", type=Path,
                        default=Path(r"C:\ncs\downloads\sdk-edge-ai-2.3.0"))
    args = parser.parse_args()
    sdk, toolchain = args.sdk.resolve(), args.toolchain.resolve()
    edge_ai_addon = args.edge_ai_addon.resolve()
    if not (edge_ai_addon / "zephyr/module.yml").is_file():
        raise FileNotFoundError(f"Edge AI Add-on module not found: {edge_ai_addon}")
    manifest = json.loads((toolchain / "environment.json").read_text(encoding="utf-8"))
    env = os.environ.copy()
    for entry in manifest["env_vars"]:
        if entry["type"] == "relative_paths":
            value = os.pathsep.join(str(toolchain / item) for item in entry["values"])
            if entry.get("existing_value_treatment") == "prepend_to" and env.get(entry["key"]):
                value += os.pathsep + env[entry["key"]]
        else:
            value = entry["value"]
        env[entry["key"]] = value
    env["ZEPHYR_BASE"] = str(sdk / "zephyr")
    env["PYTHONIOENCODING"] = "utf-8"
    python = toolchain / "opt/bin/python.exe"
    subprocess.run([
        str(python), "-m", "west", "build", "-b", "nrf54lm20dk/nrf54lm20b/cpuapp",
        "-d", str(ROOT / "build"), str(ROOT),
        "--" , f"-DZEPHYR_EXTRA_MODULES={edge_ai_addon}",
    ], cwd=sdk, env=env, check=True)


if __name__ == "__main__":
    main()
