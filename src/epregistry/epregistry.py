"""Module for managing entry points through a registry system."""

from collections import defaultdict
from importlib.metadata import EntryPoint, distributions
import logging
import pathlib
import re
import threading
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NamedTuple


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from importlib.metadata import Distribution, PackageMetadata


logger = logging.getLogger(__name__)

# {group: {name: EntryPoint}}, the groups read-only
type _EntryPointCache = dict[str, Mapping[str, EntryPoint]]
# (global cache a module view was built from, the view)
type _ModuleView = tuple[_Cache, dict[str, list[EntryPoint]]]


class _Cache(NamedTuple):
    """The entry points of all distributions (one object, so both views always match)."""

    by_name: _EntryPointCache
    """For lookups by name: the first one of same-named entry points in a group."""
    complete: tuple[EntryPoint, ...]
    """All of them, ordered by group."""


# Global cache for ALL entry points across all groups.
# Built lazily under a lock (double-checked, so concurrent first calls under
# free-threading build it once); `clear_entry_point_cache()` drops it.
_entry_point_cache: _Cache | None = None
_entry_point_cache_lock = threading.Lock()
_EMPTY_GROUP: Mapping[str, EntryPoint] = MappingProxyType({})
# Distribution names of the cached entry points, by Distribution object (hashed
# by identity; holding them as keys keeps ids from being reused); None if the
# distribution has no metadata or no Name
_dist_names: dict[Distribution, str | None] = {}


def _entry_points() -> Iterator[EntryPoint]:
    """Yield the entry points of all distributions, skipping broken ones.

    Like `importlib.metadata.entry_points()` (the first of same-named
    distributions on sys.path wins), but a distribution whose entry_points.txt
    can't be read or parsed is logged and skipped instead of failing the whole
    lookup for every other distribution.
    """
    seen: set[str] = set()
    for dist in distributions():
        try:
            # What importlib.metadata.entry_points() deduplicates by
            key: str = getattr(dist, "_normalized_name")  # noqa: B009
            if key in seen:
                continue
            seen.add(key)
            eps = dist.entry_points
        except Exception as e:  # noqa: BLE001
            path = getattr(dist, "_path", dist)
            logger.warning("Skipping entry points of distribution %s: %r", path, e)
            continue
        yield from eps


def _initialize_cache() -> _Cache:
    """Read ALL entry points.

    Returns:
        The complete list, and a nested dictionary mapping group names to their entry
        points: {group_name: {entry_point_name: entry_point}}, the groups as read-only
        mappings. There the first of same-named entry points in a group wins (sys.path
        order, like `importlib.metadata` resolves distributions).
    """
    all_entry_points: defaultdict[str, dict[str, Any]] = defaultdict(dict)
    complete: defaultdict[str, list[EntryPoint]] = defaultdict(list)
    for ep in _entry_points():
        complete[ep.group].append(ep)
        group = all_entry_points[ep.group]
        if (existing := group.get(ep.name)) is not None:
            logger.debug(
                "Ignoring entry point %r (%s) in group %r for lookups: already provided by %s",
                ep.name,
                ep.value,
                ep.group,
                existing.value,
            )
            continue
        group[ep.name] = ep
    return _Cache(
        by_name={group: MappingProxyType(eps) for group, eps in all_entry_points.items()},
        complete=tuple(ep for eps in complete.values() for ep in eps),
    )


def _get_entry_point_cache() -> _Cache:
    """Get or initialize the global entry point cache (treat it as read-only)."""
    global _entry_point_cache
    if (cache := _entry_point_cache) is not None:
        return cache
    with _entry_point_cache_lock:
        if _entry_point_cache is None:
            _entry_point_cache = _initialize_cache()
        return _entry_point_cache


def clear_entry_point_cache() -> None:
    """Drop the cached entry points; the next access reads them again.

    Call it after installing or removing distributions at runtime. Existing
    registries see the new state on their next access.
    """
    global _entry_point_cache
    with _entry_point_cache_lock:
        _entry_point_cache = None
        _dist_names.clear()


def get_all_entry_points() -> list[EntryPoint]:
    """Get all available entry points across all groups.

    Returns:
        A flat list of all entry points of all groups. Several distributions can
        provide one with the same group and name, `EntryPointRegistry` finds the first.

    Example:
        >>> all_eps = get_all_entry_points()
        >>> for ep in all_eps:
        ...     print(f"{ep.group} / {ep.name}: {ep.value}")
    """
    return list(_get_entry_point_cache().complete)


