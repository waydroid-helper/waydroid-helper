# Key Mapping Guide for Waydroid Helper

## Overview

The key mapping feature in Waydroid Helper allows you to create custom keyboard and mouse controls for Android applications running in Waydroid. This powerful system enables you to map physical keyboard keys and mouse buttons to touch screen interactions, making mobile games and apps more accessible on desktop systems.

## Getting Started

### Opening the Key Mapping Interface

1. Launch Waydroid Helper
2. Navigate to the **Home** tab
3. In the **Key Mapper** section, click the **Open** button
4. A transparent overlay window will appear over your screen

### Understanding the Two Modes

The key mapping interface operates in two distinct modes:

- **Edit Mode** (Default): Used for placing, configuring, and editing control widgets
- **Mapping Mode**: Used for actual gameplay with active key mappings

By default, press `F1` to switch between Edit Mode and Mapping Mode.

### Change window shortcuts

In the embedded window, open **More → Device settings → Input → Window shortcuts**. Click a key next to an action and press a new shortcut. Changes take effect immediately. Press `Esc` to cancel or choose **Reset to defaults** to restore all window shortcuts.

| Action | Default shortcut |
| --- | --- |
| Edit controls or finish editing | `F1` |
| Show or hide control hints | `F12` |
| Take a screenshot or toggle fullscreen | `F9`, `F11` |
| Previous or next profile | `Ctrl+[`, `Ctrl+]` |
| Open the volume panel or toggle mini mode | `Ctrl+0`, `Alt+G` |

The transparent overlay shares the **Edit controls** and **Show control hints** settings. With XtMapper active, the embedded window handles only **Edit controls** and **Fullscreen**.

While the caret blinks on a keycap, pressing a window shortcut shows which action uses it and keeps the previous binding. Try another key, or press `Esc` or click a blank area before using the shortcut to finish editing. To use `F1` for a control, first change the **Edit controls** shortcut.

## Setting Up Key Mappings

### Adding Widgets

<img src="../assets/img/KEY_MAPPING/image-20250802234629279.png" alt="image-20250802234629279" style="zoom:67%;" />

1. **Ensure you're in Edit Mode** (this is the default when opening)
2. **Right-click** on an empty area to open the widget selection panel
3. **Select a widget type** from the menu
4. **Position the widget** by dragging it to the desired location on your game interface
5. **Resize if needed** by dragging the resize handles when the widget is selected

### Configuring Key Bindings

1. Double-click a binding in the transparent overlay, or click its keycap in the embedded window.
2. Press one key, or hold a prefix key and press a trigger. For example, bind a regular attack to `J` and a stronger attack to `K+J`.
3. Release all keys to accept the preview. A wheel notch commits immediately.

**In Edit Mode**, a two-key binding keeps the last two distinct presses. Hold `Ctrl`, `Shift` and `J` in that order to record `Shift+J`. A single-key field keeps only `J`. Releasing keys leaves the preview unchanged.

**In Mapping Mode**, pressing the trigger selects one action. Hold `K` and press `J` to start only the stronger attack. Releasing `K` first leaves the action active until you release `J`. Pressing `J` first starts the regular attack immediately. Pressing `K` later cannot change it. When several prefixes match, the most recently pressed key that has not triggered its own action wins. Releases and key repeats never select a new action.

#### Supported bindings

| Control | Binding |
| --- | --- |
| Single click, repeated click, swipe, macro, recorded action | One or two keys. The trigger can be a keyboard key, right, middle or side mouse button, or wheel direction |
| Aim, skill casting, cancel casting | One or two keys, including a keyboard prefix plus a mouse button such as `Ctrl+RMB` |
| Directional pad | One key per direction. Hold `W` and `D` together to move diagonally |
| Scroll, pinch | Each direction takes a single key, a wheel direction, or a keyboard prefix plus a wheel direction. For example, use the wheel to scroll and `Ctrl+wheel` to zoom |
| Fire, right click to walk | Choose the left or right button in Fire settings. Walking always uses the right button |

Prefixes are keyboard keys. New bindings treat the left and right versions of each of `Ctrl`, `Shift` and `Alt` as one key. Each modifier can stand alone or act as a prefix or trigger. You can bind `Ctrl+Shift` and `Shift+Ctrl` separately.

Helper keeps prefix keys from reaching Android. If you bind `K+J`, you cannot also give `K` a standalone action. You can temporarily reuse a key while swapping two bindings. Before saving, resolve the conflicts marked in red, including any overlap between an existing profile and a new window shortcut.

Combinations from older layouts still work in either order. If the first key has no action of its own, Android may also receive it. Recording a binding again sets its trigger order without changing the other bindings.

