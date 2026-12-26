import pytest

from epregistry.package_to_distribution import (
    _get_normalized_dist_pkg_map,
    _get_normalized_pkg_dist_map,
    clear_caches,
    distribution_to_package,
    distribution_to_packages,
    get_cache_info,
    get_packages_distributions,
    package_to_distribution,
)


# Constants
KNOWN_PACKAGE = "yaml"
KNOWN_DISTRIBUTION = "PyYAML"
NONEXISTENT_PACKAGE = "this_package_does_not_exist_123456789"
NONEXISTENT_DISTRIBUTION = "this_distribution_does_not_exist_123456789"
MIXED_CASE_PACKAGE = "PyYAML"
HYPHENATED_NAME = "python-dateutil"
NORMALIZED_HYPHENATED_NAME = "python_dateutil"


@pytest.fixture(autouse=True)
def _clear_all_caches():
    """Clear all caches before each test."""
    clear_caches()


def test_package_to_distribution_known():
    """Test converting known package to distribution."""
    result = package_to_distribution(KNOWN_PACKAGE)
    assert isinstance(result, str)
    assert result == KNOWN_DISTRIBUTION


def test_package_to_distribution_nonexistent():
    """Test converting nonexistent package."""
    assert package_to_distribution(NONEXISTENT_PACKAGE) is None


def test_package_to_distribution_case_insensitive():
    """Test case insensitivity of package lookup."""
    original = package_to_distribution(KNOWN_PACKAGE)
    lower = package_to_distribution(KNOWN_PACKAGE.lower())
    upper = package_to_distribution(KNOWN_PACKAGE.upper())
    assert original == lower == upper


def test_distribution_to_package_known():
    """Test converting known distribution to package."""
    result = distribution_to_package(KNOWN_DISTRIBUTION)
    assert isinstance(result, str)
    assert result == KNOWN_PACKAGE


def test_distribution_to_package_nonexistent():
    """Test converting nonexistent distribution."""
    assert distribution_to_package(NONEXISTENT_DISTRIBUTION) is None


def test_distribution_to_package_case_insensitive():
    """Test case insensitivity of distribution lookup."""
    original = distribution_to_package(KNOWN_DISTRIBUTION)
    lower = distribution_to_package(KNOWN_DISTRIBUTION.lower())
    upper = distribution_to_package(KNOWN_DISTRIBUTION.upper())
    assert original == lower == upper


def test_distribution_to_packages_known():
    """Test converting known distribution to package set."""
    packages = distribution_to_packages(KNOWN_DISTRIBUTION)
    assert isinstance(packages, frozenset)
    assert len(packages) > 0
    assert KNOWN_PACKAGE in packages


def test_distribution_to_packages_nonexistent():
    """Test converting nonexistent distribution to package set."""
    assert distribution_to_packages(NONEXISTENT_DISTRIBUTION) == set()


def test_distribution_to_packages_case_insensitive():
    """Test case insensitivity of distribution to packages lookup."""
    original = distribution_to_packages(KNOWN_DISTRIBUTION)
    lower = distribution_to_packages(KNOWN_DISTRIBUTION.lower())
    upper = distribution_to_packages(KNOWN_DISTRIBUTION.upper())
    assert original == lower == upper


def test_clear_caches():
    """Test cache clearing functionality."""
    # First access to populate caches
    package_to_distribution(KNOWN_PACKAGE)
    distribution_to_package(KNOWN_DISTRIBUTION)

    # Clear caches
    clear_caches()

    # Get cache info after clearing
    after_clear = get_cache_info()

    # Verify all caches are empty
    for cache_info in after_clear.values():
        assert "hits=" in cache_info
        assert "currsize=0" in cache_info


def test_get_cache_info():
    """Test cache info retrieval."""
    cache_info = get_cache_info()
    assert isinstance(cache_info, dict)
    expected_keys = {
        "get_packages_distributions",
        "normalized_pkg_dist_map",
        "normalized_dist_pkg_map",
        "package_to_distribution",
        "package_to_distributions",
        "distribution_to_package",
        "distribution_to_packages",
    }
    assert set(cache_info.keys()) == expected_keys


