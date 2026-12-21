"""Install a hash-verified uv executable without system-wide Python changes."""

import hashlib
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

URL = (
    "https://files.pythonhosted.org/packages/3a/a9/"
    "a83cee9b8cf63e57ce64ba27c77777cc66410e144fd178368f55af1fa18d/"
    "uv-0.8.22-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"
)
SHA = "8efec4ef5acddc35f0867998c44e0b15fc4dace1e4c26d01443871a2fbb04bf6"


def install(target: Path) -> None:
    """Verify the pinned wheel and atomically install its single uv binary."""
    with urllib.request.urlopen(URL, timeout=90) as response:
        wheel = response.read()
    if hashlib.sha256(wheel).hexdigest() != SHA:
        raise SystemExit("uv checksum mismatch. Installation stopped.")
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        (name,) = [item for item in archive.namelist() if item.endswith("/scripts/uv")]
        temporary = target.with_suffix(".new")
        temporary.write_bytes(archive.read(name))
        temporary.chmod(0o755)
        temporary.replace(target)


if __name__ == "__main__":
    install(Path(sys.argv[1]))
