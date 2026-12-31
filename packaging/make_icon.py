"""Draw the program's icon from the same parrot the tray uses. Windows only."""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

glyph = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
font = ImageFont.truetype("seguiemj.ttf", 220)
ImageDraw.Draw(glyph).text((20, 20), "\U0001F99C", font=font, embedded_color=True)
glyph = glyph.crop(glyph.getbbox())
glyph.thumbnail((256, 256), Image.LANCZOS)
icon = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
icon.paste(glyph, ((256 - glyph.width) // 2, (256 - glyph.height) // 2), glyph)
if len(icon.getcolors(70000) or range(99)) < 20:
    sys.exit("the parrot did not draw")
icon.save(Path(__file__).with_name("justsquawk.ico"),
          sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
