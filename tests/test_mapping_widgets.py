"""Exercise GTK mapping controls without starting a Waydroid session."""

import asyncio
import unittest
from unittest.mock import Mock, patch

from waydroid_helper.controller.android.input import AMotionEventAction as Motion
from waydroid_helper.controller.app.mode_controller import ModeController
from waydroid_helper.controller.app.window_input_router import WindowInputRouter
from waydroid_helper.controller.core import (
    ControllerRuntimeContext, Event, EventBus, EventType, KeyRegistry, PointerIdManager, ScreenGeometry,
)
from waydroid_helper.controller.core.handler.event_handlers import InputEvent, InputEventType
from waydroid_helper.controller.widgets.components import RepeatedClick, RightClickToWalk, SkillCasting

from gi.repository import Gdk, GLib


class MouseRoutingTests(unittest.TestCase):
    def test_button_mask_and_unmatched_release_after_suspend(self):
        deps = Mock()
        deps.get_current_mode.return_value = ModeController.MAPPING_MODE
        deps.input_available.return_value = True
        deps.event_handler_chain.process_event.return_value = True
        router = WindowInputRouter(deps)
        factory = deps.input_event_factory
        controller = Mock()

        def button(kind, number, mask):
            event = InputEvent(kind, button=number, action_button=mask)
            factory.create_mouse_button_event.return_value = event
            router.on_window_mouse_event(controller, None)
            return event.buttons

        self.assertEqual(button(InputEventType.MOUSE_PRESS, 1, 1), 1)
        self.assertEqual(button(InputEventType.MOUSE_PRESS, 3, 2), 3)
        self.assertEqual(button(InputEventType.MOUSE_RELEASE, 1, 1), 2)
        move = InputEvent(InputEventType.MOUSE_MOTION, buttons=2)
        factory.create_mouse_motion_event.return_value = move
        self.assertTrue(router.on_window_mouse_motion(controller, 0, 0))
        router.suspend_input()
        self.assertFalse(router.on_window_mouse_motion(controller, 0, 0))
        button(InputEventType.MOUSE_RELEASE, 3, 2)
        self.assertEqual(deps.event_handler_chain.process_event.call_count, 4)


@unittest.skipUnless(Gdk.Display.get_default(), "GTK display required")
class MappingWidgetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bus = EventBus()
        self.pool = PointerIdManager()
        self.context = ControllerRuntimeContext(
            self.bus, ScreenGeometry(800, 600, 800, 600), self.pool,
            KeyRegistry(), Mock(), Mock(), lambda: False,
        )
        self.events = []
        self.bus.subscribe(EventType.CONTROL_MSG, self.events.append)
        self.press = InputEvent(InputEventType.KEY_PRESS)

    def motion(self, position):
        data = InputEvent(InputEventType.MOUSE_MOTION, position=position)
        self.bus.emit(Event(EventType.MOUSE_MOTION, self, data))

    def skill(self, timing="on_release"):
        skill = SkillCasting(runtime_context=self.context)
        self.addCleanup(skill.on_delete)
        skill.set_config_value("cast_timing", timing)
        skill._move_interval = 0
        return skill

    def assert_actions(self, *actions):
        self.assertEqual([e.data.action for e in self.events], list(actions))
        self.assertEqual(self.pool.get_status()["allocated_count"], 0)

    async def test_idle_motion_only_updates_cursor_and_short_press_finishes(self):
        skill = self.skill()
        with patch.object(skill, "_map_circle_to_circle", return_value=(50, 80)) as project:
            self.motion((100, 100))
            self.motion((120, 160))
            project.assert_not_called()
            skill.on_key_triggered(event=self.press)
            skill.on_key_released()
            await skill._current_task
            project.assert_called_once_with(120, 160)
        self.assert_actions(Motion.DOWN, Motion.MOVE, Motion.UP)
        self.assertEqual(self.events[-1].data.position[:2], (50, 80))

    async def test_cancel_during_initial_move_finishes_at_cancel_button(self):
        skill = self.skill("manual")
        skill.on_key_triggered(event=self.press)
        self.bus.emit(Event(EventType.CANCEL_CASTING, self, {"x": 500, "y": 420}))
        await skill._current_task
        self.assert_actions(Motion.DOWN, Motion.MOVE, Motion.MOVE, Motion.UP)
        self.assertEqual(self.events[-1].data.position[:2], (500, 420))

    async def test_cancelled_task_cannot_lift_next_manual_cast(self):
        skill = self.skill("manual")
        skill.on_key_triggered(event=self.press)
        await asyncio.sleep(0)
        skill.stop_gesture()
        skill.on_key_triggered(event=self.press)
        skill.on_key_released()
        await skill._current_task
        self.motion((200, 300))
        self.assertTrue(self.events[-1].replaceable)
        skill.on_key_triggered(event=self.press)
        self.assert_actions(Motion.DOWN, Motion.MOVE, Motion.UP, Motion.DOWN, Motion.MOVE,
                            Motion.MOVE, Motion.UP)

    async def test_walk_steers_while_held_then_unsubscribes_on_delete(self):
        walk = RightClickToWalk(runtime_context=self.context)
        with patch.object(walk, "_update_target", wraps=walk._update_target) as update:
            self.motion((0, 300))
            update.assert_not_called()
            walk.on_key_triggered(event=InputEvent(InputEventType.MOUSE_PRESS, position=(800, 300)))
            walk.on_key_released()
            # Simulate a delayed frame without waiting for the GTK main loop.
            GLib.source_remove(walk._move_timer)
            walk._move_started -= 1
            self.assertFalse(walk._update_smooth_move())
            self.assertIsNotNone(walk._hold_timer)
            self.motion((400, 600))
            self.assertEqual(self.events[-1].data.position[:2], (75, 150))
            walk.on_delete()
            self.assertIsNone(walk._hold_timer)
            self.assertEqual(self.bus.unsubscribe_by_subscriber(walk), 0)
        self.assert_actions(Motion.DOWN, Motion.MOVE, Motion.MOVE, Motion.UP)

    async def test_repeated_click_balances_cancelled_and_finite_taps(self):
        control = RepeatedClick(runtime_context=self.context)
        self.addCleanup(control.on_delete)
        control.on_key_triggered()
        task = control._click_task
        await asyncio.sleep(0)
        control.on_key_released()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assert_actions(Motion.DOWN, Motion.UP)
        control.set_config_value("operating_method", "click_after_button")
        control.set_config_value("repeated_click_count", "2")
        control.on_key_released()
        await control._click_task
        self.assert_actions(Motion.DOWN, Motion.UP, Motion.DOWN, Motion.UP, Motion.DOWN, Motion.UP)
