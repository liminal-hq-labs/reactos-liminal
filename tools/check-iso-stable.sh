#!/usr/bin/env bash
# Write the same disc tree from a copy on a RAM disk and from a copy on disk, with the pinned writer, and require identical bytes.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT

# The release build's writer is `genisoimage` 1.1.11, the package Ubuntu 24.04 ships. This runs it in an `ubuntu:24.04` container
# (Docker), where `/dev/shm` is a tmpfs and `/work` is the container's disk, so the two copies sit on different filesystems. The
# tree is the test suite's synthetic one plus a few hundred files, copied in a different random order to each place. Nothing from
# ReactOS is used and nothing is written outside the container except a temporary folder removed at the end.
# Usage: bash tools/check-iso-stable.sh

set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

docker run --rm -v "$repo:/repo:ro" ubuntu:24.04 bash -euc '
	export DEBIAN_FRONTEND=noninteractive
	apt-get update -qq >/dev/null
	apt-get install -y -qq genisoimage xorriso python3 >/dev/null
	genisoimage -version
	mkdir -p /work
	python3 -I - <<PY
import shutil
import sys
from pathlib import Path

sys.path[:0] = ["/repo", "/repo/tests"]
sys.dont_write_bytecode = True
from iso_fixtures import add_many_files, copy_tree_shuffled, make_tree
from reactos_liminal.isobuild import detect_writer, write_iso

writer = detect_writer()
print("writer:", writer.identity)
original = make_tree(Path("/work/original"))
add_many_files(original, count=400)
discs = {}
for place, root in (("disk", "/work/disk"), ("ram disk", "/dev/shm/ram"), ("disk, other order", "/work/other")):
	seed = len(discs) + 1
	tree = copy_tree_shuffled(original, Path(root) / "tree", seed)
	out = write_iso(tree, Path(root + ".iso"), Path(root + "-scratch"), writer, epoch=1756425600)
	discs[place] = out.read_bytes()
	print(f"{place}: {len(discs[place])} bytes")
	shutil.rmtree(root)
same = len({data for data in discs.values()}) == 1
print("identical" if same else "DIFFERENT")
sys.exit(0 if same else 1)
PY
'