def test_cache_hits():
    """Test that caching is working properly."""
    # First call (miss)
    package_to_distribution(KNOWN_PACKAGE)

    # Second call (hit)
    package_to_distribution(KNOWN_PACKAGE)

    cache_info = get_cache_info()
    assert "hits=1" in cache_info["package_to_distribution"]


def test_mixed_case_handling():
    """Test handling of mixed case names."""
    result = package_to_distribution(MIXED_CASE_PACKAGE)
    lower_result = package_to_distribution(MIXED_CASE_PACKAGE.lower())
    assert result == lower_result


@pytest.mark.parametrize(
    "invalid_input",
    [
        None,
        123,
        [],
        {},
        (),
    ],
)
def test_invalid_input_types(invalid_input):
    """Test handling of invalid input types."""
    with pytest.raises((AttributeError, TypeError)):
        package_to_distribution(invalid_input)

    with pytest.raises((AttributeError, TypeError)):
        distribution_to_package(invalid_input)

    with pytest.raises((AttributeError, TypeError)):
        distribution_to_packages(invalid_input)


def test_internal_mapping_types():
    """Test that internal mapping functions return correct types."""
    from collections.abc import Mapping

    assert isinstance(get_packages_distributions(), Mapping)
    assert isinstance(_get_normalized_pkg_dist_map(), dict)
    assert isinstance(_get_normalized_dist_pkg_map(), Mapping)


def _make_editable_dist(tmp_path, pth_content: str):
    """Create a fake .pth-based editable install of `foo-bar` in tmp_path."""
    from importlib.metadata import PathDistribution

    site = tmp_path / "site"
    dist_info = site / "foo_bar-1.0.dist-info"
    dist_info.mkdir(parents=True)
    (dist_info / "METADATA").write_text("Metadata-Version: 2.4\nName: foo-bar\nVersion: 1.0\n")
    (dist_info / "RECORD").write_text("foo_bar-1.0.dist-info/METADATA,,\nfoo_bar.pth,,\n")
    (site / "foo_bar.pth").write_text(pth_content)
    return PathDistribution(dist_info)


def test_editable_packages_from_pth(tmp_path):
    """Packages of .pth-based editable installs are detected."""
    from epregistry.package_to_distribution import _editable_packages

    src = tmp_path / "src"
    (src / "foo_bar").mkdir(parents=True)
    (src / "foo_bar" / "__init__.py").write_text("")
    dist = _make_editable_dist(tmp_path, f"{src}\n")
    assert _editable_packages(dist) == {"foo_bar"}


def test_editable_packages_ignores_unrelated_pth(tmp_path):
    """Import lines and directories without a matching package are ignored."""
    from epregistry.package_to_distribution import _editable_packages

    other = tmp_path / "other"
    (other / "something_else").mkdir(parents=True)
    (other / "something_else" / "__init__.py").write_text("")
    dist = _make_editable_dist(tmp_path, f"import foo_bar\n# comment\n{other}\n")
    assert _editable_packages(dist) == set()


def test_editable_packages_relative_pth_line(tmp_path):
    """A relative .pth line is relative to the .pth file's directory, like in `site`.

    Failed before the fix: the line was resolved against the working directory.
    """
    from epregistry.package_to_distribution import _editable_packages

    src = tmp_path / "src"
    (src / "foo_bar").mkdir(parents=True)
    (src / "foo_bar" / "__init__.py").write_text("")
    dist = _make_editable_dist(tmp_path, "../src\n")
    assert _editable_packages(dist) == {"foo_bar"}


def test_editable_packages_pth_with_bom(tmp_path):
    """A .pth file with a UTF-8 BOM (Windows PowerShell 5.1) is read like `site` does.

    Failed before the fix: the BOM stayed in front of the first path.
    """
    from epregistry.package_to_distribution import _editable_packages

    src = tmp_path / "src"
    (src / "foo_bar").mkdir(parents=True)
    (src / "foo_bar" / "__init__.py").write_text("")
    dist = _make_editable_dist(tmp_path, "")
    (tmp_path / "site" / "foo_bar.pth").write_text(f"{src}\n", encoding="utf-8-sig")
    assert _editable_packages(dist) == {"foo_bar"}


