import os

from textual.color import Color, ColorParseError
from textual.theme import Theme

PALETTES = {
    "libregram-dark": ("#b194ff", "#0e0d14", "#191724", "#e9e6f5"),
    "dracula": ("#bd93f9", "#282a36", "#343746", "#f8f8f2"),
    "catppuccin-mocha": ("#cba6f7", "#1e1e2e", "#313244", "#cdd6f4"),
    "gruvbox": ("#fabd2f", "#1d2021", "#32302f", "#ebdbb2"),
    "nord": ("#88c0d0", "#2e3440", "#3b4252", "#eceff4"),
    "tokyo-night": ("#7aa2f7", "#1a1b26", "#24283b", "#c0caf5"),
    "monochrome": ("#eeeeee", "#000000", "#222222", "#eeeeee"),
    "light": ("#6443ab", "#faf9fe", "#ebe8f5", "#231d35"),
}


def install(app, config) -> list[str]:
    themes = {
        name: {
            "primary": p,
            "background": b,
            "surface": s,
            "foreground": f,
            "dark": name != "light",
        }
        for name, (p, b, s, f) in PALETTES.items()
    }
    for name, custom in config.themes.items():
        palette = themes["libregram-dark"].copy()
        if isinstance(custom, dict):
            palette.update({k: v for k, v in custom.items() if k in palette})
            themes[name] = palette
    valid = []
    for name, values in themes.items():
        try:
            for key, value in values.items():
                if key != "dark":
                    Color.parse(value)
            app.register_theme(
                Theme(
                    name,
                    **values,
                    accent=values["primary"],
                    secondary=values["primary"],
                    panel=values["surface"],
                )
            )
            valid.append(name)
        except (TypeError, ValueError, AttributeError, ColorParseError):
            continue
    app.theme = (
        "monochrome"
        if os.getenv("TERM") in ("linux", "dumb") or "NO_COLOR" in os.environ
        else config.theme
        if config.theme in valid
        else valid[0]
    )
    return valid
