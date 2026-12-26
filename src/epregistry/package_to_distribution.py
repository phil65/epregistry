import ast
import contextlib
from functools import cache, lru_cache
from importlib.metadata import distributions
import inspect
from pathlib import Path
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, overload

from epregistry.epregistry import _dist_metadata, _read_dist_file, clear_entry_point_cache


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from importlib.metadata import Distribution, PackagePath


# Modules that editable installs of some build backends consist of: `_editable_impl_<name>`
# (`editables` library), `_<name>_editable_loader` (meson-python), `_editable_skbc_<name>` and
# `_<name>_editable` (scikit-build-core, the latter up to 0.11)
_EDITABLE_HELPER = re.compile(r"_editable_(impl|skbc)_\w+|_\w+_editable(_loader)?")
# What the helpers of meson-python and scikit-build-core call with the names of the modules
_EDITABLE_HELPER_CALLS = {"install", "install_inplace", "MesonpyMetaFinder"}


def _dist_name(dist: Distribution) -> str | None:
    """Return the Name of a distribution, None if it has no metadata or no Name."""
    metadata = _dist_metadata(dist)
    return metadata.get("Name") if metadata is not None else None


def _dist_files(dist: Distribution) -> Sequence[PackagePath]:
    """Return recorded files, or an empty sequence if the file list is unreadable."""
    return _read_dist_file(dist, "file list", lambda: dist.files) or ()


def _top_level_names(dist: Distribution) -> set[str]:
    """Return the top-level names of a distribution.

    Like `packages_distributions()`, but without files and folders that aren't modules.
    """
    declared = _read_dist_file(dist, "top_level.txt", lambda: dist.read_text("top_level.txt"))
    if declared_names := (declared or "").split():
        return set(declared_names)
    names: set[str] = set()
    for file in _dist_files(dist):
        if len(file.parts) > 1:
            names.add(file.parts[0])
        elif file.suffix == ".py" and _EDITABLE_HELPER.fullmatch(file.stem):
            names |= _mapped_packages(file)
        elif name := inspect.getmodulename(file):  # None e.g. for a LICENSE file
            names.add(name)
    # pip records the bytecode of single modules as __pycache__/<name>.cpython-314.pyc
    return {name for name in names if "." not in name and name != "__pycache__"}


def _mapped_packages(helper: PackagePath) -> set[str]:
    """Return the top-level packages the helper module of an editable install makes importable.

    Build backends that use the `editables` library (hatchling with `dev-mode-exact`,
    pdm-backend with `editable-backend = "editables"`) install this module instead of the
    package, with lines like `F.map_module('foo.bar', '/path/to/foo/bar/__init__.py')`.
    Those of meson-python and scikit-build-core end with a call like
    `install('dist-name', {'foo'}, ...)` or `install({'foo.bar': '/path/to/bar.py'}, ...)`,
    in a function if they are started by a `.start` file (Python 3.15).
    """
    try:
        content = helper.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return set()
    if helper.name.startswith("_editable_impl_"):
        return set(re.findall(r"^F\.map_module\(['\"](\w+)", content, re.MULTILINE))
    try:
        tree = ast.parse(content)
    except SyntaxError, ValueError:
        return set()
    modules: set[str] = set()
    for node in ast.walk(tree):
        match node:
            case ast.Call(func=ast.Name(id=name)) if name in _EDITABLE_HELPER_CALLS:
                # The second argument of install_inplace() are directories
                for arg in node.args[: 1 if name == "install_inplace" else 2]:
                    with contextlib.suppress(ValueError):  # not a literal
                        value = ast.literal_eval(arg)
                        if isinstance(value, dict | set | list):
                            modules.update(map(str, value))
    names = {module.partition(".")[0] for module in modules}
    return {name for name in names if name.isidentifier()}


def _add_dist(mapping: dict[str, list[str]], package: str, name: str) -> None:
    """Add a distribution to a package, once.

    A distribution can be found twice: a setuptools editable install with a src layout has
    a `.dist-info` in site-packages and an `.egg-info` in the source folder.
    """
    if name not in (dists := mapping.setdefault(package, [])):
        dists.append(name)