def test_own_distribution_resolves():
    """Epregistry resolves itself, also when installed in editable mode."""
    assert distribution_to_package("epregistry") == "epregistry"
    assert package_to_distribution("epregistry") == "epregistry"


def _run_with_hash_seed(seed: int, code: str) -> str:
    import os
    import subprocess
    import sys

    env = {**os.environ, "PYTHONHASHSEED": str(seed)}
    proc = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    return proc.stdout.strip()


def test_distribution_to_package_is_deterministic():
    """The primary package doesn't depend on the hash seed (pytest ships py and pytest)."""
    code = "from epregistry import distribution_to_package as d; print(d('pytest'))"
    results = {_run_with_hash_seed(seed, code) for seed in range(1, 7)}
    assert results == {"pytest"}


def test_primary_package_prefers_distribution_name():
    from epregistry.package_to_distribution import _primary_package

    assert _primary_package("pytest", {"py", "pytest", "_pytest"}) == "pytest"
    assert _primary_package("upathtools", {"upathtools_config", "upathtools"}) == "upathtools"
    assert _primary_package("logfire-sdk", {"logfire", "logfire_sdk"}) == "logfire_sdk"
    assert _primary_package("tomli", {"c787785866c7b801238d__mypyc", "tomli"}) == "tomli"
    assert _primary_package("Pillow", {"PIL"}) == "PIL"
    # no name match: names without a leading underscore first, shortest, then sorted
    assert _primary_package("foo", {"_hidden", "zz", "bb", "aaa"}) == "bb"


def test_distribution_to_package_keeps_leading_underscore():
    """A distribution whose only package starts with "_" gets its importable name."""
    from epregistry.package_to_distribution import _primary_package

    assert _primary_package("distutils-hack", {"_distutils_hack"}) == "_distutils_hack"


def test_distribution_to_packages_keeps_real_names(monkeypatch: pytest.MonkeyPatch):
    import sys

    mod = sys.modules["epregistry.package_to_distribution"]
    monkeypatch.setattr(mod, "_packages_distributions", lambda: {"_private_pkg": ["private-pkg"]})
    monkeypatch.setattr(mod, "distributions", list)
    clear_caches()
    try:
        assert distribution_to_packages("private-pkg") == {"_private_pkg"}
        assert distribution_to_package("private-pkg") == "_private_pkg"
        # matching still ignores the underscore
        assert package_to_distribution("private_pkg") == "private-pkg"
    finally:
        monkeypatch.undo()
        clear_caches()


def test_cached_results_cannot_be_corrupted():
    """Results handed out don't share mutable state with the caches."""
    from epregistry import package_to_distributions

    packages = distribution_to_packages("pytest")
    with pytest.raises(AttributeError):
        packages.add("BOGUS")  # ty: ignore[unresolved-attribute]
    assert "BOGUS" not in distribution_to_packages("pytest")

    dists = package_to_distributions(KNOWN_PACKAGE)
    assert dists is not None
    dists.append("BOGUS")
    assert package_to_distributions(KNOWN_PACKAGE) == [KNOWN_DISTRIBUTION]

    mapping = get_packages_distributions()
    with pytest.raises(TypeError):
        mapping["bogus"] = ["x"]  # ty: ignore[invalid-assignment]
    assert "bogus" not in get_packages_distributions()


def test_clear_caches_also_clears_entry_points(monkeypatch: pytest.MonkeyPatch):
    from importlib.metadata import EntryPoint

    from epregistry import epregistry as mod
    from epregistry.epregistry import EntryPointRegistry

    ep = EntryPoint(name="x", value="os:getcwd", group="epregistry.test.clear")
    EntryPointRegistry("console_scripts").names()  # build the cache
    monkeypatch.setattr(mod, "_entry_points", lambda: [ep])
    clear_caches()
    try:
        assert EntryPointRegistry("epregistry.test.clear").names() == ["x"]
    finally:
        monkeypatch.undo()
        clear_caches()