class ModuleEntryPointRegistry[T = Any]:
    """A registry for managing entry points organized by their module names.

    This class provides an interface to work with entry points grouped by their
    source modules. It shares the same global cache as EntryPointRegistry but
    presents a different view of the data: all entry points of the module, also those
    whose name is already provided by another distribution (EntryPointRegistry finds
    the first of same-named entry points).

    Attributes:
        module: The module name to filter entry points by.
    """

    def __init__(self, module: str | None = None) -> None:
        """Initialize the registry for a specific module.

        Args:
            module: The module name to manage entry points for.
        """
        self.module = module
        # (global cache it was built from, module view); rebuilt after a refresh.
        # One attribute, so threads never pair a view with another global cache.
        self._view: _ModuleView | None = None

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self.module!r})"

    @property
    def cache(self) -> dict[str, list[EntryPoint]]:
        """Get the module-specific cache of entry points."""
        view = self._view
        if view is None or view[0] is not _get_entry_point_cache():
            view = self._view = self._build_view()
        return view[1]

    def _build_view(self) -> _ModuleView:
        """Build the module-specific view of the global entry point cache."""
        result: defaultdict[str, list[EntryPoint]] = defaultdict(list)
        global_cache = self._get_cache()

        # If no module specified, don't filter
        if self.module is None:
            for ep in global_cache.complete:
                result[ep.group].append(ep)
        else:
            module_with_dot = f"{self.module}."
            for ep in global_cache.complete:
                module = _entry_point_module(ep)
                if module == self.module or (module and module.startswith(module_with_dot)):
                    result[ep.group].append(ep)

        return global_cache, dict(result)

    @staticmethod
    def _get_cache() -> _Cache:
        """Get the global entry point cache (read-only)."""
        return _get_entry_point_cache()

    def groups(self) -> list[str]:
        """Get all groups that contain entry points from this module."""
        return list(self.cache.keys())

    def get_group(self, group: str) -> list[EntryPoint]:
        """Get all entry points for a specific group from this module.

        Args:
            group: The entry point group name.

        Returns:
            List of entry points in the specified group.
        """
        return list(self.cache.get(group, []))

    def load_group(self, group: str) -> list[T]:
        """Load all entry points for a specific group from this module.

        Args:
            group: The entry point group name.

        Returns:
            List of loaded entry points.
            Any entry points that fail to load will not be included in the result.
        """
        return [loaded for _, loaded in _load_entry_points(self.get_group(group))]

    def __iter__(self) -> Iterator[tuple[str, list[EntryPoint]]]:
        """Iterate over groups and their entry points."""
        return iter(self.cache.items())

    def __len__(self) -> int:
        """Get the total number of entry points across all groups."""
        return sum(len(eps) for eps in self.cache.values())

    def __contains__(self, group: str) -> bool:
        """Check if the module has entry points in a specific group."""
        return group in self.cache

    def get_all(self) -> dict[str, list[EntryPoint]]:
        """Get all entry points organized by group (a copy)."""
        return {group: list(eps) for group, eps in self.cache.items()}

    def load_all(self) -> dict[str, list[T]]:
        """Load all entry points, organized by group.

        Returns:
            Dictionary mapping group names to lists of loaded entry points.
            Any entry points that fail to load will not be included in the result.
        """
        return {group: self.load_group(group) for group in self.cache}