def _named_distributions() -> list[tuple[str, Distribution]]:
    """Return all distributions that have a name, in a stable order.

    `distributions()` lists the directories in sys.path order, but the distributions of
    one directory like the file system does: those are sorted by name here.
    """
    found: list[tuple[int, str, str, Distribution]] = []
    directories: dict[str | None, int] = {}
    for dist in distributions():
        if name := _dist_name(dist):
            directory = _read_dist_file(dist, "location", lambda d=dist: str(d.locate_file("")))
            position = directories.setdefault(directory, len(directories))
            found.append((position, _normalize_dist(name), name, dist))
    found.sort(key=lambda item: item[:3])
    return [(name, dist) for *_, name, dist in found]


def _packages_distributions() -> dict[str, list[str]]:
    """Like `importlib.metadata.packages_distributions()`, skipping broken distributions.

    For a distribution without metadata (e.g. left over from an interrupted uninstall)
    the original has the name None on Python 3.14 and raises on 3.15. It also lists
    `__pycache__` and files without a suffix as packages.
    """
    result: dict[str, list[str]] = {}
    for name, dist in _named_distributions():
        for pkg in _top_level_names(dist):
            _add_dist(result, pkg, name)
    return result


def _editable_packages(dist: Distribution) -> set[str]:
    """Guess the top-level packages of a .pth-based editable install.

    Editable installs from some build backends (e.g. uv_build) only ship a `.pth`
    file pointing to the source directory, so `packages_distributions()` finds no
    top-level names for them. This checks whether the normalized distribution name
    exists as a package or module in one of the directories listed in those
    `.pth` files.

    Args:
        dist: The distribution to inspect

    Returns:
        The set of top-level package names found (empty or a single name)
    """
    name = _dist_name(dist)
    if not name:
        return set()
    candidate = name.lower().replace("-", "_").replace(".", "_")
    for file in _dist_files(dist):
        if file.suffix != ".pth":
            continue
        try:
            # utf-8-sig: `site` accepts a BOM too
            content = file.read_text(encoding="utf-8-sig")
        except OSError, UnicodeDecodeError:
            continue
        # Like `site`: relative lines are relative to the directory of the .pth file
        site_dir = Path(file.locate()).parent
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(("#", "import ", "import\t")):
                continue
            directory = site_dir / line
            if (directory / candidate / "__init__.py").is_file() or (
                directory / f"{candidate}.py"
            ).is_file():
                return {candidate}
    return set()


def _normalize_dist(name: str) -> str:
    """Normalize a distribution name like PEP 503 (runs of `-`, `_`, `.` are equal)."""
    return re.sub(r"[-_.]+", "_", name).lower()


def _normalize(name: str) -> str:
    """Normalize a package or distribution name for matching (not for importing)."""
    return name.lower().replace("-", "_").replace(".", "_").lstrip("_")


def _primary_package(distribution_name: str, packages: Iterable[str]) -> str | None:
    """Pick the primary top-level package of a distribution, deterministically.

    Prefers the package whose normalized name equals the normalized distribution
    name; otherwise names without a leading underscore, then the shortest, then
    alphabetical order. Returns the real (importable) name.
    """
    candidates = sorted(packages, key=lambda p: (p.startswith("_"), len(p), p))
    if not candidates:
        return None
    target = _normalize(distribution_name)
    return next((p for p in candidates if _normalize(p) == target), candidates[0])


def _primary_distribution(package_name: str, dists: Sequence[str]) -> str:
    """Pick the distribution a package belongs to if several install files into it.

    Prefers the one named like the package (plugins often add modules to the package
    of the application), otherwise the first one.
    """
    target = _normalize(package_name)
    return next((dist for dist in dists if _normalize(dist) == target), dists[0])


