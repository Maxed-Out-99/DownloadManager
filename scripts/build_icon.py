"""Build the simple download-arrow app mark at Windows icon sizes."""
from pathlib import Path
from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[1] / "assets"
root.mkdir(exist_ok=True)
image = Image.new("RGBA", (1024, 1024))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((32, 32, 992, 992), radius=224, fill="#142439")
draw.rounded_rectangle((416, 208, 608, 576), radius=36, fill="#60c9ff")
draw.polygon([(280, 472), (744, 472), (512, 704)], fill="#60c9ff")
draw.rounded_rectangle((240, 728, 784, 824), radius=40, fill="#ffffff")
image.resize((256, 256), Image.Resampling.LANCZOS).save(root / "mdm.png")
image.save(root / "mdm.ico", sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
