"""UI regression tests for ExtensionsPage, BrowseView, and ExtensionDetailPage."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gtk

from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.extensions.models import (
    ExtensionManagerState,
    InstalledPackage,
)

GTK_AVAILABLE = bool(Gtk.init_check() and Gdk.Display.get_default() is not None)
if GTK_AVAILABLE:
    Adw.init()


def _seed_installed_magisk(storage_dir: Path) -> None:
    rec = InstalledPackage(
        extension_id="magisk",
        release_id="v30",
        version="v30",
        variant=None,
        package_name="Magisk",
        installed_files=["system/etc/init/magisk/magisk"],
        provides=["root", "magisk"],
        conflicts=["root", "magisk"],
    )
    rec_dir = storage_dir / "local_v2" / "magisk"
    rec_dir.mkdir(parents=True, exist_ok=True)
    (rec_dir / "record.json").write_text(json.dumps(rec.to_dict()), encoding="utf-8")


def _iter_buttons(widget: Gtk.Widget) -> list[Gtk.Button]:
    found: list[Gtk.Button] = []
    if isinstance(widget, Gtk.Button):
        found.append(widget)
    child = widget.get_first_child()
    while child is not None:
        found.extend(_iter_buttons(child))
        child = child.get_next_sibling()
    return found


def test_browse_view_does_not_call_gtk_4_10_set_placeholder_text() -> None:
    browse_path = (
        Path(__file__).resolve().parents[2]
        / "waydroid_helper"
        / "extensions"
        / "ui"
        / "browse_view.py"
    )
    source = browse_path.read_text(encoding="utf-8")
    assert "set_placeholder_text(" not in source
    assert "placeholder_text=" in source


@pytest.mark.skipif(not GTK_AVAILABLE, reason="No graphical display available for GTK4")
def test_spinner_releases_child_after_python_attributes_are_cleared() -> None:
    from waydroid_helper.compat_widget import Spinner

    spinner = Spinner()
    child = spinner.get_first_child()
    spinner.__dict__.clear()
    spinner.run_dispose()
    assert child.get_parent() is None


@pytest.mark.skipif(not GTK_AVAILABLE, reason="No graphical display available for GTK4")
def test_ui_offline_keeps_installed_accessible_and_detail_page_disconnects_on_pop(
    tmp_path: Path,
) -> None:
    from waydroid_helper.compat_widget import NavigationPage, NavigationView
    from waydroid_helper.extensions.ui.detail_page import ExtensionDetailPage
    from waydroid_helper.extensions.ui.extensions_page import ExtensionsPage

    storage_dir = tmp_path / "storage"
    cache_dir = tmp_path / "cache"
    _seed_installed_magisk(storage_dir)

    broken_remote = (tmp_path / "does_not_exist").as_uri()
    nav = NavigationView()
    root_page = NavigationPage.new(Gtk.Box(), "Root")
    nav.push(root_page)

    mgr = ExtensionManager(
        waydroid=None,
        storage_dir=storage_dir,
        cache_dir=cache_dir,
        remote_base=broken_remote,
        host_arch="x86_64",
        auto_init=False,
    )
    asyncio.run(mgr.initialize())
    assert mgr.state == ExtensionManagerState.ERROR
    assert "magisk" in mgr.installed

    page = ExtensionsPage(waydroid=None, navigation_view=nav, manager=mgr)
    assert page._outer_stack.get_visible_child_name() == "ready"
    assert page._inner_stack.get_visible_child_name() == "installed"
    assert page._browse_view._stack.get_visible_child_name() == "error"

    # Open and pop detail page 3 times; popped pages must stop receiving operation-log!
    popped_pages: list[ExtensionDetailPage] = []
    for _ in range(3):
        detail = ExtensionDetailPage("magisk", mgr)
        nav.push(detail)
        nav.pop()
        assert detail._signal_ids == []
        popped_pages.append(detail)

    mgr.emit("operation-log", "magisk", "after-pop-line")
    for detail in popped_pages:
        buf = detail._log_buffer
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        assert "after-pop-line" not in text


@pytest.mark.skipif(not GTK_AVAILABLE, reason="No graphical display available for GTK4")
def test_quick_update_routes_through_detail_confirmation(tmp_path: Path) -> None:
    from waydroid_helper.compat_widget import NavigationPage, NavigationView
    from waydroid_helper.extensions.models import Release
    from waydroid_helper.extensions.ui.extensions_page import ExtensionsPage

    mgr = ExtensionManager(
        waydroid=None,
        storage_dir=tmp_path / "storage",
        cache_dir=tmp_path / "cache",
        remote_base=(tmp_path / "none").as_uri(),
        host_arch="x86_64",
        auto_init=False,
    )
    nav = NavigationView()
    nav.push(NavigationPage.new(Gtk.Box(), "Root"))
    page = ExtensionsPage(waydroid=None, navigation_view=nav, manager=mgr)

    fake_detail = MagicMock()
    page.open_detail_page = MagicMock(return_value=fake_detail)  # type: ignore[method-assign]
    rel = Release(
        id="v31",
        package_name="Magisk",
        version="v31",
        variant=None,
        path="v2/packages/magisk/versions/v31",
    )
    page._on_quick_update("magisk", rel)

    page.open_detail_page.assert_called_once_with("magisk")
    fake_detail.prompt_install.assert_called_once_with("v31")


@pytest.mark.skipif(not GTK_AVAILABLE, reason="No graphical display available for GTK4")
def test_detail_page_buttons_reenable_after_operation_completes_or_fails(
    tmp_path: Path,
) -> None:
    from waydroid_helper.extensions.ui.detail_page import ExtensionDetailPage
    from tests.extensions.test_downloader_and_manager import _setup_local_v2_repo

    remote = _setup_local_v2_repo(tmp_path)
    fail_tx = {"flag": False}

    async def fake_runner(argv, env, on_line):
        if "call_package" in argv:
            idx = argv.index("call_package")
            startdir = Path(argv[idx + 1])
            pkg_name, version = argv[idx + 2], argv[idx + 3]
            (startdir / f"{pkg_name}-{version}.tar.gz").write_bytes(b"tar")
            (startdir / "manifest.json").write_text('{"files": []}', encoding="utf-8")
            return 0
        if "run_tx" in argv:
            if fail_tx["flag"]:
                return 1
            plan = json.loads(Path(argv[-1]).read_text())
            for phase in plan["checkpoints"].values():
                assert await on_line(f"[TX_PHASE] {phase}")
            return 0
        return 0

    mgr = ExtensionManager(
        waydroid=None,
        storage_dir=tmp_path / "storage",
        cache_dir=tmp_path / "cache",
        remote_base=remote.as_uri(),
        host_arch="x86_64",
        command_runner=fake_runner,
        auto_init=False,
    )
    asyncio.run(mgr.initialize())

    detail = ExtensionDetailPage("magisk", mgr)

    # 1. Successful install -> version buttons MUST be sensitive immediately upon completion.
    asyncio.run(mgr.install_release("magisk", "v30"))
    version_buttons = _iter_buttons(detail._version_list)
    assert version_buttons
    assert all(btn.get_sensitive() for btn in version_buttons)

    # 2. Failed upgrade -> version buttons MUST also be sensitive so user can retry in place.
    fail_tx["flag"] = True
    with pytest.raises(RuntimeError):
        asyncio.run(mgr.install_release("magisk", "v31"))
    version_buttons = _iter_buttons(detail._version_list)
    assert version_buttons
    assert all(btn.get_sensitive() for btn in version_buttons)


@pytest.mark.skipif(not GTK_AVAILABLE, reason="No graphical display available for GTK4")
def test_detail_keeps_version_actions_and_badges_at_narrow_width(tmp_path: Path) -> None:
    import gc
    import weakref
    from gettext import gettext as _

    from gi.repository import GLib

    from tests.extensions.test_downloader_and_manager import FakeWaydroid, _setup_local_v2_repo
    from waydroid_helper.compat_widget import NavigationPage, NavigationView
    from waydroid_helper.extensions.ui.extensions_page import ExtensionsPage

    remote = _setup_local_v2_repo(tmp_path)
    index = remote / "v2" / "index.json"
    catalog = json.loads(index.read_text())
    releases = catalog["extensions"][0]["releases"]
    releases[0]["version"] = "chromeos_nissa-R130-16033.58.0"
    releases[1]["android_versions"] = ["11"]
    index.write_text(json.dumps(catalog))
    storage = tmp_path / "storage"
    _seed_installed_magisk(storage)
    mgr = ExtensionManager(FakeWaydroid(), storage_dir=storage, cache_dir=tmp_path / "cache",
                           remote_base=remote.as_uri(), host_arch="x86_64", auto_init=False)
    asyncio.run(mgr.initialize())

    def labels(widget):
        if isinstance(widget, Gtk.Label):
            yield widget.get_text()
        for child in widget:
            yield from labels(child)

    nav = NavigationView()
    app_page = ExtensionsPage(mgr.waydroid, navigation_view=nav, manager=mgr)
    nav.push(NavigationPage.new(app_page, "Extensions"))
    page = app_page.open_detail_page("magisk")
    assert page.measure(Gtk.Orientation.HORIZONTAL, -1).minimum < 390
    newest = page._version_list.get_row_at_index(0)
    older = page._version_list.get_row_at_index(1)
    assert {_("Latest"), _("Update")} <= set(labels(newest))
    assert {_("Installed"), _("Incompatible"), _("Uninstall")} <= set(labels(older))
    page._version_list.emit("row-activated", older)
    assert page._selected_release_id == "v30"
    assert _("Compatibility Warning ({0})").format("v30") in labels(page._banners_box)
    ref = weakref.ref(page)
    nav.pop()
    del page, newest, older
    ctx = GLib.MainContext.default()
    while ctx.pending():
        ctx.iteration(False)
    gc.collect()
    assert ref() is None

    conflict = app_page.open_detail_page("kitsune")
    assert _("Conflict") not in labels(conflict._hero_holder)
    assert _("Conflicts with Installed Extension") in labels(conflict._banners_box)
    nav.pop()
    browse = app_page._browse_view
    browse._category.set_selected(1)
    browse._compat_check.set_active(True)
    assert browse._selected_category == "root" and browse._compatible_only
    assert browse._filters.get_label() == _("Filters ({0})").format(2)
    browse._on_clear_filters(None)
    assert browse._selected_category is None and not browse._compatible_only


@pytest.mark.skipif(not GTK_AVAILABLE, reason="No graphical display available for GTK4")
def test_detail_page_callbacks_and_variant_switch_survive_gc_without_caller_ref(
    tmp_path: Path,
) -> None:
    import gc
    import weakref
    from gettext import gettext as _

    from gi.repository import GLib

    from waydroid_helper.compat_widget import NavigationPage, NavigationView
    from waydroid_helper.extensions.ui.extensions_page import ExtensionsPage

    remote = tmp_path / "repo"
    (remote / "v2").mkdir(parents=True)
    catalog = {
        "schema_version": 2,
        "generated_at": "2026-01-01T00:00:00Z",
        "categories": [{"id": "arm", "name": "Arm Translation", "order": 1}],
        "extensions": [
            {
                "id": "houdini",
                "name": "Houdini",
                "category": "arm",
                "summary": "Intel ARM translation",
                "homepage": "https://example.invalid/houdini",
                "provides": ["arm"],
                "conflicts": ["arm"],
                "variants": [
                    {
                        "id": "hpe-14",
                        "name": "HPE 14",
                        "description": "Android 14 libhoudini",
                        "recommended": True,
                    },
                    {
                        "id": "wsa11",
                        "name": "WSA 11",
                        "description": "Android 11 libhoudini",
                    },
                ],
                "releases": [
                    {
                        "id": "hpe-14/1.3",
                        "package_name": "libhoudini",
                        "version": "1.3",
                        "variant": "hpe-14",
                        "path": "v2/packages/houdini/hpe-14/1.3",
                        "android_versions": ["13", "14"],
                        "arch": ["x86_64"],
                        "files": ["EXTENSION"],
                        "sources": {"any": []},
                    },
                    {
                        "id": "hpe-14/1.2",
                        "package_name": "libhoudini",
                        "version": "1.2",
                        "variant": "hpe-14",
                        "path": "v2/packages/houdini/hpe-14/1.2",
                        "android_versions": ["13"],
                        "arch": ["x86_64"],
                        "files": ["EXTENSION"],
                        "sources": {"any": []},
                    },
                    {
                        "id": "wsa11/38765",
                        "package_name": "libhoudini",
                        "version": "38765",
                        "variant": "wsa11",
                        "path": "v2/packages/houdini/wsa11/38765",
                        "android_versions": ["11"],
                        "arch": ["x86_64"],
                        "files": ["EXTENSION"],
                        "sources": {"any": []},
                    },
                ],
            }
        ],
    }
    (remote / "v2" / "index.json").write_text(json.dumps(catalog), encoding="utf-8")

    mgr = ExtensionManager(
        waydroid=None,
        storage_dir=tmp_path / "storage",
        cache_dir=tmp_path / "cache",
        remote_base=remote.as_uri(),
        host_arch="x86_64",
        auto_init=False,
    )
    asyncio.run(mgr.initialize())

    def labels(widget: Gtk.Widget):
        if isinstance(widget, Gtk.Label):
            yield widget.get_text()
        child = widget.get_first_child()
        while child is not None:
            yield from labels(child)
            child = child.get_next_sibling()

    nav = NavigationView()
    app_page = ExtensionsPage(waydroid=None, navigation_view=nav, manager=mgr)
    nav.push(NavigationPage.new(app_page, "Extensions"))

    # Mimic real row activation: discard open_detail_page() return value, then GC.
    app_page.open_detail_page("houdini")
    gc.collect()

    detail = nav.get_navigation_stack()[-1]
    detail_ref = weakref.ref(detail)

    # Switching variant must update combo labels, selection, hero button, and version list.
    assert detail._selected_variant_id == "hpe-14"
    assert "1.3" in labels(detail._version_list)
    assert "38765" not in labels(detail._version_list)

    detail._variant_row.set_selected(1)
    assert detail._selected_variant_id == "wsa11"
    assert detail._selected_release_id == "wsa11/38765"
    assert detail._variant_row.get_title() == "WSA 11"
    assert detail._variant_row.get_subtitle() == "Android 11 libhoudini"
    assert "38765" in labels(detail._version_list)
    assert "1.3" not in labels(detail._version_list)

    # Hero card only keeps the homepage link (no install/uninstall buttons);
    # version row install button must still trigger prompt_install.
    hero_action_buttons = [
        btn for btn in _iter_buttons(detail._hero_holder) if not isinstance(btn, Gtk.LinkButton)
    ]
    assert hero_action_buttons == []

    prompted: list[str] = []
    detail.prompt_install = lambda rid: prompted.append(rid)  # type: ignore[method-assign]

    version_buttons = _iter_buttons(detail._version_list)
    assert len(version_buttons) == 1
    version_buttons[0].emit("clicked")
    assert prompted == ["wsa11/38765"]

    # Escaped Details & Hooks title must be set properly.
    assert detail._meta_group.get_title() == GLib.markup_escape_text(_("Details & Hooks"))

    # Popping the page must still release the detail page without leaking.
    del detail, version_buttons
    nav.pop()
    ctx = GLib.MainContext.default()
    while ctx.pending():
        ctx.iteration(False)
    gc.collect()
    assert detail_ref() is None
