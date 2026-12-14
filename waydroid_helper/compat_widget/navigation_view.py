"""Adapt navigation to Adw.NavigationView or the legacy leaflet stack."""

from gi.repository import Adw

from waydroid_helper.util import connect_weakly, logger

from . import ADW_VERSION
from .navigation_page import NavigationPage

_NATIVE_VIEW = ADW_VERSION >= (1, 4, 0)


class NavigationView(Adw.Bin):
    __gtype_name__ = "NavigationView"

    def __init__(self):
        super().__init__()
        if _NATIVE_VIEW:
            self._navigation_view = Adw.NavigationView()
            # Hold Python wrappers for registered pages and temporary pushes
            # separately. A popped page can still be registered by tag.
            self._pages = set()
            self._pushed_pages = set()
            pushed_pages = self._pushed_pages
            self._navigation_view.connect(
                "popped", lambda _view, page: pushed_pages.discard(page)
            )
        else:
            self._pages = []
            self._navigation_stack = []
            self._navigation_view = Adw.Leaflet()
            self._navigation_view.set_can_unfold(False)
            self._navigation_view.set_can_navigate_back(True)
            self._transition_handler = connect_weakly(
                self._navigation_view, "notify::child-transition-running",
                self._on_visible_child_changed,
            ).gobject_token
        self.set_child(self._navigation_view)
        self.connect("destroy", self._clear_pages)

    @staticmethod
    def _clear_pages(view):
        view._pages.clear()
        if _NATIVE_VIEW:
            view._pushed_pages.clear()
        else:
            view._navigation_stack.clear()

    if _NATIVE_VIEW:
        def get_navigation_stack(self):
            return list(self._navigation_view.get_navigation_stack())

        def find_page(self, tag):
            return self._navigation_view.find_page(tag)

        def push(self, page: NavigationPage):
            self._navigation_view.push(page)
            if page in self._navigation_view.get_navigation_stack():
                self._pushed_pages.add(page)

        def add(self, page):
            self._navigation_view.add(page)
            self._pages.add(page)

        def remove(self, page):
            self._navigation_view.remove(page)
            self._pages.discard(page)

        def pop(self) -> bool:
            return self._navigation_view.pop()

        def push_by_tag(self, tag):
            self._navigation_view.push_by_tag(tag)
            page = self._navigation_view.get_visible_page()
            if page is not None and page.get_tag() == tag:
                self._pushed_pages.add(page)
    else:
        def get_navigation_stack(self):
            return self._navigation_stack

        def find_page(self, tag):
            for page in set(self._pages + self._navigation_stack):
                if page.get_tag() == tag:
                    return page
            return None

        def push(self, page: NavigationPage):
            for p in self._pages:
                if p.get_tag() == page.get_tag() and p is not page:
                    logger.warning(
                        f"Duplicate page tag in NavigationView: {page.get_tag()}"
                    )
                    return
            if page in self._navigation_stack:
                logger.warning("Page is already in navigation stack")
                return

            leaflet = self._navigation_view
            # Switching pages can finish an earlier animation synchronously.
            # Reconcile the stack after Leaflet has selected the new page.
            with leaflet.handler_block(self._transition_handler):
                if page.get_parent() != leaflet:
                    leaflet.append(page)
                self._navigation_stack.append(page)
                leaflet.get_page(page).set_navigatable(True)
                leaflet.set_visible_child(page)
            self._on_visible_child_changed(leaflet, None)

        def add(self, page):
            for p in set(self._navigation_stack + self._pages):
                if p.get_tag() == page.get_tag():
                    logger.warning(
                        f"Duplicate page tag in NavigationView: {page.get_tag()}"
                    )
                    return
            self._pages.append(page)
            if len(self._navigation_stack) == 0:
                self.push(page)

        def remove(self, page):
            if page in self._pages:
                self._pages.remove(page)

        def pop(self) -> bool:
            if len(self._navigation_stack) <= 1:
                return False
            leaflet = self._navigation_view
            with leaflet.handler_block(self._transition_handler):
                page = self._navigation_stack.pop()
                leaflet.get_page(page).set_navigatable(False)
                leaflet.set_visible_child(self._navigation_stack[-1])
            self._on_visible_child_changed(leaflet, None)
            return True

        def _on_visible_child_changed(self, leaflet, pspec):
            if leaflet.get_child_transition_running():
                return
            current = leaflet.get_visible_child()
            if current not in self._navigation_stack:
                return
            # Back gestures change the visible child directly.
            while self._navigation_stack[-1] != current:
                page = self._navigation_stack.pop()
                leaflet.get_page(page).set_navigatable(False)
            for item in list(leaflet.get_pages()):
                page = item.get_child()
                if page not in self._navigation_stack and page not in self._pages:
                    leaflet.remove(page)

        def push_by_tag(self, tag):
            for page in self._pages:
                if page.get_tag() == tag:
                    self.push(page)
                    return


NavigationView.set_css_name("compat-navigation-view")
