#!/usr/bin/env python3
"""
mirror_rollback_ota.py – Copy ota.bin onto Pages for a handful of releases
so the panel's web UI can install a *specific* version without hitting
GitHub's release-download CORS wall (issue #104). Also writes the
stable/{native,versions}.json aliases the upstream v2.19 web UI expects.

The panel's "Previous firmware" rollback picker and preview installs work by
having the BROWSER download the .ota.bin (from versions.json's absolute
github.com/.../releases/download/... URL) and re-upload it to the device.
GitHub's release-download redirect does not carry
access-control-allow-origin, so the browser fetch is blocked before it
starts. Normal auto-updates are unaffected: the device fetches its own OTA
directly, and CORS is a browser-only restriction.

Deliberately narrow: every release served this way stops counting toward
the per-device download stats this project also cares about (39b32eb, which
moved binaries OFF Pages for exactly that reason) — so only whichever
releases are passed via --tags are mirrored, not the whole rollback list.
generate_versions_index.py's MAX_ENTRIES (5) already caps how many entries
even exist; this can cover fewer of them than that.

Run AFTER generate_versions_index.py has written firmware/<slug>/
versions.json: this script rewrites the ota.path of any entry whose release
tag is in --tags, and copies the matching
<assets-dir>/<tag>/<slug>.ota.bin release asset (already downloaded for the
history-index build) to firmware/<slug>/history/<tag>/<slug>.ota.bin so that
path resolves. manifest.json is never touched — it drives the device's own
update entity and must keep pointing at the real release asset, preserving
download-count accuracy for every normal install.

Usage:
    python3 community/scripts/mirror_rollback_ota.py \
        --assets-dir release-assets/history \
        --firmware-root community-pages/firmware \
        --tags <tag> [<tag> ...]
    python3 community/scripts/mirror_rollback_ota.py --self-test
"""

import argparse
import json
import os
import re
import shutil
import sys

REPO_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)

SITE_URL = "https://lamiskin.github.io/espcontrol-community-devices"
REPO_URL = "https://github.com/lamiskin/espcontrol-community-devices"

PREFIX = "[mirror_rollback_ota]"

RELEASE_URL_RE = re.compile(
    r"^" + re.escape(REPO_URL) + r"/releases/tag/(?P<tag>.+)$")


def warn(msg):
    print(f"{PREFIX} WARNING: {msg}", file=sys.stderr)


def load_devices(repo_root=None):
    root = repo_root or REPO_ROOT
    path = os.path.join(root, "community", "devices.json")
    with open(path, encoding="utf-8") as f:
        return list(json.load(f).get("devices", []))


def tag_from_release_url(url):
    match = RELEASE_URL_RE.match(str(url or "").strip())
    return match.group("tag") if match else None


def pages_ota_path(slug, tag, site_url=SITE_URL):
    return f"{site_url}/firmware/{slug}/history/{tag}/{slug}.ota.bin"