#### Unmapped input passthrough

With passthrough enabled in the embedded window, an empty profile sends keyboard, mouse and wheel input to Android through Wayland. Profiles with bindings use scrcpy for left clicks so the mouse and mapped controls can share a touch gesture. You can start dragging before or after pressing `W` and release either input independently. Mouse motion and scrolling stay on the same route until the last finger lifts. Recording temporarily uses scrcpy.

With passthrough on or off, the Back and Forward mouse buttons send Android's Back and Forward key events. The app decides how to handle them. When a side button matches a binding, only the mapped action runs.

### Advanced Widget Configuration

Many widgets offer additional configurations through their setting panel:

1. **Select a widget** in Edit Mode
2. **Click the gear icon** in the widget's bottom-right corner
3. Adjust parameters

## Using Your Key Mappings

### Activating Mappings for Gameplay

1. **Switch to Mapping Mode** with the Edit controls shortcut (`F1` by default)
2. **Position your game window** behind the transparent overlay
3. **Use your configured keys** to control the game
4. The overlay will show minimal visual indicators during gameplay

### Tips for Effective Usage

- Position widgets precisely over the corresponding game controls
- Use the resize handles to match widget sizes with in-game elements
- Switch back to Edit Mode anytime you need to make adjustments

### Switching Key Map Profiles Mid-Game

In the embedded window, you can switch directly to a saved profile while playing. For example, assign one shortcut to your on-foot controls and another to your driving controls. Each profile starts without a shortcut.

1. Open the game and choose **More → Manage profiles**.
2. Expand a saved profile and click **Set shortcut** next to **Switch to this profile**.
3. Press a single key or a key with modifiers. Press `Esc` to cancel. Use **Clear shortcut** to remove the assignment.
4. Close the dialog and press the shortcut in mapping mode. The window shows the name of the profile you switched to.

Shortcuts apply to the current Android app and input type. If a window command, another profile or a control in any profile for that app and input type uses the shortcut, the dialog identifies the conflict. Renaming a profile preserves its shortcut. Copies, imports and exported layouts omit it.

**Edit controls** still responds on key press. **Previous profile** and **Next profile** still cycle through the list.

## Available Control Widgets

### 1. Single Click

![image-20250802223254952](../assets/img/KEY_MAPPING/image-20250802223254952.png)

Maps a key/mouse button to a single tap at a specific screen location. Triggered when the physical button is pressed, release when it is released

- **Use Case**: Menu buttons, simple interactions
- **Configuration**: Position the widget over the target area and assign a key

### 2. Repeated Click

![image-20250802225228249](../assets/img/KEY_MAPPING/image-20250802225228249.png)

Automated rapid clicking

- **Use Case**: Auto-attack, rapid-fire actions
- **Operating Modes**:
  - **Long-press combo**: Continuous clicking while key is held
  - **Click after button**: Fixed number of clicks after click
- **Configuration**: Adjustable click rate and count

### 3. Aim

![image-20250802225148255](../assets/img/KEY_MAPPING/image-20250802225148255.png)

It is commonly used in FPS games. Adding it to the game can drag the position of the viewing angle, and cooperate with the fire button to realize the use of the mouse to move the viewing angle and aim and shoot. After adding, please drag the rectangular box to adjust the effective range of the viewing angle rotation, which needs to correspond to the effective range that can trigger the operation viewing angle rotation in the game.

- **Use Case**: Camera control and aiming
- **Special Features**: 
  - Works with Fire button for complete FPS control
- **Configuration**: Sensitivity

### 4. **Attack/fire**

![image-20250802224603813](../assets/img/KEY_MAPPING/image-20250802224603813.png)

Place Fire over the game's shoot button. Activate Aim and click the left mouse button to shoot. To use the right button, change **Mouse Button** in Fire settings.

With **Enable Drag Shot** turned on, hold the fire button and move the mouse to drag the firing contact. Release it to resume aiming.

### 5. Directional Pad (D-Pad)

![image-20250802225040921](../assets/img/KEY_MAPPING/image-20250802225040921.png)

Drag and position it on the virtual d-pad to control movement direction. After adding the button, drag the dotted border to resize it. Make sure the blue frame of the d-pad button matches the size of the in-game  virtual d-pad.

- **Use Case**: Character movement in games
- **Default Keys**: W (up), A (left), S (down), D (right)
- **Configuration**: 
  - Operation Modes:
    - **Slide control:** Simulates sliding from the center of the d-pad to trigger the movement
    - **Click control** presses directly at the target position and lifts when you release the key. Changing direction lifts the touch before pressing at the new position.



### 6. Skill Casting

