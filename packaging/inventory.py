import ctypes
import hashlib
import importlib.metadata as metadata
import json
import platform
import re
import shutil
import sys
from pathlib import Path
from uuid import uuid4

from packaging.requirements import Requirement

from visalyt import __version__


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def distributions():
    pending = ["visalyt-lab", "pyinstaller"]
    done = {}
    while pending:
        package = metadata.distribution(pending.pop())
        name = re.sub(r"[-_.]+", "-", package.metadata["Name"]).lower()
        if name in done:
            continue
        done[name] = package
        if name == "pyinstaller":
            continue  # The bootloader ships. The build tool and its dependency tree do not.
        for value in package.requires or ():
            requirement = Requirement(value)
            if requirement.marker is None or requirement.marker.evaluate({"extra": ""}):
                pending.append(requirement.name)
    return done


def ffmpeg_info():
    import av

    record = {"components": av.library_versions}
    libs = Path(av.__file__).parent.parent / "av.libs"
    candidates = list(libs.glob("*avcodec*.dll"))
    if len(candidates) == 1:
        path = candidates[0]
        library = ctypes.CDLL(str(path))
        for field in ("license", "configuration"):
            abi = getattr(library, f"avcodec_{field}")
            abi.restype = ctypes.c_char_p
            message = abi()
            record[field] = message.decode("utf-8", errors="replace") if message else None
        record["avcodec_sha256"] = digest(path)
    return record


def write_sbom(bundle: Path, packages, ffmpeg):
    components = []
    for item in packages:
        name = re.sub(r"[-_.]+", "-", item["name"]).lower()
        purl = f"pkg:pypi/{name}@{item['version']}"
        components.append({"type": "library", "name": name, "version": item["version"], "purl": purl,
                           "bom-ref": purl})
    for name, parts in ffmpeg["components"].items():
        version = ".".join(map(str, parts))
        component = {"type": "library", "name": name, "group": "FFmpeg", "version": version,
                     "bom-ref": f"ffmpeg:{name}@{version}"}
        if name == "libavcodec" and ffmpeg.get("avcodec_sha256"):
            component["hashes"] = [{"alg": "SHA-256", "content": ffmpeg["avcodec_sha256"]}]
        components.append(component)
    components.append({"type": "platform", "name": "CPython", "version": sys.version.split()[0]})
    record = {
        "$schema": "https://cyclonedx.org/schema/bom-1.6.schema.json",
        "bomFormat": "CycloneDX", "specVersion": "1.6", "serialNumber": f"urn:uuid:{uuid4()}", "version": 1,
        "metadata": {"component": {"type": "application", "name": "Visalyt Lab", "version": __version__},
                     "lifecycles": [{"phase": "post-build"}]},
        "components": components,
    }
    path = bundle.parent / f"VisalytLab-{__version__}-sbom.cdx.json"
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")


def main(bundle: Path):
    notices = bundle / "licenses"
    notices.mkdir(exist_ok=True)
    packages = []
    for name, dist in sorted(distributions().items()):
        if name == "visalyt-lab":
            continue
        declared = dist.metadata.get("License-Expression") or dist.metadata.get("License")
        files = []
        for path in dist.files or ():
            if not any(part.casefold().startswith(("license", "copying", "notice", "copyright"))
                       for part in path.parts):
                continue
            if not any(part.endswith(".dist-info") for part in path.parts) and not path.name.upper().startswith(
                    ("LICENSE", "COPYING", "NOTICE", "COPYRIGHT")):
                continue
            origin = dist.locate_file(path)
            if not origin.is_file() or origin.suffix.lower() not in {"", ".txt", ".md", ".rst", ".html"}:
                continue
            target = notices / name / Path(*[part for part in path.parts if not part.endswith(".dist-info")])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin, target)
            files.append(target.relative_to(bundle).as_posix())
        packages.append({"name": dist.metadata["Name"], "version": dist.version,
                         "declared_license": declared, "notices": sorted(files)})
    shutil.copyfile(Path(__file__).with_name("THIRD-PARTY.md"), bundle / "THIRD-PARTY.md")
    shutil.copyfile(Path(__file__).resolve().parents[1] / "LICENSE", bundle / "LICENSE")
    ffmpeg = ffmpeg_info()
    write_sbom(bundle, packages, ffmpeg)
    manifest = {
        "schema_version": 1, "product": "Visalyt Lab", "version": __version__,
        "python": sys.version.split()[0], "architecture": platform.machine(),
        "packages": packages, "pyav_ffmpeg": ffmpeg,
        "files": {file.relative_to(bundle).as_posix(): digest(file)
                  for file in sorted(bundle.rglob("*")) if file.is_file() and file.name != "build-manifest.json"},
    }
    (bundle / "build-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
