#!/usr/bin/env python3
"""Builds the NVDA add-on file (dist/roadbirdAudioTools-<version>.nvda-addon) from the addon folder.

Usage:
    python build.py                      build the add-on
    python build.py --check-tag v1.0.0   only check that the tag matches the manifest version
Only the Python standard library is needed.
"""
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(ROOT, "addon")
DIST = os.path.join(ROOT, "dist")


def readManifest():
    values = {}
    with open(os.path.join(ADDON, "manifest.ini"), encoding="utf-8") as handle:
        for line in handle:
            match = re.match(r"\s*(\w+)\s*=\s*(.+?)\s*$", line)
            if match:
                values[match.group(1)] = match.group(2).strip('"')
    return values


def build():
    manifest = readManifest()
    os.makedirs(DIST, exist_ok=True)
    output = os.path.join(DIST, "%s-%s.nvda-addon" % (manifest["name"], manifest["version"]))
    if os.path.exists(output):
        os.remove(output)
    count = 0
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        # The license text travels with the add-on file.
        archive.write(os.path.join(ROOT, "LICENSE"), "LICENSE.txt")
        count += 1
        for folder, folders, files in os.walk(ADDON):
            folders[:] = sorted(name for name in folders if name != "__pycache__")
            for name in sorted(files):
                if name.endswith(".pyc"):
                    continue
                path = os.path.join(folder, name)
                archive.write(path, os.path.relpath(path, ADDON))
                count += 1
    print("Built %s (%d files)" % (os.path.relpath(output, ROOT), count))


def checkTag(tag):
    version = readManifest()["version"]
    if tag.lstrip("v") != version:
        sys.exit("The tag %s does not match the manifest version %s. Change one of them." % (tag, version))
    print("Tag %s matches version %s" % (tag, version))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check-tag":
        checkTag(sys.argv[2])
    else:
        build()