class EntryPointRegistry[T = Any]:
    """A registry for managing and accessing entry points of a specific group.

    This class provides a convenient interface to work with entry points from a specified
    group. It handles caching and provides various methods to access / load entry points.

    Args:
        group: The entry point group to manage.

    Attributes:
        group: The name of the entry point group being managed.
    """

    def __init__(self, group: str) -> None:
        """Initialize the registry for a specific entry point group.

        Args:
            group: The entry point group to manage.
        """
        self.group = group

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self.group!r})"

    @property
    def cache(self) -> Mapping[str, EntryPoint]:
        """Get the cached entry points of this group (read-only).

        Looked up on each access, so `clear_entry_point_cache()` reaches existing
        registries; an unknown group is empty without being added to the cache.

        Returns:
            Mapping of entry point names to EntryPoint objects.
        """
        return self._get_cache().get(self.group, _EMPTY_GROUP)

    @staticmethod
    def _get_cache() -> _EntryPointCache:
        """Get the global entry point cache for lookups by name (read-only)."""
        return _get_entry_point_cache().by_name

    def get(self, name: str) -> EntryPoint | None:
        """Get an entry point by name.

        Args:
            name: The name of the entry point.

        Returns:
            The entry point if found, None otherwise.
        """
        return self.cache.get(name)

    def load(self, name: str) -> T | None:
        """Load an entry point by name.

        Args:
            name: The name of the entry point to load.

        Returns:
            The loaded entry point if found, None otherwise.
        """
        entry_point = self.get(name)
        return entry_point.load() if entry_point is not None else None

    def __getitem__(self, name: str) -> EntryPoint:
        """Get an entry point by name.

        Args:
            name: The name of the entry point.

        Returns:
            The requested entry point.

        Raises:
            KeyError: If the entry point is not found.
        """
        try:
            return self.cache[name]
        except KeyError as e:
            msg = f"No entry point named {name!r} found in group {self.group!r}"
            raise KeyError(msg) from e

    def __iter__(self) -> Iterator[EntryPoint]:
        """Iterate over the entry points of this group.

        Returns:
            Iterator of EntryPoint objects.
        """
        return iter(self.cache.values())

    def __len__(self) -> int:
        """Get the number of available entry points.

        Returns:
            The number of entry points in this registry.
        """
        return len(self.cache)

    def __contains__(self, ep: object) -> bool:
        """Check whether an entry point or its name belongs to this group.

        Args:
            ep: The name / EntryPoint object to check.

        Returns:
            True if the entry point exists, False otherwise.
        """
        if isinstance(ep, str):
            return ep in self.cache
        if isinstance(ep, EntryPoint):
            found = self.cache.get(ep.name)
            return found is not None and found == ep
        return False

    def names(self) -> list[str]:
        """Get a list of all available entry point names.

        Returns:
            List of entry point names.
        """
        return list(self.cache.keys())

    def get_all(self) -> dict[str, EntryPoint]:
        """Get all entry points as a dictionary.

        Returns:
            Dictionary mapping entry point names to entry points (a copy).
        """
        return dict(self.cache)

    def load_all(self) -> dict[str, T]:
        """Load all entry points.

        Returns:
            Dictionary mapping entry point names to loaded entry points.
            Any entry points that fail to load will not be included in the result.
        """
        result: dict[str, Any] = dict(_load_entry_points(self.cache.values()))
        logger.debug("Available entry points: %s", sorted(result))
        return result

    def get_metadata(self, name: str) -> dict[str, Any]:
        """Get detailed metadata for an entry point.

        Args:
            name: The name of the entry point.

        Returns:
            Dictionary with the keys "module", "attr", "dist" and "version".

        Raises:
            ValueError: If the entry point is not found or its value is invalid.
        """
        ep = self.get(name)
        if not ep:
            msg = f"No entry point named '{name}' found in group '{self.group}'"
            raise ValueError(msg)
        if (module := _entry_point_module(ep)) is None:
            msg = f"Entry point '{name}' in group '{self.group}' has an invalid value: {ep.value!r}"
            raise ValueError(msg)
        metadata = _dist_metadata(ep.dist) if ep.dist else None
        return {
            "module": module,
            "attr": ep.attr,
            "dist": metadata.get("Name") if metadata is not None else None,
            "version": metadata.get("Version") if metadata is not None else None,
        }

    def get_extension_point_dir(self, name: str) -> pathlib.Path:
        """Return the directory of an installed extension point object by name.

        The entry point must load an object with a `__file__` (e.g. a module).

        Args:
            name: The name of the entry point.

        Raises:
            KeyError: There is no entry point with this name in the group.
            TypeError: The loaded object has no `__file__` (e.g. a class or function).
        """
        if (entry_point := self.get(name)) is None:
            msg = f"No entry point {name!r} in group {self.group!r}"
            raise KeyError(msg)
        loaded = entry_point.load()
        file_path = getattr(loaded, "__file__", None)
        if not isinstance(file_path, str):
            msg = (
                f"Entry point {name!r} ({entry_point.value}) loads {type(loaded).__name__} "
                "without a __file__: it must point to a module"
            )
            raise TypeError(msg)
        return pathlib.Path(file_path).resolve().parent


def _load_entry_points(entry_points: Iterable[EntryPoint]) -> list[tuple[str, Any]]:
    """Return (name, loaded object) of entry points, leaving out the ones that fail."""
    result: list[tuple[str, Any]] = []
    for ep in entry_points:
        try:
            result.append((ep.name, ep.load()))
        except Exception as e:  # noqa: BLE001
            msg = "Failed to load entry point %r from group %r: %s"
            logger.warning(msg, ep.name, ep.group, str(e))
    return result


def _entry_point_module(ep: EntryPoint) -> str | None:
    """Return the module of an entry point, None if its value is invalid.

    Several build backends accept values like `my-cli:main`. Python 3.14 only
    checks them here (an assertion), 3.15 already when the entry points are read,
    3.16 here again (a ValueError).
    """
    try:
        return ep.module
    except AssertionError, AttributeError, ValueError:  # AttributeError with `python -O`
        return None


def _read_dist_file[T](dist: Distribution, filename: str, read: Callable[[], T]) -> T | None:
    """Read distribution data without letting one broken installation stop discovery."""
    try:
        return read()
    except Exception as e:  # noqa: BLE001
        path = getattr(dist, "_path", dist)
        logger.warning("Cannot read %s of distribution %s: %s", filename, path, e)
        return None


