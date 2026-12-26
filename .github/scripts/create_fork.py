#!/usr/bin/env python3
"""Configure a side-by-side Telegram X fork in the disposable CI checkout.

The project deliberately keeps its Java/Kotlin namespace stable and obtains the
Android application ID and display name from local.properties. This script only
changes that CI-only properties file; it never rewrites source package names,
the Gradle namespace, manifests, or resources.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from pathlib import Path


ORIGINAL_APP_ID = "org.thunderdog.challegram"
SOURCE_NAMESPACE = "org.thunderdog.challegram"
APP_ID_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$")
PROPERTY_KEY_RE = re.compile(r"^(?P<prefix>\s*)(?P<key>[A-Za-z0-9_.-]+)(?P<sep>\s*[=:]\s*).*$")


def fail(message: str) -> None:
    raise SystemExit(f"create_fork.py: error: {message}")


def validate_app_id(app_id: str) -> None:
    if not APP_ID_RE.fullmatch(app_id):
        fail(
            "fork app ID must contain at least two lowercase Java-style package "
            "segments and may contain only lowercase letters, digits, and underscores"
        )
    if app_id == ORIGINAL_APP_ID:
        fail("fork app ID must differ from the original application ID")


def validate_label(label: str) -> None:
    if not label.strip():
        fail("fork app label must not be empty")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in label):
        fail("fork app label must not contain control characters or newlines")


def update_properties(path: Path, updates: dict[str, str]) -> None:
    if not path.is_file():
        fail(f"properties file does not exist: {path}")

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    seen: set[str] = set()
    output: list[str] = []
    for line in lines:
        match = PROPERTY_KEY_RE.match(line.rstrip("\r\n"))
        if not match or match.group("key") not in updates:
            output.append(line)
            continue
        key = match.group("key")
        newline = "\r\n" if line.endswith("\r\n") else "\n"
        output.append(
            f"{match.group('prefix')}{key}{match.group('sep')}{updates[key]}{newline}"
        )
        seen.add(key)

    if output and not output[-1].endswith(("\n", "\r")):
        output[-1] += "\n"
    for key, value in updates.items():
        if key not in seen:
            output.append(f"{key}={value}\n")

    mode = path.stat().st_mode & 0o777
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as temporary:
        temporary_path = Path(temporary.name)
        temporary.writelines(output)
        temporary.flush()
        os.fchmod(temporary.fileno(), mode)
    os.replace(temporary_path, path)


def verify_isolation(source_root: Path) -> None:
    gradle_file = source_root / "app" / "build.gradle.kts"
    manifest_file = source_root / "app" / "src" / "main" / "AndroidManifest.xml"
    if not gradle_file.is_file() or not manifest_file.is_file():
        fail("expected app Gradle file and Android manifest were not found")

    gradle = gradle_file.read_text(encoding="utf-8")
    manifest = manifest_file.read_text(encoding="utf-8")
    if f'namespace = "{SOURCE_NAMESPACE}"' not in gradle:
        fail("the expected source namespace is missing or was changed")
    if "applicationId = config.applicationId" not in gradle:
        fail("the app does not derive applicationId from CI properties")
    if 'resValue("string", "AppName", config.applicationName)' not in gradle:
        fail("the app label is not derived from CI properties")
    if 'android:authorities="${applicationId}' not in manifest:
        fail("manifest providers are not application-ID scoped")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=Path.cwd())
    parser.add_argument("--properties", type=Path, default=Path("local.properties"))
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--app-label", required=True)
    parser.add_argument(
        "--google-services-file",
        type=Path,
        help="CI-only Firebase configuration registered for the fork package",
    )
    args = parser.parse_args()

    source_root = args.source_root.resolve()
    properties = args.properties
    if not properties.is_absolute():
        properties = source_root / properties
    app_id = args.app_id.strip()
    label = args.app_label.strip()
    validate_app_id(app_id)
    validate_label(label)
    verify_isolation(source_root)

    google_services_file: Path | None = args.google_services_file
    if google_services_file is not None:
        if not google_services_file.is_absolute():
            google_services_file = source_root / google_services_file
        if not google_services_file.is_file():
            fail(f"fork google-services file does not exist: {google_services_file}")
        try:
            google_services = json.loads(google_services_file.read_text(encoding="utf-8"))
            packages = {
                client["client_info"]["android_client_info"]["package_name"]
                for client in google_services["client"]
            }
        except (KeyError, TypeError, ValueError) as error:
            fail(f"invalid fork google-services JSON: {error}")
        if app_id not in packages:
            fail(
                f"fork google-services JSON has no client for {app_id}; "
                f"found {sorted(packages)}"
            )

    updates = {
        "app.id": app_id,
        "app.name": label,
        "app.file": app_id,
        # A fork-specific Firebase file enables independent push messaging.
        # Without one, experimental mode disables the original package's
        # Firebase configuration rather than accidentally sharing its identity.
        "app.experimental": "false" if google_services_file else "true",
    }
    if google_services_file:
        updates["google_services.file"] = google_services_file.name
    update_properties(properties, updates)

    configured = properties.read_text(encoding="utf-8")
    for key, value in updates.items():
        if not re.search(rf"(?m)^\s*{re.escape(key)}\s*=\s*{re.escape(value)}\s*$", configured):
            fail(f"failed to verify {key} in {properties}")

    print(f"Configured CI fork: app.id={app_id}, app.name={label}")
    print(f"Preserved source namespace: {SOURCE_NAMESPACE}")


if __name__ == "__main__":
    main()
