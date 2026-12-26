from collections.abc import Callable
from typing import Any

import pytest

from epregistry.epregistry import EntryPointRegistry, available_groups


# Constants for testing
CONSOLE_SCRIPTS = "console_scripts"  # This group exists in most Python installations
NONEXISTENT_GROUP = "nonexistent.group"
NONEXISTENT_NAME = "nonexistent.name"


def test_registry_initialization():
    """Test basic registry initialization."""
    registry = EntryPointRegistry[Any](CONSOLE_SCRIPTS)
    assert registry.group == CONSOLE_SCRIPTS


def test_registry_get_nonexistent_entry_point(
    registry: EntryPointRegistry[Callable[..., Any]],
):
    """Test getting a nonexistent entry point."""
    entry_point = registry.get(NONEXISTENT_NAME)
    assert entry_point is None


def test_registry_getitem_nonexistent(registry: EntryPointRegistry[Callable[..., Any]]):
    """Test __getitem__ with nonexistent entry point."""
    with pytest.raises(KeyError):
        _ = registry[NONEXISTENT_NAME]


def test_registry_iteration(registry: EntryPointRegistry[Callable[..., Any]]):
    """Test iteration over registry."""
    names = list(registry)
    assert isinstance(names, list)
    # At least one entry point should exist in console_scripts
    assert len(names) > 0


def test_registry_length(registry: EntryPointRegistry[Callable[..., Any]]):
    """Test len() operation on registry."""
    # Should have at least one console script
    assert len(registry) > 0


def test_registry_contains(add_dist: Callable[[str, str], None]):
    from importlib.metadata import EntryPoint

    group = "epregistry.test.membership"
    add_dist("plugin", f"[{group}]\ntool = os:getcwd\n")
    registry = EntryPointRegistry(group)
    assert "tool" in registry
    assert NONEXISTENT_NAME not in registry
    assert EntryPoint(name="tool", value="os:getcwd", group=group) in registry
    assert EntryPoint(name="tool", value="os:getpid", group=group) not in registry
    assert EntryPoint(name="missing", value="os:getcwd", group=group) not in registry


@pytest.mark.parametrize("value", [None, 1])
def test_registry_contains_unsupported_value(add_dist: Callable[[str, str], None], value: object):
    group = "epregistry.test.membership"
    add_dist("plugin", f"[{group}]\ntool = os:getcwd\n")
    assert value not in EntryPointRegistry(NONEXISTENT_GROUP)
    assert value not in EntryPointRegistry(group)


def test_registry_names(registry: EntryPointRegistry[Callable[..., Any]]):
    """Test getting list of entry point names."""
    names = registry.names()
    assert isinstance(names, list)
    assert len(names) > 0


def test_registry_get_all(registry: EntryPointRegistry[Callable[..., Any]]):
    """Test getting all entry points."""
    all_entry_points = registry.get_all()
    assert isinstance(all_entry_points, dict)
    assert len(all_entry_points) > 0


def test_registry_empty_group():
    """Test registry with empty group."""
    registry = EntryPointRegistry[Any](NONEXISTENT_GROUP)
    assert len(registry) == 0
    assert registry.names() == []


def test_available_groups():
    """Test getting available groups."""
    groups = available_groups()
    assert isinstance(groups, list)
    assert CONSOLE_SCRIPTS in groups


def test_get_metadata(registry: EntryPointRegistry[Callable[..., Any]]):
    """Test getting entry point metadata."""
    if len(registry) > 0:
        name = next(iter(registry)).name
        metadata = registry.get_metadata(name)
        assert isinstance(metadata, dict)
        assert "module" in metadata
        assert "attr" in metadata
        assert "dist" in metadata
        assert "version" in metadata


def test_get_metadata_nonexistent(registry: EntryPointRegistry[Callable[..., Any]]):
    """Test getting metadata for nonexistent entry point."""
    with pytest.raises(ValueError, match=r"No entry point named*"):
        registry.get_metadata(NONEXISTENT_NAME)


def test_generic_typing():
    """Test generic typing functionality."""
    registry = EntryPointRegistry[Callable[..., Any]](CONSOLE_SCRIPTS)
    assert isinstance(registry, EntryPointRegistry)


def test_load_missing_entry_point(registry: EntryPointRegistry[Callable[..., Any]]):
    """Test loading a nonexistent entry point."""
    result = registry.load(NONEXISTENT_NAME)
    assert result is None


