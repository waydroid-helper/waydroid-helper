"""Persist the normalized touch path. Recording belongs to the guest canvas."""

from waydroid_helper.controller.widgets.config import ConfigItem


class StrokeConfig(ConfigItem):
    def validate(self, value):
        return (
            isinstance(value, list)
            and len(value) >= 2
            and all(
                isinstance(point, (list, tuple))
                and len(point) == 2
                and all(type(n) in (int, float) and 0 <= n <= 1 for n in point)
                for point in value
            )
        )
