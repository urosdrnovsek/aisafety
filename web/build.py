"""Build the static site using only locked dependencies. Requires Python 3.11+."""

import hashlib
import json
import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path

out = Path("dist")
runtime = Path("node_modules/pyodide")
lock = json.loads((runtime / "pyodide-lock.json").read_text())
out.mkdir(exist_ok=True)
shutil.copytree("public", out, dirs_exist_ok=True)
shutil.copy("LICENSE-MIT", out / "LICENSE-MIT.txt")
for name in (
    "pyodide.js",
    "pyodide.asm.js",
    "pyodide.asm.wasm",
    "python_stdlib.zip",
    "pyodide-lock.json",
):
    shutil.copy(runtime / name, out)
for name in ("fredoka", "nunito", "gaegu"):
    family = "@fontsource" if name == "gaegu" else "@fontsource-variable"
    base = Path("node_modules", family, name)
    weight = "700" if name == "gaegu" else "wght"
    shutil.copy(
        base / "files" / f"{name}-latin-{weight}-normal.woff2", out / f"{name}.woff2"
    )
    shutil.copy(base / "LICENSE", out / f"{name}-license.txt")


def download(url, digest):
    dest = out / url.split("/")[-1]
    if not dest.exists() or hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
        subprocess.run(
            ["curl", "-fsSL", "--retry", "3", url, "-o", str(dest)], check=True
        )
    if hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
        dest.unlink()
        raise ValueError(url)
    return dest


seen = set()


def wheel(name):
    if name in seen:
        return
    seen.add(name)
    p = lock["packages"][name]
    version = json.loads((runtime / "package.json").read_text())["version"]
    download(
        f"https://cdn.jsdelivr.net/pyodide/v{version}/full/" + p["file_name"],
        p["sha256"],
    )
    for dep in p["depends"]:
        wheel(dep)


for package in ["lxml", "charset-normalizer", "cryptography"]:
    wheel(package)

with zipfile.ZipFile(out / "scanner.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for root in ("../cleanroom", "../unseen"):
        src = Path(root, "src")
        for f in sorted(src.rglob("*")):
            if f.suffix in (".py", ".toml"):
                z.write(f, f.relative_to(src))
        z.write(Path(root, "LICENSE"), Path(root).name + "/LICENSE")
    z.write("scanner.py")
    packages = tomllib.loads(Path("../cleanroom/uv.lock").read_text())["package"]
    for name in ("pathspec", "pdfminer-six"):
        item = next(p for p in packages if p["name"] == name)["wheels"][0]
        dest = download(item["url"], item["hash"].removeprefix("sha256:"))
        with zipfile.ZipFile(dest) as whl:
            for file in whl.namelist():
                z.writestr(file, whl.read(file))
        dest.unlink()

# Static servers can run as a different user from the build.
for asset in out.iterdir():
    if asset.is_file():
        asset.chmod(0o644)
out.chmod(0o755)