![image-20250802225814744](../assets/img/KEY_MAPPING/image-20250802225814744.png)

Commonly used when using the characters' skills, click and cooperate with the mouse to release skills. Drag the dotted frame to resize the Skill Casting button to match the virtual skill button range.

- **Purpose**: Advanced skill targeting with mouse control
- **Use Case**: MOBA games
- **Configuration**
  - **Casting radius:** Fine-tune according to the casting range
  - **Casting timing**
    - On Release:  press and hold the button, release the button to cast
    - Immediate: press the button to cast immediately
    - Manual: Click once to simulate holding down the casting button, then click the button again to cast

  - **Cancel casting:** When enabled, a "cancel casting" button will be generated, drag the button to the cancel casting position. While casting a spell, hold down the cancel cast button to cancel the cast.




### 7. Right Click to Walk

![image-20250802231156125](../assets/img/KEY_MAPPING/image-20250802231156125.png)

Move it to the game's virtual joystick, use the mouse to control movement direction, and right-click on the screen to move to the specified location.

- **Use Case**: MOBA games
- **Default Keys**:  Right  Mouse Button

### 8. Macro Button

After adding a macro key, click the gear icon in its bottom-right corner to enter the settings interface.

- Supports common keyboard shortcuts for editing operations, such as Ctrl+A (Select All), Ctrl+V (Paste), Ctrl+X (Cut), Ctrl+Z (Undo), Ctrl+Y (Redo), etc.
- All commands must be in lowercase.
- When you click on the screen, the coordinates of the click will be automatically inserted into the textarea.

#### Trigger Timing Comman

**release_actions:** Each key operation has two states: **pressed (↓)** and **released (↑)**. A **holding state** can be achieved by combining these two states with proper commands.

By default, when a macro key is executed, commands trigger immediately upon key press. If certain commands need to trigger upon key release, add the **release_actions** command before those commands.

Example:

```
# Press and hold at coordinate (0,0) when macro key is pressed
# Release at coordinate (0,0) when macro key is released
press 0,0
release_actions
release 0,0
```

#### Single click Command

**click x1,y1 x2,y2...:** Click on coordinate points. Supports single-location clicks or simultaneous multi-touch by clicking multiple locations at once. Supports coordinate variables such as `mouse`. 

**Note:** For single click commands, the duration from press to release is fixed.

Example:

```
# Simultaneously click coordinates (0,0), (1,1), and current mouse position
## Wait 100ms, then click (2,2)
click 0,0 1,1 mouse
sleep 100
click 2,2
```

#### Hold and Release Commands

**press x1,y1 x2,y2...:** Press and hold coordinate points. Supports holding a single position or multiple positions simultaneously.

**release x1,y1 x2,y2...:** Release the hold state of coordinate points. Supports releasing one or multiple positions.

**switch x1,y1 x2,y2...:** Toggle between [Hold] and [Release] states for specified coordinate points.

All three commands above support coordinate variables such as `mouse`.

Examples:

```
# Press and hold (0,0) and (1,1) simultaneously, then release when macro key is released
press 0,0 1,1
release_actions
release 0,0 1,1

# Toggle (0,0) touch state - switches state each time the macro key is pressed
switch 0,0
```

**key_press a:** Simulate pressing a keyboard key.

**key_release a:** Simulate releasing a keyboard key.

**key_switch a:** Toggle the pressed/released state of a keyboard key.

The above three commands can call other keys nested within them (these keys must already be bound to widgets). Macro keys can also call other macro keys.

Examples:

```
# Simulate pressing [A] when macro key is held, release [A] when macro key is released
key_press a
release_actions
key_release a

# Toggle [A] key state with each macro key press
key_switch a
```

#### Wait Command

**sleep duration:** Waits for a specified period of time before continuing execution.

Example:

```
# Click (0,0), wait 1 second, then click (1,1)
click 0,0
sleep 1000
click 1,1
```

#### Aim Command

Achieves a Genshin Impact PC-like effect where holding a key unlocks the mouse cursor, and releasing the key returns to locked mouse mode.

Example:

```
exit_staring
release_actions
sleep 50  
enter_staring
```

#### D-pad Radius Toggle

Allows real-time switching of d-pad radius. In games like Sky: Children of the Light and Farlight 84, this enables toggling between walk/run speeds.

**swipehold_radius x:** Adjusts the d-pad radius to x times its original size.

**swipehold_radius_switch x:** Toggles the d-pad radius between x times the original size and 1x (normal size).



Example:

```
# Walk when pressed, run when released
swipehold_radius 0.2
release_actions
swipehold_radius 1
```

```
# Toggle between walking and running with each press
swipehold_radius_switch 0.5
```

