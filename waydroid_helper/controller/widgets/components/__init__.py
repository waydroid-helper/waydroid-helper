"""The controls shipped with Helper. Their specs define the layout IDs."""

from .aim import Aim
from .analog_stick import AnalogStick, RightStick
from .cancel_casting import CancelCasting, GamepadCancelCasting
from .directional_pad import DirectionalPad
from .fire import Fire
from .gamepad_skill_casting import GamepadSkillCasting
from .gestures import Pinch, Scroll, Swipe
from .macro import Macro
from .recorded_action import RecordedAction
from .repeated_click import RepeatedClick
from .right_click_to_walk import RightClickToWalk
from .single_click import SingleClick
from .skill_casting import SkillCasting
from .trigger_gestures import DualStageTrigger, TriggerSlider

CONTROLS = {
    cls.SPEC.id: cls
    for cls in (
        Aim,
        AnalogStick,
        CancelCasting,
        DirectionalPad,
        DualStageTrigger,
        Fire,
        GamepadCancelCasting,
        GamepadSkillCasting,
        Macro,
        Pinch,
        RecordedAction,
        RepeatedClick,
        RightClickToWalk,
        RightStick,
        Scroll,
        SingleClick,
        SkillCasting,
        Swipe,
        TriggerSlider,
    )
}