@cache
def get_packages_distributions() -> Mapping[str, Sequence[str]]:
    """Cached mapping of top-level packages to their distributions (read-only).

    Like `importlib.metadata.packages_distributions()`, but without distributions
    that have no name, and with packages of .pth-based editable installs.
    """
    mapping = {pkg: list(dists) for pkg, dists in _packages_distributions().items()}
    known = {dist for dists in mapping.values() for dist in dists}
    for name, dist in _named_distributions():
        if name in known:
            continue
        for pkg in _editable_packages(dist):
            _add_dist(mapping, pkg, name)
    return MappingProxyType({pkg: tuple(dists) for pkg, dists in mapping.items()})


@cache
def _get_normalized_pkg_dist_map() -> dict[str, str]:
    """Cache the normalized package to distribution mapping.

    Returns:
        A dictionary mapping normalized package names to their distribution names.
    """
    result = {
        pkg.lower().replace("-", "_"): _primary_distribution(pkg, dists)
        for pkg, dists in get_packages_distributions().items()
    }
    # Names without leading underscore must not replace another package's real name
    for pkg, dist in list(result.items()):
        result.setdefault(pkg.lstrip("_"), dist)
    return result


@cache
def _get_normalized_dist_pkg_map() -> Mapping[str, frozenset[str]]:
    """Cache the normalized distribution to package mapping.

    Returns:
        A mapping of normalized distribution names to their (real) package names.
    """
    result: dict[str, set[str]] = {}
    for pkg, dists in get_packages_distributions().items():
        for dist in dists:
            normalized_dist = _normalize_dist(dist)
            result.setdefault(normalized_dist, set()).add(pkg)
    return MappingProxyType({dist: frozenset(pkgs) for dist, pkgs in result.items()})


@lru_cache(maxsize=1024)
def _package_to_distributions_impl(package_name: str) -> Sequence[str] | None:
    return get_packages_distributions().get(package_name)


def package_to_distributions(package_name: str) -> list[str] | None:
    """Convert a package name to all its distribution names.

    Args:
        package_name: The name of the package

    Returns:
        List of distribution names if found, None otherwise.

    Example:
        >>> package_to_distributions('zope')  # namespace package
        ['zope.interface', 'zope.event']  # if both are installed
        >>> package_to_distributions('requests')
        ['requests']
        >>> package_to_distributions('nonexistent')
        None

    Notes:
        For namespace packages (like 'zope'), returns all related distributions.
        This is particularly useful for examining namespace package relationships.
    """
    dists = _package_to_distributions_impl(package_name)
    return list(dists) if dists is not None else None


@lru_cache(maxsize=1024)
def package_to_distribution(package_name: str) -> str | None:
    """Convert a package name to its distribution name.

    If several distributions install files into the package, returns the one named like
    the package, else the first one (sys.path order, then alphabetical). Use
    package_to_distributions() to get all of them.

    Args:
        package_name: The name of the package

    Returns:
        The distribution name if found, None otherwise

    Example:
        >>> package_to_distribution('PIL')
        'Pillow'
        >>> package_to_distribution('requests')
        'requests'
        >>> package_to_distribution('nonexistent')
        None
    """
    if not isinstance(package_name, str):
        msg = "Package name must be a string"
        raise TypeError(msg)

    # First try direct lookup
    pkg_dist_map = get_packages_distributions()
    if package_name in pkg_dist_map:
        return _primary_distribution(package_name, pkg_dist_map[package_name])

    # Try normalized lookup with and without underscore prefix
    try:
        normalized_package = package_name.lower().replace("-", "_")
    except (TypeError, AttributeError) as e:
        msg = "Package name must be a string"
        raise TypeError(msg) from e

    normalized_map = _get_normalized_pkg_dist_map()

    # Try exact match first
    if normalized_package in normalized_map:
        return normalized_map[normalized_package]

    # Try without underscore prefix
    clean_package = normalized_package.lstrip("_")
    if clean_package != normalized_package and clean_package in normalized_map:
        return normalized_map[clean_package]
    return None


# Create the implementation separately for type checking
@lru_cache(maxsize=1024)
def _distribution_to_package_impl(distribution_name: str, *, fallback: bool = False) -> str | None:
    result = _primary_package(distribution_name, distribution_to_packages(distribution_name))
    if result is None and fallback:
        return distribution_name.replace("-", "_").lower()
    return result


