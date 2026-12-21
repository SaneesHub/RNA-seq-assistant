"""Stage local-only documentation and a checksum-verified Mermaid bundle."""

import base64
import hashlib
import os
import shutil
import tarfile
import urllib.request
from pathlib import Path

INTEGRITY = (
    "V6K3C8EBdEsPFZXSKMJe6ppQOENxuHARr9GvHX4hh47lAbhMRD9qf4oEK7LoaRQxULMa80/qt5gHO73aCleBBg=="
)
URL = "https://registry.npmjs.org/mermaid/-/mermaid-11.17.2.tgz"


def stage() -> None:
    """Copy only documentation and public manifest files to the build directory."""
    cache = Path(os.environ["RNA_HOME"]) / "mermaid-11.17.2.tgz"
    if not cache.exists():
        with urllib.request.urlopen(URL, timeout=90) as response:
            data = response.read()
        if hashlib.sha512(data).digest() != base64.b64decode(INTEGRITY):
            raise ValueError("Invalid Mermaid download")
        cache.write_bytes(data)
    if hashlib.sha512(cache.read_bytes()).digest() != base64.b64decode(INTEGRITY):
        raise ValueError("Invalid cached Mermaid archive")
    dest = Path(".runtime/handbook")
    shutil.copytree("docs", dest / "docs", dirs_exist_ok=True)
    for name in (
        "M0-SAMPLES.tsv",
        "M0-local.config",
        "M0-results/fastq.sha256",
        "M0-results/images-six.txt",
        "M0-results/R-session.txt",
        "M0-results/multiqc_software_versions.txt",
    ):
        (dest / name).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(name, dest / name)
    (dest / "index.md").write_text(
        Path("docs/index.md")
        .read_text()
        .replace("](architecture/", "](docs/architecture/")
        .replace("](learning/", "](docs/learning/")
        .replace("](environment.md", "](docs/environment.md")
        .replace("](core.md", "](docs/core.md")
        .replace("](science.md", "](docs/science.md")
        .replace("](../PROGRESS.ru.md", "](PROGRESS.ru.md")
    )
    with tarfile.open(cache) as tar:
        for name in ("dist/mermaid.min.js", "LICENSE"):
            stream = tar.extractfile("package/" + name)
            if stream is None:
                raise ValueError("Missing Mermaid file")
            (dest / ("mermaid-" + name if name == "LICENSE" else "mermaid.min.js")).write_bytes(
                stream.read()
            )


if __name__ == "__main__":
    stage()
