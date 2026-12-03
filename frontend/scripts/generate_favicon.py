"""One-shot: build Ringoo favicon/icon/apple-icon from public/logo/logonb.png."""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
src = ROOT / "public" / "logo" / "logonb.png"
out_dir = ROOT / "src" / "app"

img = Image.open(src).convert("RGBA")
w, h = img.size
side = min(w, h)
left = (w - side) // 2
top = (h - side) // 2
square = img.crop((left, top, left + side, top + side))


def resize(size: int) -> Image.Image:
    return square.resize((size, size), Image.Resampling.LANCZOS)


icon512 = resize(512)
icon512.save(out_dir / "icon.png", format="PNG", optimize=True)

apple = resize(180)
apple.save(out_dir / "apple-icon.png", format="PNG", optimize=True)

sizes = [16, 32, 48, 64, 128, 256]
ico_images = [resize(s) for s in sizes]
ico_path = out_dir / "favicon.ico"
ico_images[-1].save(
    ico_path,
    format="ICO",
    sizes=[(s, s) for s in sizes],
    append_images=ico_images[:-1],
)

for p in [ico_path, out_dir / "icon.png", out_dir / "apple-icon.png"]:
    im = Image.open(p)
    print(p.name, im.format, im.size, p.stat().st_size)
