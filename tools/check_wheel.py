"""Check the package metadata and replay a trace from a built wheel."""

import argparse
import re
import subprocess
import tempfile
import tomllib
from email.message import Message
from email.parser import BytesParser
from pathlib import Path
from shutil import which
from zipfile import ZipFile

SMOKE = """
import os
from importlib.util import find_spec
from pathlib import Path

os.environ["PATH"] = ""
import quint_connect
import quint_connect._native

assert find_spec("hypothesis") is None

Path("trace.itf.json").write_bytes(
    b'{"vars":["n"],"states":[{"n":true,"mbt::actionTaken":"init","mbt::nondetPicks":{}}]}'
)

class Driver:
    def step(self, action):
        assert action.name == "init"

    def observe(self):
        return True

quint_connect.replay("trace.itf.json", Driver, state_path=("n",))
"""


def check_metadata(wheel: Path) -> None:
    """Check the ABI tag and distribution metadata before installing the wheel."""
    with ZipFile(wheel) as archive:
        (path,) = (
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        metadata = BytesParser().parsebytes(archive.read(path))
        license_file = f"{path.rsplit('/', 1)[0]}/licenses/LICENSE"
        requirements = metadata["Requires-Python"]
        if (
            metadata["License-Expression"] != "Apache-2.0"
            or requirements is None
            or {bound.strip() for bound in requirements.split(",")}
            != {">=3.14", "<3.16"}
        ):
            message = f"unexpected license or Python version metadata in {wheel.name}"
            raise ValueError(message)
        if license_file not in archive.namelist():
            message = f"missing license in {wheel.name}"
            raise ValueError(message)
        _check_optional_dependencies(metadata, wheel)
        if (
            "-cp314-abi3-" not in wheel.name
            or "quint_connect/py.typed" not in archive.namelist()
        ):
            message = f"unexpected ABI or missing type marker in {wheel.name}"
            raise ValueError(message)


def _check_optional_dependencies(metadata: Message, wheel: Path) -> None:
    manifest = Path(__file__).resolve().parents[1] / "pyproject.toml"
    project = tomllib.loads(manifest.read_text(encoding="utf-8"))["project"]
    extras = project.get("optional-dependencies", {})
    expected = sorted(
        (extra, requirement)
        for extra, requirements in extras.items()
        for requirement in requirements
    )
    actual = []
    for dependency in metadata.get_all("Requires-Dist", []):
        requirement, _, marker = dependency.partition(";")
        match = re.fullmatch(r"""extra\s*==\s*(['"])([a-z0-9-]+)\1""", marker.strip())
        if match is None:
            message = f"dependency requires an extra in {wheel.name}: {dependency}"
            raise ValueError(message)
        actual.append((match[2], requirement.strip()))

    if (
        sorted(metadata.get_all("Provides-Extra", [])) != sorted(extras)
        or sorted(actual) != expected
    ):
        message = f"unexpected optional dependency metadata in {wheel.name}"
        raise ValueError(message)


def check_wheel(wheel: Path) -> None:
    """Exercise a single installed distribution on both Python versions."""
    wheel = wheel.resolve()
    check_metadata(wheel)
    launcher = which("uv")
    if launcher is None:
        message = "uv is required to create isolated wheel test environments"
        raise FileNotFoundError(message)
    executable = Path(launcher).resolve()
    with tempfile.TemporaryDirectory(prefix="quint-wheel-") as directory:
        for version in ("3.14", "3.15"):
            # A local wheel is the sole package installed in each isolated environment.
            subprocess.run(  # noqa: S603 - Installs a local wheel into an isolated venv.
                [
                    str(executable),
                    "run",
                    "--offline",
                    "--isolated",
                    "--no-project",
                    "--python",
                    version,
                    "--with",
                    str(wheel),
                    "python",
                    "-I",
                    "-c",
                    SMOKE,
                ],
                cwd=directory,
                check=True,
            )


def main() -> None:
    """Read the wheel path and run all release smoke checks."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    args = parser.parse_args()
    check_wheel(args.wheel)


if __name__ == "__main__":
    main()