def _dist_metadata(dist: Distribution) -> PackageMetadata | None:
    """Return the metadata of a distribution, None if it cannot be read.

    A `.dist-info` directory without METADATA (e.g. left over from an interrupted
    uninstall) still provides entry points. Python 3.15 raises `MetadataNotFound`
    (a `FileNotFoundError`) for it, 3.14 returns empty metadata.
    """
    return _read_dist_file(dist, "METADATA", lambda: dist.metadata)


def _dist_name(ep: EntryPoint) -> str | None:
    """Return the distribution name of a cached entry point.

    `Distribution.metadata` parses the METADATA file on every access, so the name
    is kept per Distribution object (entry points of one distribution share it);
    `clear_entry_point_cache()` drops the names too. None if the distribution has
    no metadata or no Name (`metadata["Name"]` raises KeyError for that on 3.15).
    """
    if (dist := ep.dist) is None:
        return None
    try:
        return _dist_names[dist]
    except KeyError:
        metadata = _dist_metadata(dist)
        name = _dist_names[dist] = metadata.get("Name") if metadata is not None else None
        return name


def _normalize_dist_name(name: str) -> str:
    """Normalize a distribution name (or a part or pattern) like PEP 503.

    `[...]` sets of a pattern are left alone.
    """
    return re.sub(r"(\[!?\]?[^]]*\])|[-_.]+", lambda m: m[1] or "-", name.lower())


def available_groups() -> list[str]:
    """Get a list of all available entry point groups.

    Returns:
        List of entry point group names.
    """
    return list(EntryPointRegistry._get_cache().keys())


def filter_entry_points(
    group: str | None = None,
    distribution: str | None = None,
    name_pattern: str | None = None,
) -> dict[str, dict[str, EntryPoint]]:
    """Filter entry points based on specified criteria.

    Args:
        group: Optional group name to filter by
        distribution: Optional distribution name to filter by, with the same wildcards.
            `-`, `_` and `.` are equal, like for pip.
        name_pattern: Optional string pattern to match against entry point names
            (supports simple wildcards: * and ?)

    Returns:
        Filtered dictionary of entry points: {group: {name: entry point}}. Of same-named
        ones in a group the first that matches, so the entry points of a distribution
        are found even if another one provides the same names.
    """
    result: dict[str, dict[str, EntryPoint]] = {}

    def match_pattern(text: str, pattern: str) -> bool:
        """Simple pattern matching supporting * and ? wildcards."""
        import fnmatch

        return fnmatch.fnmatch(text.lower(), pattern.lower())

    for ep in _get_entry_point_cache().complete:
        # Filter by group if specified
        if group and not match_pattern(ep.group, group):
            continue

        # Filter by distribution if specified
        if distribution and not (
            (name := _dist_name(ep))
            and (
                match_pattern(name, distribution)
                or match_pattern(_normalize_dist_name(name), _normalize_dist_name(distribution))
            )
        ):
            continue

        # Filter by name pattern if specified
        if name_pattern and not match_pattern(ep.name, name_pattern):
            continue

        result.setdefault(ep.group, {}).setdefault(ep.name, ep)

    return result


def search_entry_points(
    query: str,
    include_groups: bool = True,
    include_names: bool = True,
    include_distributions: bool = True,
) -> dict[str, dict[str, EntryPoint]]:
    """Search entry points using a general query string.

    Args:
        query: Search string to match against entry points
        include_groups: Whether to search in group names
        include_names: Whether to search in entry point names
        include_distributions: Whether to search in distribution names (`-`, `_` and `.`
            are equal)

    Returns:
        Dictionary of matching entry points: {group: {name: entry point}}. Of same-named
        ones in a group the first that matches.
    """
    result: dict[str, dict[str, EntryPoint]] = {}
    query = query.lower()

    for ep in _get_entry_point_cache().complete:
        matches = (include_groups and query in ep.group.lower()) or (
            include_names and query in ep.name.lower()
        )
        if (
            not matches
            and include_distributions
            and (name := _dist_name(ep))
            and _normalize_dist_name(query) in _normalize_dist_name(name)
        ):
            matches = True
        if matches:
            result.setdefault(ep.group, {}).setdefault(ep.name, ep)

    return result


def list_distributions() -> set[str]:
    """Get a set of all unique distribution names that provide entry points.

    Returns:
        Set of distribution names
    """
    return {name for ep in _get_entry_point_cache().complete if (name := _dist_name(ep))}


if __name__ == "__main__":
    # Create a registry for console scripts
    registry = ModuleEntryPointRegistry("pytest")
    print(registry.get_all())
