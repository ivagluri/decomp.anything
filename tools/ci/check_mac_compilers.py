"""Compare installed period compilers to the outputs captured on x86-64 Linux.

For GBA compare agbcc's assembly before the external Arm GNU assembler runs.
Use relative names on both hosts so debug and file records use the same spelling.
"""

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path

from decompnet import toolchains

CASES = (
    "int f(int a){return a*3+1;}",
    "double f(void){return 3.125;}",
    "float f(float x){return x * 1.3f - 0.1f;}",
    "int f(int *p,int n){int i,r=0;for(i=0;i<n;i++)r+=p[i];return r;}",
)


def main() -> None:
    expected = Path(__file__).with_name("linux_compilers.sha256").read_text().splitlines()
    actual = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        compilers = ["gcc-2.7.2-kmc", "gcc-2.7.2-psx", "gcc-2.8.1-psx", "agbcc"]
        for tid in compilers:
            (root / tid).symlink_to(toolchains.require(tid).resolve(), target_is_directory=True)
        for source in CASES:
            (root / "func.c").write_text(source + "\n")
            for tid in compilers:
                tc = toolchains.get(tid)
                out = root / (tid + (".s" if tid == "agbcc" else ".o"))
                out.unlink(missing_ok=True)
                cmd = [arg.replace("{tc}", tid) for arg in tc.cc]
                subprocess.run([*cmd, *tc.flags, "func.c", "-o", out.name], cwd=root, check=True,
                               env={**os.environ, "LC_ALL": "C"}, timeout=30)
                digest = hashlib.sha256(out.read_bytes()).hexdigest()
                line = f"{digest}  {out.name}"
                if expected[len(actual):len(actual) + 1] != [line]:
                    raise SystemExit(f"Linux output differs for {source}\nGot {line}")
                actual.append(line)
    if len(expected) != len(actual):
        raise SystemExit("Unexpected number of Linux reference digests")
    print(f"{len(actual)} compiler outputs identical to Linux")


if __name__ == "__main__":
    main()
