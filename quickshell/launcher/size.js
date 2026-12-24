.pragma library

// The wanted window size, or as much of it as the screen has. Both sizes have a width and a height.
function clamp(wanted, screen) {
    return {width: Math.min(wanted.width, screen.width), height: Math.min(wanted.height, screen.height)}
}
