# pyright: reportUnknownMemberType=false
# pyright: reportUnknownParameterType=false
# pyright: reportMissingParameterType=false
# pyright: reportRedeclaration=false
# pyright: reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false
# pyright: reportAny=false
# pyright: reportCallIssue=false
# pyright: reportMissingSuperCall=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportUntypedBaseClass=false


from gi.repository import Adw, Gtk

from . import ADW_VERSION


def PropertyAnimationTarget(widget: Gtk.Widget, property_name: str)->Adw.AnimationTarget:
    """
    Compatibility wrapper for Adw.PropertyAnimationTarget.
    
    In libadwaita >= 1.2.0, PropertyAnimationTarget is available.
    In older versions, we use CallbackAnimationTarget as a fallback.
    """
    if ADW_VERSION >= (1, 2, 0):
        # Use the native PropertyAnimationTarget
        return Adw.PropertyAnimationTarget.new(widget, property_name)
    else:
        # Fallback for older versions using CallbackAnimationTarget
        def animation_callback(value):
            widget.set_property(property_name, value)
        
        return Adw.CallbackAnimationTarget.new(animation_callback)
