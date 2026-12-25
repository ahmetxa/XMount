import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PIKO_REPO = os.environ.get("PIKO_REPO", "ahmetxa/piko")
PIKO_REPOSITORY = f"https://github.com/{PIKO_REPO}.git"
PIKO_BRANCH = os.environ.get("PIKO_BRANCH", "x-lite")
XLITE_CONSTANTS = (
    "patches/src/main/kotlin/app/crimera/patches/newx/utils/Constants.kt"
)
BUNDLE_NAME = "XMount"
BUNDLE_DESCRIPTION = "X patches based on Piko, with root mount support"


@dataclass(frozen=True)
class PikoBuild:
    commit: str
    supported_versions: frozenset[str]
    patches_list: dict[str, Any]


def get_supported_versions(constants: str) -> frozenset[str]:
    """Return the X-Lite app versions supported by the checked-out Piko source."""
    versions = frozenset(
        re.findall(r'AppTarget\(\s*version\s*=\s*"([^"]+)"', constants)
    )
    if not versions:
        raise ValueError("Could not find X-Lite compatible app versions in Piko")
    return versions


def pre_build_cleanup(piko_directory: Path) -> None:
    """Remove Instagram, Twitter, and legacy patches/extensions before building."""
    # Remove non-NewX patch source packages
    for path in [
        piko_directory / "patches/src/main/kotlin/app/crimera/patches/instagram",
        piko_directory / "patches/src/main/kotlin/app/crimera/patches/twitter",
        piko_directory / "patches/src/main/kotlin/app/revanced",
        piko_directory / "patches/src/test/kotlin/app/crimera/patches/instagram",
        piko_directory / "patches/src/test/kotlin/app/crimera/patches/twitter",
    ]:
        if path.exists():
            shutil.rmtree(path)

    # Remove non-NewX extension modules
    for path in [
        piko_directory / "extensions/instagram",
        piko_directory / "extensions/twitter",
    ]:
        if path.exists():
            shutil.rmtree(path)

    for path in [
        piko_directory / "patches/src/main/kotlin/app/morphe/patches/all/misc/updates/DisablePlayStoreUpdates.kt",
    ]:
        if path.exists():
            path.unlink()

    # Keep twitter/bringbacktwitter assets for Bring back twitter patch
    twitter_res = piko_directory / "patches/src/main/resources/twitter"
    if twitter_res.exists():
        for item in twitter_res.iterdir():
            if item.name != "bringbacktwitter":
                if item.is_dir():
                    shutil.rmtree(item)
                else:
                    item.unlink()

    addresources_dir = piko_directory / "patches/src/main/resources/addresources"
    if addresources_dir.exists():
        for res_name in ("instagram", "twitter"):
            for matched in addresources_dir.glob(f"*/{res_name}"):
                if matched.is_dir():
                    shutil.rmtree(matched)

    build_script_path = piko_directory / "patches/build.gradle.kts"
    if build_script_path.is_file():
        build_script = build_script_path.read_text(encoding="utf-8")
        cleaned = re.sub(
            r'^\s*dependsOn\(":extensions:instagram:generateRecommendedFlags"\)\r?\n',
            "",
            build_script,
            flags=re.MULTILINE,
        )
        cleaned = re.sub(
            r'^\s*from\(rootProject\.file\("docs/mappings/recommended_flags"\)\)\s*\{[^}]*\}\r?\n',
            "",
            cleaned,
            flags=re.MULTILINE,
        )
        cleaned = re.sub(
            r'^\s*from\(rootProject\.file\("extensions/instagram/[^"]*"\)\)\s*\{[^}]*\}\r?\n',
            "",
            cleaned,
            flags=re.MULTILINE,
        )
        if cleaned != build_script:
            build_script_path.write_text(cleaned, encoding="utf-8")


def set_project_version(piko_directory: Path, version: str) -> None:
    """Set the version only in the temporary Piko checkout used for a build."""
    properties_path = piko_directory / "gradle.properties"
    lines = properties_path.read_text(encoding="utf-8").splitlines(keepends=True)
    version_indexes = [
        index
        for index, line in enumerate(lines)
        if re.match(r"^\s*version\s*=", line)
    ]
    if len(version_indexes) != 1:
        raise ValueError("Piko gradle.properties must contain exactly one version")

    lines[version_indexes[0]] = f"version = {version}\n"
    properties_path.write_text("".join(lines), encoding="utf-8")


def set_bundle_identity(piko_directory: Path) -> None:
    build_script_path = piko_directory / "patches/build.gradle.kts"
    build_script = build_script_path.read_text(encoding="utf-8")
    about_blocks = list(re.finditer(r"^\s*about\s*\{[^}]*\}", build_script, re.MULTILINE))
    if len(about_blocks) != 1:
        raise ValueError("Piko patches/build.gradle.kts must contain exactly one about block")

    about = about_blocks[0].group(0)
    for field, value in (("name", BUNDLE_NAME), ("description", BUNDLE_DESCRIPTION)):
        about, count = re.subn(
            rf'^(\s*){field}\s*=\s*".*"$',
            lambda match: f'{match.group(1)}{field} = "{value}"',
            about,
            flags=re.MULTILINE,
        )
        if count != 1:
            raise ValueError(f"Piko about block must contain exactly one {field}")

    start, end = about_blocks[0].span()
    build_script_path.write_text(build_script[:start] + about + build_script[end:], encoding="utf-8")


def build_piko_patches(
    patch_version: str, output: str | None = None
) -> PikoBuild:
    if output is None:
        output = f"bins/patches-{patch_version}.mpp"
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if patch_version.startswith("v"):
        raise ValueError("patch_version must not include the leading v")

    with tempfile.TemporaryDirectory(prefix="piko-") as temporary_directory:
        piko_directory = Path(temporary_directory) / "piko"

        subprocess.run(
            [
                "git",
                "clone",
                "--depth",
                "1",
                "--branch",
                PIKO_BRANCH,
                PIKO_REPOSITORY,
                str(piko_directory),
            ],
            check=True,
        )

        supported_versions = get_supported_versions(
            (piko_directory / XLITE_CONSTANTS).read_text()
        )

        pre_build_cleanup(piko_directory)
        set_project_version(piko_directory, patch_version)
        set_bundle_identity(piko_directory)

        gradlew = "gradlew.bat" if os.name == "nt" else "./gradlew"
        subprocess.run(
            [gradlew, "clean", "buildAndroid", "generatePatchesList"],
            cwd=piko_directory,
            env=os.environ.copy(),
            check=True,
        )

        artifacts_directory = piko_directory / "patches" / "build" / "libs"
        artifact = artifacts_directory / f"patches-{patch_version}.mpp"
        if not artifact.is_file():
            raise FileNotFoundError(
                f"Piko did not produce the expected artifact {artifact.name}"
            )

        patches_list_path = piko_directory / "patches-list.json"
        if not patches_list_path.is_file():
            raise FileNotFoundError(
                f"Piko did not produce the expected {patches_list_path.name}"
            )

        patches_list = json.loads(patches_list_path.read_text(encoding="utf-8"))
        if not isinstance(patches_list, dict) or not isinstance(
            patches_list.get("patches"), list
        ):
            raise ValueError(
                f"Piko produced an invalid {patches_list_path.name} payload"
            )
        patches_list["version"] = patch_version

        shutil.copy2(artifact, output_path)

        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=piko_directory,
            check=True,
            capture_output=True,
            text=True,
        )

    return PikoBuild(
        commit=commit.stdout.strip(),
        supported_versions=supported_versions,
        patches_list=patches_list,
    )
