from pathlib import Path
import subprocess
import sys
ROOT = Path(__file__).resolve().parents[1]
out = ROOT / 'build-host'
out.mkdir(exist_ok=True)
wasm = out / 'test_link.wasm'
subprocess.run([sys.executable,'-m','ziglang','cc','-target','wasm32-wasi','-std=c11','-Wall','-Wextra','-Werror','-O2','-Isrc','-Icommon','src/link_core.c','src/n5_mlp8.c','common/link_crc16.c','tests/test_link.c','-lm','-o',str(wasm)],cwd=ROOT,check=True)
subprocess.run(['node',str(ROOT/'tools/run_wasi.cjs'),str(wasm)],check=True)