def test_lookup_during_clear_caches_gets_fresh_data(monkeypatch: pytest.MonkeyPatch):
    """A lookup that runs while clear_caches() is half done doesn't cache stale data.

    Simulates another thread looking up right after the first derived cache was
    cleared. Failed before the fix: the base mapping was cleared last, so the
    lookup refilled the derived map from the stale base mapping and kept it.
    """
    import sys

    mod = sys.modules["epregistry.package_to_distribution"]
    installed = {"oldpkg": ["old-dist"]}
    monkeypatch.setattr(mod, "_packages_distributions", lambda: installed)
    monkeypatch.setattr(mod, "distributions", list)
    clear_caches()
    try:
        assert distribution_to_packages("new-dist") == frozenset()
        installed = {"newpkg": ["new-dist"]}
        original_clear = _get_normalized_dist_pkg_map.cache_clear

        def clear_then_lookup():
            original_clear()
            distribution_to_packages("old-dist")  # "another thread", not cached yet

        monkeypatch.setattr(_get_normalized_dist_pkg_map, "cache_clear", clear_then_lookup)
        clear_caches()
        assert distribution_to_packages("new-dist") == {"newpkg"}
        assert package_to_distribution("newpkg") == "new-dist"
    finally:
        monkeypatch.undo()
        clear_caches()


def test_distribution_to_packages_dotted_distribution_name(monkeypatch: pytest.MonkeyPatch):
    """Names are compared normalized like PEP 503 (`-`, `_` and `.` are equal).

    Failed before the fix: "jaraco-functools" didn't find "jaraco.functools".
    """
    import sys

    mod = sys.modules["epregistry.package_to_distribution"]
    monkeypatch.setattr(mod, "_packages_distributions", lambda: {"jaraco": ["jaraco.functools"]})
    monkeypatch.setattr(mod, "distributions", list)
    clear_caches()
    try:
        for name in ("jaraco.functools", "jaraco-functools", "Jaraco_Functools"):
            assert distribution_to_packages(name) == {"jaraco"}
            assert distribution_to_package(name) == "jaraco"
    finally:
        monkeypatch.undo()
        clear_caches()


def test_distribution_to_package_fallback():
    assert distribution_to_package(NONEXISTENT_DISTRIBUTION, fallback=True) == (
        NONEXISTENT_DISTRIBUTION.lower()
    )
    assert distribution_to_package("Some-Unknown-Dist", fallback=True) == "some_unknown_dist"
    assert distribution_to_package(KNOWN_DISTRIBUTION, fallback=True) == KNOWN_PACKAGE