@pytest.mark.parametrize(
    ("group", "expected_type"),
    [
        (CONSOLE_SCRIPTS, EntryPointRegistry[Callable[..., Any]]),
        ("pytest11", EntryPointRegistry[Any]),  # pytest plugins group
    ],
)
def test_registry_type_parameters(group: str, expected_type: type):
    """Test registry with different type parameters."""
    registry = expected_type(group)
    assert isinstance(registry, EntryPointRegistry)


def test_load_all_empty_group():
    """Test load_all() with empty group."""
    registry = EntryPointRegistry[Any](NONEXISTENT_GROUP)
    assert registry.load_all() == {}


def test_multiple_registries_same_cache():
    """Test that multiple registries share the same cache."""
    registry1 = EntryPointRegistry[Any](CONSOLE_SCRIPTS)
    registry2 = EntryPointRegistry[Any](CONSOLE_SCRIPTS)
    assert registry1._get_cache() is registry2._get_cache()


def test_unknown_group_does_not_create_phantom_group():
    from epregistry import available_groups, filter_entry_points

    registry = EntryPointRegistry[Any]("no.such.group.phantom")
    assert len(registry) == 0
    assert registry.names() == []
    assert "no.such.group.phantom" not in available_groups()
    assert "no.such.group.phantom" not in filter_entry_points(group="no.such.*")


def test_get_all_returns_copy():
    registry = EntryPointRegistry[Any](CONSOLE_SCRIPTS)
    eps = registry.get_all()
    eps["BOGUS"] = None  # ty: ignore[invalid-assignment]
    assert "BOGUS" not in registry.get_all()
    assert "BOGUS" not in EntryPointRegistry[Any](CONSOLE_SCRIPTS)


def test_clear_entry_point_cache_refreshes_registries(monkeypatch: pytest.MonkeyPatch):
    from importlib.metadata import EntryPoint

    from epregistry import clear_entry_point_cache, epregistry as mod

    registry = EntryPointRegistry[Any]("epregistry.test.refresh")
    assert len(registry) == 0
    ep = EntryPoint(name="late", value="os:getcwd", group="epregistry.test.refresh")
    monkeypatch.setattr(mod, "_entry_points", lambda: [ep])
    clear_entry_point_cache()
    try:
        assert registry.names() == ["late"]
        assert "epregistry.test.refresh" in mod.available_groups()
    finally:
        monkeypatch.undo()
        clear_entry_point_cache()
    assert len(registry) == 0


