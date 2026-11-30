# Linux Crosshair V2

A lightweight, transparent, click-through crosshair overlay for Linux (inspired by Crosshair V2), built with Python 3, GTK 4, and Cairo — with **zero `pip` dependencies**.

## Anti-Cheat Safe by Design

This app is a **100% passive desktop overlay**:
- No memory reading or writing
- No `LD_PRELOAD` / DLL injection
- No Vulkan or OpenGL hooks
- No input simulation or interception

> **Tip:** Run your game in **Borderless Windowed** mode so the overlay stays visible on top without injecting anything into the game process.

## Features

- **6 Crosshair Styles:** `cross`, `cross-dot`, `dot`, `circle`, `t-cross`, `x-cross`
- **Full Customization:** Hex color + quick presets, size, gap, thickness, opacity
- **Outline:** Toggleable black outline with adjustable thickness for visibility on bright backgrounds
- **X/Y Offset:** Fine-tune center position (`-50` to `+50` px)
- **Presets & Persistence:** Automatically saved in `~/.config/linux-crosshair/config.json` (comes with `FPS Green`, `Sniper Dot`, and `Cyan Circle`)
- **Low Resource Usage:** Renders only a centered `320×320` Cairo surface with debounced redraws and disk writes
- **Click-Through:** Uses `surface.set_input_region(cairo.Region())` so all mouse clicks pass straight through

## Requirements

- Python 3
- GTK 4, Cairo, and PyGObject (`python3-gobject` on Fedora, `python3-gi` on Ubuntu/Debian)

## Usage

```bash
# Launch with the control panel
python3 crosshair.py

# Launch overlay only (uses last saved preset)
python3 crosshair.py --no-gui
```

## License

MIT
