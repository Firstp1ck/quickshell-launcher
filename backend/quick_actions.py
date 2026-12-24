"""The command of every quick action, and whether its program is on this computer."""

import shutil

from backend.paths import resolve_paths


def quick_action_commands():
    """Return {action: command} for the current environment."""
    paths = resolve_paths()
    screenshot, power = str(paths.screenshot_script), str(paths.power_script)
    return {
        **{f"screenshot-{target}": [screenshot, target] for target in ("region", "window", "output")},
        "color-picker": ["hyprpicker", "--autocopy", "--format", "hex"],
        "notifications": ["swaync-client", "-t", "-sw"],
        "waybar": [str(paths.waybar_script)],
        "mute-output": ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
        "mute-microphone": ["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle"],
        **{action: [power, action] for action in ("lock", "suspend", "hibernate", "logout", "reboot", "shutdown")},
    }


def quick_action_command(action):
    command = quick_action_commands().get(action)
    if command is None:
        raise ValueError(f"Unknown quick action: {action}")
    return command


def program_is_there(program):
    """Tell whether a name on PATH or the path of a script leads to an executable file."""
    return shutil.which(program) is not None


def available_quick_actions():
    """Return the names of the actions that can run here, looking for each program once."""
    commands = quick_action_commands()
    there = {program: program_is_there(program) for program in {command[0] for command in commands.values()}}
    return {action for action, command in commands.items() if there[command[0]]}


def require_quick_action(action):
    """Raise ValueError naming the program if it is not there (any more)."""
    program = quick_action_command(action)[0]
    if not program_is_there(program):
        raise ValueError(f"{program} is missing or not executable")