def mirror_slug(slug, firmware_root, assets_dir, mirror_tags, site_url=SITE_URL):
    """
    Rewrite firmware/<slug>/versions.json in place, mirroring ota.bin for any
    entry whose release tag is in ``mirror_tags``. Returns (changed,
    warnings): ``changed`` is True if the file was rewritten.
    """
    warnings = []
    versions_path = os.path.join(firmware_root, slug, "versions.json")
    if not os.path.isfile(versions_path):
        return False, warnings

    with open(versions_path, encoding="utf-8") as f:
        data = json.load(f)

    changed = False
    for entry in data.get("versions", []):
        ota = entry.get("ota")
        if not isinstance(ota, dict):
            continue
        path = str(ota.get("path", ""))
        if path.startswith(site_url):
            continue  # already mirrored by a previous run

        tag = tag_from_release_url(entry.get("release_url"))
        if tag is None or tag not in mirror_tags:
            continue

        src = os.path.join(assets_dir, tag, f"{slug}.ota.bin")
        if not os.path.isfile(src):
            warnings.append(
                f"'{slug}' {entry.get('version')}: no {src} — leaving its "
                f"rollback/preview web install CORS-blocked")
            continue

        dest_dir = os.path.join(firmware_root, slug, "history", tag)
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, f"{slug}.ota.bin")
        shutil.copyfile(src, dest)

        ota["path"] = pages_ota_path(slug, tag, site_url)
        changed = True

    if changed:
        with open(versions_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")

    return changed, warnings


def manifest_stable_tag(slug, manifest):
    """Return the release tag named by a device manifest's OTA entry."""
    for build in manifest.get("builds", []):
        if not isinstance(build, dict):
            continue
        ota = build.get("ota")
        if not isinstance(ota, dict):
            continue
        tag = tag_from_release_url(ota.get("release_url"))
        if tag:
            return tag
        path = str(ota.get("path", "")).strip()
        match = re.search(
            r"/releases/download/([^/]+)/" + re.escape(slug) + r"\.ota\.bin$",
            path)
        if match:
            return match.group(1)
    return None


def write_stable_aliases(slug, firmware_root, site_url=SITE_URL):
    """Expose the current stable feed at the channel paths the v2.19 web UI reads.

    Upstream's v2.19 web UI fetches firmware/<slug>/stable/{native.json,
    versions.json} and the root native.json / native-versions.json aliases.
    Keep the existing immutable manifest.json/versions.json untouched, and
    publish copies with ota.path derived from the manifest's stable release
    tag pointing at the CORS-safe Pages mirror produced by mirror_slug().

    Returns (written, warning). Missing staged inputs are skipped with a
    loud warning; version/tag mismatches or missing mirrored OTA files raise
    so Pages cannot publish a mismatched stable feed.
    """
    slug_dir = os.path.join(firmware_root, slug)
    manifest_path = os.path.join(slug_dir, "manifest.json")
    versions_path = os.path.join(slug_dir, "versions.json")
    if not os.path.isfile(manifest_path) or not os.path.isfile(versions_path):
        return False, (f"'{slug}': skipped stable aliases: manifest.json or "
                       f"versions.json missing")
    with open(versions_path, encoding="utf-8") as f:
        versions = json.load(f)
    entries = versions.get("versions", []) if isinstance(versions, dict) else []
    if not entries or not isinstance(entries[0], dict):
        return False, f"'{slug}': skipped stable aliases: versions list empty"
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)

    first = entries[0]
    manifest_version = manifest.get("version")
    if first.get("version") != manifest_version:
        raise ValueError(
            f"'{slug}': versions[0].version {first.get('version')!r} != "
            f"manifest.version {manifest_version!r}; refusing to publish "
            f"stable aliases")
    tag = manifest_stable_tag(slug, manifest)
    if tag is None:
        raise ValueError(
            f"'{slug}': manifest has no stable release tag; refusing to "
            f"publish stable aliases")
    first_tag = tag_from_release_url(first.get("release_url"))
    if first_tag is not None and first_tag != tag:
        raise ValueError(
            f"'{slug}': versions[0] release tag {first_tag!r} != manifest "
            f"stable tag {tag!r}; refusing to publish stable aliases")
    mirrored_file = os.path.join(
        slug_dir, "history", tag, f"{slug}.ota.bin")
    if not os.path.isfile(mirrored_file):
        raise ValueError(
            f"'{slug}': mirrored OTA {mirrored_file} missing for stable tag "
            f"{tag}; refusing to publish stable aliases")
    mirrored_ota = pages_ota_path(slug, tag, site_url)

    first_ota = first.get("ota") if isinstance(first.get("ota"), dict) else {}
    manifest_ota = {}
    for build in manifest.get("builds", []):
        if isinstance(build, dict) and isinstance(build.get("ota"), dict):
            manifest_ota = build["ota"]
            break
    if manifest_ota:
        if not manifest_ota.get("md5") and first_ota.get("md5"):
            manifest_ota["md5"] = first_ota["md5"]
        if (manifest_ota.get("md5") and first_ota.get("md5")
                and manifest_ota["md5"] != first_ota["md5"]):
            raise ValueError(
                f"'{slug}': versions[0] OTA md5 {first_ota.get('md5')!r} != "
                f"manifest OTA md5 {manifest_ota.get('md5')!r}")
        manifest_ota["path"] = mirrored_ota
        if first.get("release_url"):
            manifest_ota["release_url"] = first["release_url"]
    else:
        raise ValueError(
            f"'{slug}': manifest has no builds[].ota entry; refusing to "
            f"publish stable aliases")

    stable_dir = os.path.join(slug_dir, "stable")
    os.makedirs(stable_dir, exist_ok=True)
    outputs = {
        os.path.join(stable_dir, "native.json"): manifest,
        os.path.join(stable_dir, "versions.json"): versions,
        os.path.join(slug_dir, "native.json"): manifest,
        os.path.join(slug_dir, "native-versions.json"): versions,
    }
    for path, data in outputs.items():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
    return True, None

