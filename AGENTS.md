# AGENTS.md

## Overview

`epregistry` is a small, dependency-free library around `importlib.metadata`: cached,
generically typed registries for entry points (by group or by module), discovery/search
helpers, and package-name <-> distribution-name conversion. It is used by other projects
(e.g. mknodes), so treat the public API in `src/epregistry/__init__.py` as stable.

## Architecture

- `src/epregistry/epregistry.py`: entry point registries.
  - `_get_entry_point_cache()` builds the module-global `_entry_point_cache` once, under a
    lock (double-checked); every registry and helper shares it. `by_name`
    (`{group: {name: EntryPoint}}`, first of same-named entry points wins, the groups are
    `MappingProxyType`) is for `EntryPointRegistry`, `complete` (all entry points) for
    `ModuleEntryPointRegistry` and the free functions; those that return names choose the
    first after filtering. `clear_entry_point_cache()` drops it (and the per-Distribution name
    cache `_dist_names` used by the search/filter helpers).
  - `_entry_points()`: like `importlib.metadata.entry_points()` (first of same-named
    distributions wins), but a distribution whose `entry_points.txt` can't be read or
    parsed is logged and skipped instead of breaking every lookup. Tests patch it.
  - `_dist_metadata()` / `_dist_name()`: distribution metadata tolerant of `.dist-info`
    directories without METADATA or Name (Python 3.15 raises `MetadataNotFound` /
    `KeyError` there; the name is then `None`).
  - `_entry_point_module()`: `ep.module`, or `None` for an invalid value like
    `my-cli:main` (3.14 raises `AssertionError` for it, 3.16 `ValueError`, 3.15 skips the
    distribution).
  - `EntryPointRegistry[T]`: view on one group (`get`, `load`, `__getitem__`, `names`,
    `get_all`, `load_all`, `get_metadata`, `get_extension_point_dir`). Looks the group up
    on each access (an unknown group is empty and never added); `get_all()` returns a copy.
  - `ModuleEntryPointRegistry[T]`: view on all entry points whose `ep.module` equals the
    given module or starts with `"<module>."` (all of them for `module=None`), grouped by
    group. Per-instance view stored with its source cache in one attribute (`_view`), rebuilt
    when the global cache was refreshed; `get_all`/`get_group` return copies.
  - `_load_entry_points()`: used by `load_all`/`load_group` of both; entry points that fail
    to load are logged and left out.
  - Free functions: `available_groups`, `filter_entry_points` (fnmatch wildcards,
    case-insensitive), `search_entry_points` (substring; both compare distribution names
    normalized like PEP 503), `list_distributions`,
    `get_all_entry_points`.
- `src/epregistry/package_to_distribution.py`: name conversion.
  - `_packages_distributions()`: like `importlib.metadata.packages_distributions()`, but
    skips distributions without a name (the original has the name `None` for them on 3.14
    and raises on 3.15). Tests patch it.
  - `get_packages_distributions()` (cached) also adds packages of `.pth`-based editable
    installs (uv_build editables only ship a `.pth` file) via `_editable_packages()`.
  - `_mapped_packages()` reads the packages from the helper modules that editable installs
    made with the `editables` library, meson-python or scikit-build-core consist of. They
    are recognized by name (`_EDITABLE_HELPER`), not by the `.pth` file: ordinary packages
    have `.pth` files that import them, too.
  - Normalized lookup maps (`_get_normalized_pkg_dist_map`, `_get_normalized_dist_pkg_map`)
    lowercase and map `-` to `_` (distribution names like PEP 503: `-`, `_`, `.`); leading
    underscores are stripped only for matching, the returned package names are the real
    (importable) ones. `.pth` lines are read like `site` does (relative to the `.pth`
    directory, BOM allowed).
  - Cached results are read-only (`MappingProxyType`, tuples, `frozenset`) or copies, so
    callers can't corrupt the caches.
  - `package_to_distribution(s)`, `distribution_to_package(s)` (`fallback=True` returns a
    normalized guess instead of `None`), `clear_caches()` (also clears the entry point
    cache; clears in dependency order, base mapping first), `get_cache_info()`. `distribution_to_package` picks deterministically
    (`_primary_package`: the package named like the distribution, else no leading
    underscore, shortest, alphabetical), `package_to_distribution` too
    (`_primary_distribution`: the distribution named like the package, else the first in
    sys.path order, within a directory alphabetical: `_named_distributions`).