@overload
def distribution_to_package(distribution_name: str, *, fallback: Literal[True]) -> str: ...


@overload
def distribution_to_package(
    distribution_name: str, *, fallback: Literal[False] = False
) -> str | None: ...


def distribution_to_package(distribution_name: str, *, fallback: bool = False) -> str | None:
    """Convert a distribution name to its primary package name.

    If a distribution provides multiple packages, returns the primary one: the
    package named like the distribution, else the shortest name without a leading
    underscore (ties broken alphabetically). Use distribution_to_packages() to get
    all packages.

    Args:
        distribution_name: The name of the distribution
        fallback: Returns a normalized best guess even if no mapping found

    Returns:
        The primary package name if found, None otherwise

    Example:
        >>> distribution_to_package('Pillow')
        'PIL'
        >>> distribution_to_package('requests')
        'requests'
        >>> distribution_to_package('nonexistent')
        None
    """
    return _distribution_to_package_impl(distribution_name, fallback=fallback)


@lru_cache(maxsize=1024)
def distribution_to_packages(distribution_name: str) -> frozenset[str]:
    """Convert a distribution name to all its package names.

    The name is matched normalized (PEP 503: case-insensitive, `-`, `_` and `.`
    are equal).

    Args:
        distribution_name: The name of the distribution

    Returns:
        A frozenset of the (importable) top-level package names of the distribution

    Example:
        >>> distribution_to_packages('Pillow')
        {'PIL'}
        >>> distribution_to_packages('python-dateutil')
        {'dateutil'}
        >>> distribution_to_packages('nonexistent')
        set()
    """
    normalized_dist = _normalize_dist(distribution_name)
    normalized_map = _get_normalized_dist_pkg_map()
    return normalized_map.get(normalized_dist, frozenset())


def clear_caches() -> None:
    """Clear all function caches, the entry point cache included.

    This should be called when the underlying package distributions might have changed,
    for example after installing or removing packages.

    Example:
        >>> clear_caches()  # Clear all cached mappings
    """
    # Dependencies before the caches built from them: a lookup in another thread
    # refills a cache either from already cleared (fresh) data or before that cache
    # is cleared itself. Only a lookup that read the old data before this call
    # started can still store it (no lock around the functools caches).
    get_packages_distributions.cache_clear()
    _get_normalized_pkg_dist_map.cache_clear()
    _get_normalized_dist_pkg_map.cache_clear()
    _package_to_distributions_impl.cache_clear()
    package_to_distribution.cache_clear()
    distribution_to_packages.cache_clear()
    _distribution_to_package_impl.cache_clear()
    clear_entry_point_cache()


def get_cache_info() -> dict[str, str]:
    """Get information about the current state of all caches.

    Returns:
        A dictionary with cache statistics for each cached function

    Example:
        >>> info = get_cache_info()
        >>> print(info['package_to_distribution'])
        'CacheInfo(hits=42, misses=10, maxsize=1024, currsize=10)'
    """
    return {
        "normalized_pkg_dist_map": str(_get_normalized_pkg_dist_map.cache_info()),
        "normalized_dist_pkg_map": str(_get_normalized_dist_pkg_map.cache_info()),
        "get_packages_distributions": str(get_packages_distributions.cache_info()),
        "package_to_distribution": str(package_to_distribution.cache_info()),
        "package_to_distributions": str(_package_to_distributions_impl.cache_info()),
        "distribution_to_package": str(_distribution_to_package_impl.cache_info()),
        "distribution_to_packages": str(distribution_to_packages.cache_info()),
    }


if __name__ == "__main__":
    # Basic usage
    print(package_to_distribution("PIL"))  # 'Pillow'
    print(distribution_to_package("Pillow"))  # 'PIL'
    print(distribution_to_packages("python-dateutil"))  # {'dateutil'}

    # Case insensitive
    print(package_to_distribution("pil"))  # 'Pillow'
    print(distribution_to_packages("Python-DateUtil"))  # {'dateutil'}

    # Cache information
    print(get_cache_info())

    # Clear caches if needed
    clear_caches()