def run(firmware_root, assets_dir, mirror_tags, devices, site_url=SITE_URL):
    mirror_tags = set(mirror_tags)
    mirrored, warnings = [], []
    for slug in devices:
        changed, slug_warnings = mirror_slug(
            slug, firmware_root, assets_dir, mirror_tags, site_url)
        warnings.extend(slug_warnings)
        written, alias_warning = write_stable_aliases(
            slug, firmware_root, site_url)
        if alias_warning:
            warnings.append(alias_warning)
        if changed:
            mirrored.append(slug)
    for msg in warnings:
        warn(msg)
    if mirrored:
        print(f"{PREFIX} mirrored ota.bin for: {', '.join(mirrored)}")
    else:
        print(f"{PREFIX} nothing to mirror "
              f"(no versions.json entries matched --tags)")
    return mirrored, warnings


def self_test():
    import tempfile

    failures = []

    def check(name, cond):
        if not cond:
            failures.append(name)

    def versions_doc(entries):
        return {"device": "demo", "versions": entries}

    def entry(version, tag, ota_path=None):
        return {
            "version": version,
            "release_url": f"{REPO_URL}/releases/tag/{tag}",
            "ota": {
                "path": ota_path or f"{REPO_URL}/releases/download/{tag}/demo.ota.bin",
                "md5": "0" * 32,
            },
        }

    with tempfile.TemporaryDirectory(prefix="mirror_rollback_ota_test_") as tmp:
        firmware_root = os.path.join(tmp, "firmware")
        assets_dir = os.path.join(tmp, "assets")

        # demo: one entry in the mirror set with a real asset, one in the
        # mirror set with a MISSING asset, one not in the mirror set at all.
        os.makedirs(os.path.join(firmware_root, "demo"), exist_ok=True)
        with open(os.path.join(firmware_root, "demo", "versions.json"), "w") as f:
            json.dump(versions_doc([
                entry("v1.2.0", "tag-new"),
                entry("v1.1.0", "tag-missing-asset"),
                entry("v1.0.0", "tag-old"),
            ]), f)
        with open(os.path.join(firmware_root, "demo", "manifest.json"), "w") as f:
            json.dump({"version": "v1.2.0", "builds": [{"ota": {
                "path": f"{REPO_URL}/releases/download/tag-new/demo.ota.bin",
                "md5": "0" * 32,
                "release_url": f"{REPO_URL}/releases/tag/tag-new"}}]}, f)

        os.makedirs(os.path.join(assets_dir, "tag-new"), exist_ok=True)
        with open(os.path.join(assets_dir, "tag-new", "demo.ota.bin"), "wb") as f:
            f.write(b"firmware-bytes")

        # no-versions-json: a slug with nothing staged yet must not error.
        os.makedirs(os.path.join(firmware_root, "no-versions-json"), exist_ok=True)

        mirrored, warnings = run(
            firmware_root, assets_dir,
            mirror_tags=["tag-new", "tag-missing-asset"],
            devices=["demo", "no-versions-json", "not-a-real-slug"])

        check("demo not reported as mirrored", mirrored == ["demo"])
        check("missing-asset entry did not warn as expected",
              any("tag-missing-asset" in w for w in warnings))

        with open(os.path.join(firmware_root, "demo", "versions.json")) as f:
            written = json.load(f)
        by_version = {e["version"]: e for e in written["versions"]}

        check("in-mirror-set entry not rewritten to a Pages URL",
              by_version["v1.2.0"]["ota"]["path"]
              == f"{SITE_URL}/firmware/demo/history/tag-new/demo.ota.bin")
        check("out-of-mirror-set entry was rewritten",
              by_version["v1.0.0"]["ota"]["path"]
              == f"{REPO_URL}/releases/download/tag-old/demo.ota.bin")
        check("missing-asset entry was rewritten despite no local file",
              by_version["v1.1.0"]["ota"]["path"]
              == f"{REPO_URL}/releases/download/tag-missing-asset/demo.ota.bin")

        dest = os.path.join(firmware_root, "demo", "history", "tag-new", "demo.ota.bin")
        check("binary not copied into the Pages tree", os.path.isfile(dest))
        if os.path.isfile(dest):
            with open(dest, "rb") as f:
                check("copied binary content mismatch", f.read() == b"firmware-bytes")
        stable_manifest_path = os.path.join(firmware_root, "demo", "stable", "native.json")
        stable_versions_path = os.path.join(firmware_root, "demo", "stable", "versions.json")
        root_manifest_path = os.path.join(firmware_root, "demo", "native.json")
        root_versions_path = os.path.join(firmware_root, "demo", "native-versions.json")
        check("stable/native.json missing", os.path.isfile(stable_manifest_path))
        check("stable/versions.json missing", os.path.isfile(stable_versions_path))
        check("root native.json missing", os.path.isfile(root_manifest_path))
        check("root native-versions.json missing", os.path.isfile(root_versions_path))
        for label, path in (("stable/native.json", stable_manifest_path),
                            ("root native.json", root_manifest_path)):
            if os.path.isfile(path):
                with open(path) as f:
                    alias_manifest = json.load(f)
                check(f"{label} version mismatch",
                      alias_manifest.get("version") == "v1.2.0")
                check(f"{label} ota.path not mirrored",
                      alias_manifest["builds"][0]["ota"]["path"]
                      == f"{SITE_URL}/firmware/demo/history/tag-new/demo.ota.bin")
                check(f"{label} ota.md5 mismatch",
                      alias_manifest["builds"][0]["ota"]["md5"] == "0" * 32)
        for label, path in (("stable/versions.json", stable_versions_path),
                            ("root native-versions.json", root_versions_path)):
            if os.path.isfile(path):
                with open(path) as f:
                    alias_versions = json.load(f)
                check(f"{label} first version mismatch",
                      alias_versions.get("versions", [{}])[0].get("version")
                      == "v1.2.0")

        # Idempotent: a second run over the same tree is a no-op (already
        # mirrored entries are detected by their Pages URL and skipped).
        mirrored_again, warnings_again = run(
            firmware_root, assets_dir,
            mirror_tags=["tag-new", "tag-missing-asset"],
            devices=["demo"])
        check("re-run reported a change on an already-mirrored slug",
              mirrored_again == [])
        check("re-run did not repeat the missing-asset warning",
              any("tag-missing-asset" in w for w in warnings_again))
        with open(os.path.join(firmware_root, "demo", "versions.json")) as f:
            check("re-run mutated an already-correct versions.json",
                  json.load(f) == written)

        # Missing staged inputs skip with a warning; mismatched versions raise.
        written_missing, missing_warning = write_stable_aliases(
            "no-versions-json", firmware_root)
        check("missing staged inputs did not warn",
              not written_missing and bool(missing_warning))
        bad_root = os.path.join(tmp, "firmware-bad")
        os.makedirs(os.path.join(bad_root, "bad"), exist_ok=True)
        with open(os.path.join(bad_root, "bad", "versions.json"), "w") as f:
            json.dump(versions_doc([entry("v2.0.0", "tag-new")]), f)
        with open(os.path.join(bad_root, "bad", "manifest.json"), "w") as f:
            json.dump({"version": "v1.0.0", "builds": [{"ota": {
                "path": f"{REPO_URL}/releases/download/tag-new/bad.ota.bin",
                "md5": "0" * 32,
                "release_url": f"{REPO_URL}/releases/tag/tag-new"}}]}, f)
        try:
            write_stable_aliases("bad", bad_root)
            failures.append("version mismatch did not raise")
        except ValueError:
            pass

    if failures:
        for msg in failures:
            print(f"{PREFIX} self-test: {msg}", file=sys.stderr)
        return 1
    print(f"{PREFIX} self-test passed")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets-dir",
                        help="dir holding <tag>/<slug>.ota.bin release assets")
    parser.add_argument("--firmware-root",
                        help="firmware dir holding <slug>/versions.json to rewrite")
    parser.add_argument("--tags", nargs="*", default=[],
                        help="release tags eligible for mirroring")
    parser.add_argument(
        "--devices-json",
        default=os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "devices.json"
        ),
        help="devices.json listing the slugs to check",
    )
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        sys.exit(self_test())

    missing = [
        n for n, v in (
            ("--assets-dir", args.assets_dir),
            ("--firmware-root", args.firmware_root),
        )
        if not v
    ]
    if missing:
        parser.error(f"missing required arguments: {', '.join(missing)}")

    with open(args.devices_json, encoding="utf-8") as f:
        devices = json.load(f)["devices"]

    run(args.firmware_root, args.assets_dir, args.tags, devices)


if __name__ == "__main__":
    main()