@pytest.fixture
def add_dist(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Return a function that puts a distribution on sys.path (without a name: no METADATA)."""

    def add(directory: str, name: str | None, **files: str) -> None:
        info = tmp_path / directory
        info.mkdir()
        if name:
            files["METADATA"] = f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n"
        for file, content in files.items():
            (info / file).write_text(content)
        clear_caches()

    monkeypatch.syspath_prepend(str(tmp_path))
    yield add
    monkeypatch.undo()
    clear_caches()


def test_distributions_without_metadata_dont_break_the_conversion(add_dist, tmp_path):
    """Failed before the fix: TypeError on 3.14, MetadataNotFound on 3.15."""
    from epregistry import package_to_distributions

    add_dist("ghost-1.0.dist-info", None, **{"top_level.txt": "ghost\n"})
    (tmp_path / "phantom.py").touch()
    add_dist("phantom-1.0.dist-info", None, RECORD="phantom.py,,\n")
    assert distribution_to_package(KNOWN_DISTRIBUTION) == KNOWN_PACKAGE
    assert package_to_distribution(KNOWN_PACKAGE) == KNOWN_DISTRIBUTION
    assert distribution_to_package("ghost", fallback=True) == "ghost"
    for name in ("ghost", "phantom"):
        assert package_to_distributions(name) is None


@pytest.mark.parametrize(
    ("filename", "content", "expected"),
    [
        ("METADATA", b"Name: epr-broken\nAuthor: Jos\xe9\n", None),
        ("RECORD", b"epr_broken/a,b.py,sha256=x,12\n", None),
        ("RECORD", b"epr_broken.py,sha256=x,big\n", None),
        ("RECORD", b"epr_brok\xe9n.py,,\n", None),
        ("top_level.txt", b"epr_brok\xe9n\n", "epr-broken"),
    ],
)
def test_unreadable_distribution_files(add_dist, tmp_path, caplog, filename, content, expected):
    info = tmp_path / "epr_broken-1.0.dist-info"
    (tmp_path / "epr_broken.py").touch()
    add_dist(info.name, "epr-broken", RECORD="epr_broken.py,,\n")
    (info / filename).write_bytes(content)
    assert package_to_distribution(KNOWN_PACKAGE) == KNOWN_DISTRIBUTION
    assert distribution_to_package(KNOWN_DISTRIBUTION) == KNOWN_PACKAGE
    assert distribution_to_package("epr-absent", fallback=True) == "epr_absent"
    assert package_to_distribution("epr_broken") == expected
    assert info.name in caplog.text


def test_packages_distributions_equals_the_stdlib():
    from importlib.metadata import packages_distributions

    from epregistry.package_to_distribution import _packages_distributions

    expected = {pkg: set(dists) for pkg, dists in packages_distributions().items()}
    expected.pop("__pycache__", None)  # installed with pip
    assert {pkg: set(dists) for pkg, dists in _packages_distributions().items()} == expected


@pytest.mark.parametrize("order", ["ab", "ba"])
def test_private_module_does_not_replace_a_package(add_dist, order: str):
    """Failed before the fix if the distribution with `_epr_bar` was found last."""
    files = {
        order[0]: ("public", "Epr_Bar"),
        order[1]: ("private", "_epr_bar"),
    }
    for prefix, (name, package) in files.items():
        add_dist(f"{prefix}-1.0.dist-info", name, **{"top_level.txt": f"{package}\n"})
    for query in ("Epr_Bar", "epr_bar", "EPR-BAR"):
        assert package_to_distribution(query) == "public"
    assert package_to_distribution("_EPR_bar") == "private"


def test_editables_helper_is_not_the_package(add_dist, tmp_path):
    """Failed before the fix: the package of `epr-tool` was `_editable_impl_epr_tool`."""
    helper = "_editable_impl_epr_tool"
    (tmp_path / f"{helper}.pth").write_text(f"import {helper}")
    (tmp_path / f"{helper}.py").write_text(
        "from editables.redirector import RedirectingFinder as F\n"
        "F.install()\n"
        "F.map_module('epr_box', '/src/epr_box/__init__.py')\n"
        "F.map_module('epr_space.part', '/src/epr_space/part/__init__.py')"
    )
    (tmp_path / "__pycache__").mkdir()  # pip compiles the helper and records it
    (tmp_path / "__pycache__" / f"{helper}.cpython-314.pyc").touch()
    record = f"{helper}.pth,,\n{helper}.py,,\n__pycache__/{helper}.cpython-314.pyc,,\n"
    add_dist("epr_tool-1.0.dist-info", "epr-tool", RECORD=record)
    assert distribution_to_package("epr-tool") == "epr_box"
    assert distribution_to_packages("epr-tool") == {"epr_box", "epr_space"}
    assert package_to_distribution("epr_box") == "epr-tool"
    assert package_to_distribution(helper) is None


def test_unreadable_editables_helper_is_not_the_package(add_dist, tmp_path):
    (tmp_path / "_editable_impl_epr_tool.py").write_bytes(b"# \xe9")
    add_dist("epr_tool-1.0.dist-info", "epr-tool", RECORD="_editable_impl_epr_tool.py,,\n")
    assert distribution_to_package("epr-tool") is None
    assert distribution_to_package("epr-tool", fallback=True) == "epr_tool"


def test_distributions_are_listed_once(add_dist, tmp_path):
    """Failed before the fix: each distribution twice."""
    from epregistry import package_to_distributions

    # setuptools, editable: .dist-info in site-packages, .egg-info in src/
    add_dist("epr_tool-1.0.dist-info", "epr-tool", **{"top_level.txt": "epr_tool\n"})
    metadata = "Metadata-Version: 2.1\nName: epr-tool\nVersion: 1.0\n"
    add_dist("epr_tool.egg-info", None, **{"top_level.txt": "epr_tool\n", "PKG-INFO": metadata})
    # The same for a package that is only found through a .pth file
    (tmp_path / "epr_flat.py").touch()
    (tmp_path / "epr_flat.pth").write_text(".")
    for version in ("1.0", "1.1"):
        add_dist(f"epr_flat-{version}.dist-info", "epr-flat", RECORD="epr_flat.pth,,\n")
    assert package_to_distributions("epr_tool") == ["epr-tool"]
    assert package_to_distributions("epr_flat") == ["epr-flat"]


@pytest.mark.parametrize("order", ["ab", "ba"])
def test_package_belongs_to_the_distribution_with_its_name(add_dist, tmp_path, order: str):
    """Failed before the fix: a plugin was returned if its distribution was listed first."""
    from epregistry import package_to_distributions

    (tmp_path / "Epr_App").mkdir()
    (tmp_path / "Epr_App" / "__init__.py").touch()
    (tmp_path / "Epr_App" / "extra.py").touch()
    files = {order[0]: ("epr-app", "__init__"), order[1]: ("epr-app-extra", "extra")}
    for prefix, (name, module) in files.items():
        add_dist(f"{prefix}-1.0.dist-info", name, RECORD=f"Epr_App/{module}.py,,\n")
    assert package_to_distributions("Epr_App") == ["epr-app", "epr-app-extra"]
    assert package_to_distribution("Epr_App") == "epr-app"
    assert package_to_distribution("epr-app") == "epr-app"


def test_editable_package_belongs_to_the_distribution_with_its_name(add_dist, tmp_path):
    """Failed before the fix: editable installs with a .pth file only always came last."""
    (tmp_path / "epr_app" / "plugins").mkdir(parents=True)
    (tmp_path / "epr_app" / "__init__.py").touch()
    (tmp_path / "epr_app" / "plugins" / "extra.py").touch()
    (tmp_path / "epr_app.pth").write_text(".")
    add_dist("epr_app-1.0.dist-info", "epr-app", RECORD="epr_app.pth,,\n")
    add_dist("a_extra-1.0.dist-info", "a-extra", RECORD="epr_app/plugins/extra.py,,\n")
    assert package_to_distribution("epr_app") == "epr-app"


def test_distributions_are_listed_in_a_stable_order(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Sorted within a directory; the first directory on sys.path wins, it is imported from."""
    import sys

    from epregistry import package_to_distributions

    def make_dist(directory: str, name: str):
        from importlib.metadata import PathDistribution

        info = tmp_path / directory / f"{name}-1.0.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
        (info / "top_level.txt").write_text("epr_space\n")
        return PathDistribution(info)

    listed = [make_dist(*args) for args in (("1", "epr-c"), ("1", "Epr-B"), ("2", "epr-a"))]
    mod = sys.modules["epregistry.package_to_distribution"]
    monkeypatch.setattr(mod, "distributions", lambda: listed)
    clear_caches()
    try:
        assert package_to_distributions("epr_space") == ["Epr-B", "epr-c", "epr-a"]
        assert package_to_distribution("epr_space") == "Epr-B"
    finally:
        monkeypatch.undo()
        clear_caches()


_MESON_INIT = """
class MesonpyMetaFinder:
    def __init__(self, package_name, names, path, cmd, verbose=False): ...

def init():
    finder = MesonpyMetaFinder(
        'epr-tool',
        {'epr_box', 'epr_single'},
        '/src/build/cp314',
        ['ninja'],
        False,
    )
"""
_MESON_INSTALL = """
def install(package_name, names, path, cmd, verbose):
    MesonpyMetaFinder(package_name, names, path, cmd, verbose)

install(
    'epr-tool',
    {'epr_box', 'epr_single'},
    '/src/build/cp314',
    ['ninja'],
    False,
)"""
_SKBUILD_INSTALL = """
def install(known_source_files, known_wheel_files, path, rebuild=False): ...


install({'epr_box': '/src/epr_box/__init__.py'}, {'epr_single': 'epr_single.so'}, None, False)
"""
_SKBUILD_START = """
def entrypoint() -> None:
    install({'epr_box.a': '/src/epr_box/a.py'}, {'epr_single': 'epr_single.so'}, {}, [])
"""
_SKBUILD_INPLACE = """
install_inplace(['epr_box', 'epr_single'], ['/src'], '/src', False, False, [])
"""


@pytest.mark.parametrize(
    ("helper", "content"),
    [
        ("_epr_tool_editable_loader", _MESON_INIT),
        ("_epr_tool_editable_loader", _MESON_INSTALL),
        ("_epr_tool_editable", _SKBUILD_INSTALL),
        ("_editable_skbc_epr_tool", _SKBUILD_INSTALL),
        ("_editable_skbc_epr_tool", _SKBUILD_START),
        ("_editable_skbc_epr_tool", _SKBUILD_INPLACE),
    ],
)
def test_editable_loader_is_not_the_package(add_dist, tmp_path, helper: str, content: str):
    """Failed before the fix: the package was the helper of meson-python / scikit-build-core."""
    (tmp_path / f"{helper}.py").write_text(content)
    add_dist("epr_tool-1.0.dist-info", "epr-tool", RECORD=f"{helper}.pth,,\n{helper}.py,,\n")
    assert distribution_to_packages("epr-tool") == {"epr_box", "epr_single"}
    assert package_to_distribution("epr_box") == "epr-tool"
    assert package_to_distribution(helper) is None


def test_unreadable_editable_loader_is_not_the_package(add_dist, tmp_path):
    """The package is then looked for in the directories of the .pth file."""
    (tmp_path / "_editable_skbc_epr_tool.py").write_text("install(")
    (tmp_path / "_editable_skbc_epr_tool.pth").write_text("import _editable_skbc_epr_tool\nsrc\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "epr_tool.py").touch()
    record = "_editable_skbc_epr_tool.py,,\n_editable_skbc_epr_tool.pth,,\n"
    add_dist("epr_tool-1.0.dist-info", "epr-tool", RECORD=record)
    assert distribution_to_packages("epr-tool") == {"epr_tool"}


def test_package_with_a_pth_file_that_imports_it(add_dist, tmp_path):
    """Modules like `future_fstrings` start themselves with a .pth file: not a helper."""
    (tmp_path / "epr_start.py").touch()
    (tmp_path / "epr_start.pth").write_text("import epr_start\n")
    add_dist("epr_start-1.0.dist-info", "epr-start", RECORD="epr_start.py,,\nepr_start.pth,,\n")
    assert distribution_to_package("epr-start") == "epr_start"


def test_only_modules_are_packages(add_dist, tmp_path):
    """Failed before the fix: also `__pycache__` (recorded by pip) and `LICENSE`."""
    from epregistry import package_to_distributions

    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "epr_single.cpython-314.pyc").touch()
    for file in ("epr_single.py", "LICENSE"):
        (tmp_path / file).touch()
    record = "epr_single.py,,\n__pycache__/epr_single.cpython-314.pyc,,\nLICENSE,,\n"
    add_dist("epr_single-1.0.dist-info", "epr-single", RECORD=record)
    assert distribution_to_packages("epr-single") == {"epr_single"}
    assert "epr-single" not in (package_to_distributions("__pycache__") or [])
    assert package_to_distributions("LICENSE") is None
