"""Draw the app icon (rounded square + cat face) at 1024px with AppKit, then build Korosuke.icns."""
import subprocess
import sys
import tempfile
from pathlib import Path

import AppKit


def draw_png(path: Path, size: int = 1024) -> None:
    img = AppKit.NSImage.alloc().initWithSize_((size, size))
    img.lockFocus()
    rect = AppKit.NSMakeRect(size * 0.06, size * 0.06, size * 0.88, size * 0.88)
    shape = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, size * 0.2, size * 0.2)
    top = AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(0.98, 0.55, 0.20, 1)
    bottom = AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(0.85, 0.22, 0.18, 1)
    AppKit.NSGradient.alloc().initWithStartingColor_endingColor_(top, bottom).drawInBezierPath_angle_(shape, -90)
    font = AppKit.NSFont.systemFontOfSize_(size * 0.56)
    text = AppKit.NSAttributedString.alloc().initWithString_attributes_("🐱", {AppKit.NSFontAttributeName: font})
    w, h = text.size()
    text.drawAtPoint_(((size - w) / 2, (size - h) / 2 - size * 0.02))
    img.unlockFocus()
    rep = AppKit.NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
    rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(str(path), True)


def build_icns(out: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        base = Path(d) / "base.png"
        draw_png(base)
        iconset = Path(d) / "Korosuke.iconset"
        iconset.mkdir()
        for s in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                px = s * scale
                name = f"icon_{s}x{s}{'@2x' if scale == 2 else ''}.png"
                subprocess.run(["sips", "-z", str(px), str(px), str(base), "--out", str(iconset / name)],
                               check=True, capture_output=True)
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True)


if __name__ == "__main__":
    build_icns(Path(sys.argv[1]))
