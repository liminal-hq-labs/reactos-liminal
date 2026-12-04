# Compare the frame sizes of every icon group a patcher wrote with the stock group's: `rl icon-sizes`.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""A patched group that gains a size the stock group lacked is picked up by code that was written for the stock sizes. Most of the time
that is welcome (a 32 px applet icon that now also has a crisp 16 px frame for a list view). It is a defect when the stock group holds
16 px frames only: the dialog that loads it lays out for 16 px, and a 32 or 48 px frame offered next to it overflows (the Volume
Control's balance speakers did). This module reads the same resources the patchers write, compares each group's stock sizes with the
patched sizes, and sorts the groups that gained a size into

- **risk**: the stock group is 16 px only and the patched one holds a larger frame (`patch_icons.small_only` prevents this; the check
  proves it), and
- **gained**: any other group that gained a size, listed so a change of rule shows in the numbers.

Read only: both images are read through mtools."""

from dataclasses import dataclass

from .patch_icons import SHELL32, SMALL
from .pe_resources import RT_GROUP_ICON, PeError, PeFile, parse_group


@dataclass(frozen=True)
class GroupSizes:
	path: str
	group: int | str
	stock: tuple[int, ...]
	patched: tuple[int, ...]

	@property
	def gained(self) -> tuple[int, ...]:
		return tuple(sorted(set(self.patched) - set(self.stock)))

	@property
	def risk(self) -> bool:
		"""A group the stock file holds at 16 px only that now holds a larger frame."""
		return bool(self.stock) and max(self.stock) <= SMALL and max(self.patched, default=0) > SMALL


def group_sizes(data: bytes) -> dict[int | str, tuple[int, ...]]:
	"""The distinct frame widths of each icon group of a PE file (numbered, or named like `comdlg32.dll`'s `FOLDER`), ascending."""
	pe = PeFile(data)
	sizes: dict[int | str, tuple[int, ...]] = {}
	for group_id, entries in pe.data_entries(RT_GROUP_ICON).items():
		sizes[group_id] = tuple(sorted({frame.width for frame in parse_group(pe.entry_data(entries[0]))}))
	return sizes


def changed_groups(path: str, stock: bytes, patched: bytes) -> list[GroupSizes]:
	"""Every group of `patched` whose sizes differ from the stock group's (a group the stock file lacks has no sizes)."""
	before, after = group_sizes(stock), group_sizes(patched)
	return [
		GroupSizes(path, group, before.get(group, ()), after[group])
		for group in sorted(after, key=str)
		if after[group] != before.get(group, ())
	]


def survey(golden, image, paths: list[str]) -> tuple[list[GroupSizes], list[str]]:
	"""The changed groups of every path present in both disks, and the paths that could not be compared (missing, or not readable)."""
	found: list[GroupSizes] = []
	skipped: list[str] = []
	for path in dict.fromkeys(paths):
		if not (golden.exists(path) and image.exists(path)):
			skipped.append(f"{path}: not on both disks")
			continue
		try:
			found += changed_groups(path, golden.read(path), image.read(path))
		except PeError as error:
			skipped.append(f"{path}: {error}")
	return found, skipped


def render(found: list[GroupSizes], skipped: list[str]) -> str:
	"""The Markdown report: the risks first, then the groups that gained a size, grouped by the sizes they went from and to."""

	def sizes(values: tuple[int, ...]) -> str:
		return "+".join(str(value) for value in values) or "none"

	risks = [group for group in found if group.risk]
	gained = [group for group in found if group.gained and not group.risk]
	lines = ["# Icon sizes: stock against patched", ""]
	other = len(found) - len(risks) - len(gained)
	lines.append(
		f"{len(found)} groups differ from stock: {len(risks)} at risk, {len(gained)} gained a size, {other} only dropped or swapped one."
	)
	lines += ["", "## Risk: a 16 px stock group that holds a larger frame now", ""]
	lines += [f"- `{group.path}` group {group.group}: {sizes(group.stock)} -> {sizes(group.patched)}" for group in risks] or ["None."]
	lines += ["", "## Gained a size, by change", ""]
	by_change: dict[tuple[str, str], list[GroupSizes]] = {}
	for group in gained:
		by_change.setdefault((sizes(group.stock), sizes(group.patched)), []).append(group)
	for (before, after), members in sorted(by_change.items()):
		names = sorted({group.path.rsplit("/", 1)[-1] for group in members})
		lines.append(f"- {before} -> {after}: {len(members)} groups in {', '.join(names)}")
	if skipped:
		lines += ["", "## Not compared", ""] + [f"- {item}" for item in skipped]
	return "\n".join(lines) + "\n"


def patched_paths(families: dict) -> list[str]:
	"""shell32.dll and every file the family patchers list (a created file has no stock group, so it compares as all new)."""
	return [SHELL32] + [file_spec["path"] for family in families.values() for file_spec in family.get("files", []) if "path" in file_spec]
