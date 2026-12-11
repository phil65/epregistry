"""Stress tests for the module-level caches under concurrent use (free-threading)."""

from importlib.metadata import EntryPoint
import sys
import threading
import time
from typing import TYPE_CHECKING, Any

from epregistry import (
    EntryPointRegistry,
    ModuleEntryPointRegistry,
    clear_caches,
    clear_entry_point_cache,
    distribution_to_package,
    epregistry as ep_mod,
    filter_entry_points,
    package_to_distribution,
)


if TYPE_CHECKING:
    import pytest


GROUP = "epregistry.test.stress"
DURATION = 0.3


def _run_concurrently(*targets, duration: float = DURATION) -> list[BaseException]:
    """Run each target in a loop in its own thread for `duration` seconds."""
    stop = threading.Event()
    errors: list[BaseException] = []

    def loop(target):
        try:
            while not stop.is_set():
                target()
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    old_interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # more interleaving on GIL builds too
    threads = [threading.Thread(target=loop, args=(t,)) for t in targets]
    try:
        for t in threads:
            t.start()
        time.sleep(duration)
    finally:
        stop.set()
        for t in threads:
            t.join()
        sys.setswitchinterval(old_interval)
    return errors


def test_registries_stay_consistent_while_cache_is_refreshed(monkeypatch: pytest.MonkeyPatch):
    """Readers never fail and end up with the current entry points after refreshes."""
    generation = 0

    def fake_entry_points() -> list[EntryPoint]:
        # Each refresh sees one entry point with a new name
        return [EntryPoint(name=f"g{generation}", value="epregistry_stress:f", group=GROUP)]

    def refresh():
        nonlocal generation
        generation += 1
        clear_entry_point_cache()

    group_registry = EntryPointRegistry[Any](GROUP)
    module_registry = ModuleEntryPointRegistry[Any]("epregistry_stress")

    def read_group():
        assert len(group_registry.names()) == 1

    def read_module():
        assert len(module_registry.get_group(GROUP)) == 1

    def read_filtered():
        assert len(filter_entry_points(group=GROUP).get(GROUP, {})) == 1

    monkeypatch.setattr(ep_mod, "_entry_points", fake_entry_points)
    clear_entry_point_cache()
    try:
        errors = _run_concurrently(refresh, read_group, read_group, read_module, read_module)
        errors += _run_concurrently(read_filtered, refresh, duration=0.05)
        assert not errors
        # No registry kept a view of an older cache
        current = [ep.name for ep in EntryPointRegistry[Any](GROUP)]
        assert group_registry.names() == current
        assert [ep.name for ep in module_registry.get_group(GROUP)] == current
    finally:
        monkeypatch.undo()
        clear_entry_point_cache()


def test_name_lookups_while_caches_are_cleared():
    """Lookups racing clear_caches() never fail and keep returning correct results."""

    def lookup():
        assert package_to_distribution("yaml") == "PyYAML"
        assert distribution_to_package("PyYAML") == "yaml"

    try:
        errors = _run_concurrently(clear_caches, lookup, lookup, lookup)
        assert not errors
    finally:
        clear_caches()