def test_cache_initialized_once_across_threads(monkeypatch: pytest.MonkeyPatch):
    import threading
    import time

    from epregistry import clear_entry_point_cache, epregistry as mod

    calls = 0

    def slow_entry_points():
        nonlocal calls
        calls += 1
        time.sleep(0.05)
        return []

    monkeypatch.setattr(mod, "_entry_points", slow_entry_points)
    clear_entry_point_cache()
    results: list[object] = []
    try:
        threads = [
            threading.Thread(target=lambda: results.append(mod._get_entry_point_cache()))
            for _ in range(8)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert calls == 1
        assert all(r is results[0] for r in results)
    finally:
        monkeypatch.undo()
        clear_entry_point_cache()


def test_same_name_keeps_first_entry_point(monkeypatch: pytest.MonkeyPatch):
    from importlib.metadata import EntryPoint

    from epregistry import clear_entry_point_cache, epregistry as mod

    first = EntryPoint(name="dup", value="os:getcwd", group="epregistry.test.dup")
    second = EntryPoint(name="dup", value="os:getpid", group="epregistry.test.dup")
    monkeypatch.setattr(mod, "_entry_points", lambda: [first, second])
    clear_entry_point_cache()
    try:
        assert EntryPointRegistry[Any]("epregistry.test.dup")["dup"] is first
    finally:
        monkeypatch.undo()
        clear_entry_point_cache()


@pytest.fixture
def broken_dists(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Put distributions with entry points but unusable metadata on sys.path.

    `ghost` has no METADATA at all (e.g. left over from an interrupted uninstall),
    `noname` has METADATA without a Name, and `latin1` has undecodable METADATA.
    """
    from epregistry import clear_caches

    ghost = tmp_path / "ghost-1.0.dist-info"
    ghost.mkdir()
    (ghost / "entry_points.txt").write_text("[epregistry.test.broken]\nghost = os:getcwd\n")
    noname = tmp_path / "noname-1.0.dist-info"
    noname.mkdir()
    (noname / "METADATA").write_text("Metadata-Version: 2.1\nVersion: 1.0\n")
    (noname / "entry_points.txt").write_text("[epregistry.test.broken]\nnoname = os:getpid\n")
    latin1 = tmp_path / "latin1-1.0.dist-info"
    latin1.mkdir()
    (latin1 / "METADATA").write_bytes(b"Name: latin1\nVersion: 1.0\nAuthor: Jos\xe9\n")
    (latin1 / "entry_points.txt").write_text("[epregistry.test.broken]\nlatin1 = os:getpid\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    clear_caches()
    yield
    monkeypatch.undo()
    clear_caches()


@pytest.mark.usefixtures("broken_dists")
def test_distributions_without_metadata_are_skipped():
    """Python 3.15 raises for missing metadata / Name (3.14 warns): no crash, no name.

    Failed before the fix on 3.15 (KeyError, MetadataNotFound) and, with warnings
    as errors, on 3.14 (DeprecationWarning from `metadata["Name"]`).
    """
    import warnings

    from epregistry import (
        filter_entry_points,
        get_packages_distributions,
        list_distributions,
        search_entry_points,
    )

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        registry = EntryPointRegistry[Any]("epregistry.test.broken")
        assert sorted(registry.names()) == ["ghost", "latin1", "noname"]
        assert "pytest" in list_distributions()
        assert None not in list_distributions()
        assert "epregistry.test.broken" in search_entry_points("broken")
        assert "epregistry.test.broken" not in search_entry_points("ghost", include_names=False)
        assert filter_entry_points(group="epregistry.test.broken", distribution="*") == {}
        assert "pytest" in get_packages_distributions()
        for name in ("ghost", "latin1", "noname"):
            metadata = registry.get_metadata(name)
            assert metadata["dist"] is None
        assert registry.get_metadata("latin1")["version"] is None
        assert registry.get_metadata("noname")["version"] == "1.0"


def test_registry_cache_is_read_only(registry: EntryPointRegistry[Callable[..., Any]]):
    """The public `cache` property can't be used to corrupt the shared cache.

    Failed before the fix: it returned the shared group dict itself.
    """
    with pytest.raises(TypeError):
        registry.cache["BOGUS"] = None  # ty: ignore[invalid-assignment]
    assert "BOGUS" not in EntryPointRegistry[Any](CONSOLE_SCRIPTS)


def test_get_all_entry_points():
    from epregistry import get_all_entry_points

    eps = get_all_entry_points()
    assert any(ep.group == CONSOLE_SCRIPTS and ep.name == "pytest" for ep in eps)
    # At least: several distributions can provide the same name
    assert len(eps) >= sum(len(EntryPointRegistry[Any](g)) for g in available_groups())


def test_load_all_skips_failing_entry_points(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    from importlib.metadata import EntryPoint
    import os

    from epregistry import clear_entry_point_cache, epregistry as mod

    group = "epregistry.test.load_all"
    good = EntryPoint(name="good", value="os:getcwd", group=group)
    bad = EntryPoint(name="bad", value="epregistry_no_such_module:x", group=group)
    monkeypatch.setattr(mod, "_entry_points", lambda: [good, bad])
    clear_entry_point_cache()
    try:
        with caplog.at_level("WARNING", logger="epregistry"):
            loaded = EntryPointRegistry[Callable[..., Any]](group).load_all()
        assert loaded == {"good": os.getcwd}
        assert "'bad'" in caplog.text
    finally:
        monkeypatch.undo()
        clear_entry_point_cache()


def test_get_extension_point_dir(monkeypatch: pytest.MonkeyPatch):
    from importlib.metadata import EntryPoint
    import pathlib

    from epregistry import clear_entry_point_cache, epregistry as mod

    group = "epregistry.test.dir"
    ep = EntryPoint(name="registry", value="epregistry.epregistry", group=group)
    monkeypatch.setattr(mod, "_entry_points", lambda: [ep])
    clear_entry_point_cache()
    try:
        path = EntryPointRegistry[Any](group).get_extension_point_dir("registry")
        assert path == pathlib.Path(mod.__file__).resolve().parent
    finally:
        monkeypatch.undo()
        clear_entry_point_cache()


def test_get_extension_point_dir_errors(monkeypatch: pytest.MonkeyPatch):
    """Regression: bare asserts (skipped under -O, then a confusing TypeError)."""
    from importlib.metadata import EntryPoint

    from epregistry import clear_entry_point_cache, epregistry as mod

    group = "epregistry.test.dir_errors"
    ep = EntryPoint(name="func", value="epregistry.epregistry:clear_entry_point_cache", group=group)
    monkeypatch.setattr(mod, "_entry_points", lambda: [ep])
    clear_entry_point_cache()
    try:
        registry = EntryPointRegistry[Any](group)
        with pytest.raises(KeyError, match="No entry point 'missing'"):
            registry.get_extension_point_dir("missing")
        with pytest.raises(TypeError, match="without a __file__"):
            registry.get_extension_point_dir("func")
    finally:
        monkeypatch.undo()
        clear_entry_point_cache()


def test_filter_entry_points():
    from epregistry import filter_entry_points

    result = filter_entry_points(group="console_*", name_pattern="PY?EST")
    assert list(result) == [CONSOLE_SCRIPTS]
    assert "pytest" in result[CONSOLE_SCRIPTS]
    assert all(name.lower().startswith("py") for name in result[CONSOLE_SCRIPTS])
    by_dist = filter_entry_points(distribution="pytest")
    assert "pytest" in by_dist[CONSOLE_SCRIPTS]
    assert filter_entry_points(group="no.such.group*") == {}


def test_search_entry_points():
    from epregistry import search_entry_points

    by_name = search_entry_points("py.test", include_groups=False, include_distributions=False)
    assert "py.test" in by_name[CONSOLE_SCRIPTS]
    by_group = search_entry_points("CONSOLE_SCR", include_names=False)
    assert by_group[CONSOLE_SCRIPTS] == EntryPointRegistry[Any](CONSOLE_SCRIPTS).get_all()
    nothing = search_entry_points(
        "pytest", include_groups=False, include_names=False, include_distributions=False
    )
    assert nothing == {}


def test_list_distributions():
    from epregistry import list_distributions

    dists = list_distributions()
    assert {"pytest", "pytest-cov"} <= dists


def test_repr():
    assert repr(EntryPointRegistry[Any](CONSOLE_SCRIPTS)) == "EntryPointRegistry('console_scripts')"


def test_broken_entry_points_file_skips_only_that_distribution(
    tmp_path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """A malformed or undecodable entry_points.txt drops that distribution only.

    Failed before the fix: `importlib.metadata.entry_points()` parses all files in
    one go, so one broken distribution on sys.path made every registry, group
    listing and search raise (TypeError / ValueError / UnicodeDecodeError).
    """
    from epregistry import clear_caches

    group = "epregistry.test.badfile"
    for name, content in [
        ("noequals", b"[epregistry.test.badfile]\nnoequals\n"),
        ("latin1", b"[epregistry.test.badfile]\nlatin1 = os:getcwd # \xe9\n"),
        ("good", b"[epregistry.test.badfile]\ngood = os:getpid\n"),
    ]:
        dist = tmp_path / f"{name}-1.0.dist-info"
        dist.mkdir()
        (dist / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
        (dist / "entry_points.txt").write_bytes(content)
    monkeypatch.syspath_prepend(str(tmp_path))
    clear_caches()
    try:
        with caplog.at_level("WARNING", logger="epregistry"):
            assert EntryPointRegistry[Any](group).names() == ["good"]
        assert group in available_groups()
        assert "noequals" in caplog.text
        assert "latin1" in caplog.text
    finally:
        monkeypatch.undo()
        clear_caches()


def test_shadowed_distribution_entry_points_are_ignored(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Like importlib.metadata: of two same-named distributions only the first counts."""
    from epregistry import clear_caches

    group = "epregistry.test.shadow"
    for sub, ep in [("a", "first = os:getcwd"), ("b", "second = os:getpid")]:
        dist = tmp_path / sub / "shadow-1.0.dist-info"
        dist.mkdir(parents=True)
        (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: shadow\nVersion: 1.0\n")
        (dist / "entry_points.txt").write_text(f"[{group}]\n{ep}\n")
    monkeypatch.syspath_prepend(str(tmp_path / "b"))
    monkeypatch.syspath_prepend(str(tmp_path / "a"))
    clear_caches()
    try:
        assert EntryPointRegistry[Any](group).names() == ["first"]
    finally:
        monkeypatch.undo()
        clear_caches()


@pytest.fixture
def add_dist(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Return a function that puts a distribution with entry points on sys.path."""
    from epregistry import clear_caches

    def add(name: str, entry_points: str) -> None:
        info = tmp_path / f"{name}-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
        (info / "entry_points.txt").write_text(entry_points)
        clear_caches()

    monkeypatch.syspath_prepend(str(tmp_path))
    yield add
    monkeypatch.undo()
    clear_caches()


def test_invalid_entry_point_value(add_dist: Callable[[str, str], None]):
    """An invalid module name in one distribution doesn't break the others.

    Failed before the fix on 3.14 with a bare AssertionError.
    """
    from epregistry import ModuleEntryPointRegistry

    add_dist("my_cli", "[console_scripts]\nmy-cli = my-cli:main\n")
    add_dist("other", "[console_scripts]\nother = my.other:main\n")
    assert [ep.name for ep in ModuleEntryPointRegistry("my").get_group("console_scripts")] == [
        "other"
    ]
    # 3.15 skips the whole distribution
    error = "has an invalid value: 'my-cli:main'|No entry point named 'my-cli'"
    with pytest.raises(ValueError, match=error):
        EntryPointRegistry[Any]("console_scripts").get_metadata("my-cli")


@pytest.mark.parametrize(
    ("distribution", "found"),
    [
        ("my_plug.extra", True),
        ("my-plug-extra", True),
        ("My.Plug--Extra", True),
        ("my-plug*", True),
        ("*plug-?xtra", True),
        ("my[_]plug.extra", True),
        ("my[-_]plug-extra", True),
        ("myplug-extra", False),
        ("my-plug", False),
    ],
)
def test_filter_by_distribution_ignores_separators(
    add_dist: Callable[[str, str], None], distribution: str, found: bool
):
    from epregistry import filter_entry_points

    add_dist("my_plug.extra", "[epregistry.test.names]\nx = os:getcwd\n")
    result = filter_entry_points(distribution=distribution)
    assert ("epregistry.test.names" in result) is found


@pytest.mark.parametrize("query", ["my-plug", "my_plug", "Plug-extra", "plug.extra", "-plug"])
def test_search_in_distributions_ignores_separators(
    add_dist: Callable[[str, str], None], query: str
):
    from epregistry import search_entry_points

    add_dist("my_plug.extra", "[epregistry.test.names]\nsome_name = os:getcwd\n")
    assert "epregistry.test.names" in search_entry_points(query)
    # other names are compared as they are
    assert "epregistry.test.names" not in search_entry_points("some-name")


@pytest.fixture
def same_names(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Two distributions with the same entry point name; `epr-first` is first on sys.path."""
    from epregistry import clear_caches

    for name, value in (("epr-second", "os.path:join"), ("epr-first", "os:getcwd")):
        info = tmp_path / name / f"{name.replace('-', '_')}-1.0.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
        (info / "entry_points.txt").write_text(f"[epregistry.test.same]\nrun = {value}\n")
        monkeypatch.syspath_prepend(str(tmp_path / name))
    clear_caches()
    yield "epregistry.test.same"
    monkeypatch.undo()
    clear_caches()


def test_same_name_is_found_for_its_own_distribution(same_names: str):
    """Failed before the fix: the second one was only in `importlib.metadata`."""
    from epregistry import filter_entry_points, list_distributions, search_entry_points

    for name, value in (("epr-first", "os:getcwd"), ("epr-second", "os.path:join")):
        for found in (filter_entry_points(distribution=name), search_entry_points(name)):
            assert {n: ep.value for n, ep in found[same_names].items()} == {"run": value}
        assert name in list_distributions()


def test_same_name_without_distribution_is_the_first(same_names: str):
    from epregistry import filter_entry_points, search_entry_points

    first = EntryPointRegistry[Any](same_names).get_all()
    assert first["run"].value == "os:getcwd"
    assert filter_entry_points(group=same_names) == {same_names: first}
    assert search_entry_points(same_names) == {same_names: first}


def test_get_all_entry_points_contains_same_names(same_names: str):
    from epregistry import get_all_entry_points

    values = [ep.value for ep in get_all_entry_points() if ep.group == same_names]
    assert values == ["os:getcwd", "os.path:join"]


def test_module_registry_contains_same_names(same_names: str):
    """Failed before the fix: entry points of `os.path` and with them the group were missing."""
    from epregistry import ModuleEntryPointRegistry

    registry = ModuleEntryPointRegistry[Any]("os.path")
    assert [ep.value for ep in registry.get_group(same_names)] == ["os.path:join"]
    assert len(ModuleEntryPointRegistry[Any]("os").load_group(same_names)) == 2  # noqa: PLR2004
    assert len(ModuleEntryPointRegistry[Any]().get_group(same_names)) == 2  # noqa: PLR2004
