"""Basel Kafka brand constants for Jantem."""
import os

# Palette: black + coffee (Basel's brand decision, Dec 15 2026).
BLACK = "0B0908"
COFFEE = "6F4E37"
COFFEE_LIGHT = "C9A227"
CREAM = "F3EAE0"

BRAND_AR = "باسل كافكا"
BRAND_HANDLE = "@Basel_Kafka"

FONT_TITLE = os.environ.get("JANTEM_FONT_TITLE", "Aref Ruqaa")
FONT_BODY = os.environ.get("JANTEM_FONT_BODY", "Noto Naskh Arabic")

# Fonts ship with the repo so libass never falls back to a font it cannot shape
# Arabic with: that fallback renders isolated, reversed letters.
FONTS_DIR = os.environ.get("JANTEM_FONTS_DIR") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "fonts")

# ASS colours are &HAABBGGRR
def ass_color(hex_rgb, alpha="00"):
    r, g, b = hex_rgb[0:2], hex_rgb[2:4], hex_rgb[4:6]
    return f"&H{alpha}{b}{g}{r}"

TITLE_DUR = 2.6          # seconds of intro card
CHIP_ALPHA = "6E"        # ~57% transparent brand chip