- `src/epregistry/log.py`: `get_logger()` helper (currently not used internally).
- `src/epregistry/__init__.py`: public re-exports and `__all__`; `__version__` comes from
  installed metadata.

## Where to look

| Task | File |
| --- | --- |
| Group/module registry behavior, caching | `src/epregistry/epregistry.py` |
| Search / filter / discovery helpers | `src/epregistry/epregistry.py` (bottom) |
| Package <-> distribution mapping, editable installs | `src/epregistry/package_to_distribution.py` |
| Public API surface | `src/epregistry/__init__.py` |
| Tests | `tests/test_epregistry.py`, `tests/test_module_epregistry.py`, `tests/test_package_to_distribution.py`, `tests/test_threading.py` (concurrency stress), fixtures in `tests/conftest.py` |
| CI | `.github/workflows/build.yml`, `.github/workflows/documentation.yml` |
| Dev tasks | `duties.py` |

## Commands

```bash
uv sync --all-extras                 # setup (default groups: dev, lint, docs)
uv run pytest                        # tests (duty: `uv run duty test`; CI: `-n auto`)
uv run ruff check . && uv run ruff format --check .   # lint (ruff/ty pinned in the lint group)
uv run ty check                      # type check, src/ only; warnings fail CI
uv run deptry src                    # dependency hygiene
uv run mknodes build          # docs (duty: `uv run duty build`; `serve` to preview)
uv build                             # build sdist/wheel (uv_build backend)
uv run duty lint                     # ruff fix + format + ty (duty comes in via the docs group)
uv run duty version patch            # bump version, commit and tag (owner only)
```

## Conventions

- Python >= 3.14; PEP 695 generics with defaults (`class EntryPointRegistry[T = Any]`).
- No `from __future__ import annotations` (PEP 649; banned via ruff TID251); type-only imports under `TYPE_CHECKING`.
- Google-style docstrings without types in `Args`; ruff config (line length 100, preview
  formatting, wide rule set) is in `pyproject.toml`. Markdown code blocks (README) are
  ruff-formatted too.
- Tests are plain pytest functions (no classes). They run against the real installed
  environment (`console_scripts`, `pytest11`, `_pytest` module, `PyYAML`,
  `python-dateutil`), so dev dependencies matter.
- No runtime dependencies; keep it that way.

## Pitfalls

- Copier-managed project (`.copier-answers.yml`, template `copier-phil65`). Workflows,
  `duties.py`, `.pre-commit-config.yaml` and most of `pyproject.toml` come from the template;
  avoid hand-editing them. Add dependencies only below the `# Only add below (Copier)` markers.
- The global entry point cache is filled once per process: entry points of packages
  installed later are only seen after `clear_entry_point_cache()` / `clear_caches()`.
- The module-level caches must stay safe on free-threaded Python (CI runs a 3.14t job,
  allowed to fail): build shared state under a lock or publish it in one assignment, hand
  out read-only objects or copies. `tests/test_threading.py` stresses this.
- Tests mutate the process-wide caches (monkeypatched `_entry_points` /
  `_packages_distributions`) and must clear them in `finally`; CI runs them with
  pytest-xdist (one process per worker).
- `get_extension_point_dir()` only works for loaded objects with a `__file__` (modules);
  it asserts otherwise.
- Editable-install detection with `.pth` files only covers the case where the normalized
  distribution name is a package/module in a directory listed there. Editables whose import
  name differs from the distribution name still return `None` (use `fallback=True`). Installs
  made with the `editables` library list their packages (`_mapped_packages()`).
- pytest >= 9: pytest's console scripts point to `_pytest.config`, not `pytest`.
- `uv.lock` is gitignored. The docs group pulls in a large dependency tree (mknodes).
- Template v2.18: pytest runs in the pre-push hook, not on commit (`prek install` sets
  up the hook types).
