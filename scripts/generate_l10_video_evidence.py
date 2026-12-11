"""Extract annotated review frames for the recorded row-31 L10 t000 replay."""

from pathlib import Path

import cv2
from PIL import Image, ImageDraw, ImageFont


VIDEO = Path("runs/2026-12-11-l10-t000-touch-review-v4/l10/b-l10-t000-both-l0/seed-4031/review-video/full.mp4")
OUT = Path("reports/2026-12-11-l10-video-evidence")


def frame_at(index):
    capture = cv2.VideoCapture(str(VIDEO))
    if not capture.isOpened():
        raise RuntimeError(f"cannot open {VIDEO}")
    capture.set(cv2.CAP_PROP_POS_FRAMES, index)
    ok, frame = capture.read()
    capture.release()
    if not ok:
        raise RuntimeError(f"cannot read frame {index}")
    return Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))


def captioned(image, title, subtitle):
    font = ImageFont.truetype("DejaVuSans.ttf", 20)
    small = ImageFont.truetype("DejaVuSans.ttf", 15)
    canvas = Image.new("RGB", (image.width, image.height + 76), "white")
    canvas.paste(image, (0, 76))
    draw = ImageDraw.Draw(canvas)
    draw.text((12, 8), title, font=font, fill="#17212b")
    draw.text((12, 43), subtitle, font=small, fill="#394956")
    return canvas


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    nodes = [
        (345, "01-first-negative.png", "First negative observation · step 345",
         "First miss after injection at step 344; monitor waits for another sample."),
        (350, "02-confirmed-loss.png", "Rollback confirmed · step 350",
         "Two consecutive misses; stove and moka-pot relations both reported lost."),
        (350, "03-anchor-selected.png", "Anchor selected · step 350",
         "Observed contact history ranks frame 49 first (alternatives 48, 47, 46)."),
        (49, "04-anchor-frame-49.png", "Selected historical anchor · frame 49",
         "This recorded pre-contact pose is the target selected later at step 350."),
        (491, "05-returned-anchor.png", "Returned to anchor · step 491",
         "Cartesian handoff verified at 1.34 cm position error and 0.00134 rad orientation error."),
    ]
    images = {}
    for index, name, title, subtitle in nodes:
        image = captioned(frame_at(index), title, subtitle)
        image.save(OUT / name)
        images[name] = image

    left, right = images["04-anchor-frame-49.png"], images["05-returned-anchor.png"]
    gap = 24
    comparison = Image.new("RGB", (left.width + right.width + gap,
                                    max(left.height, right.height)), "#e8edf1")
    comparison.paste(left, (0, 0))
    comparison.paste(right, (left.width + gap, 0))
    ImageDraw.Draw(comparison).text((left.width + 4, 20), "→", fill="#15212a",
                                    font=ImageFont.truetype("DejaVuSans.ttf", 26))
    comparison.save(OUT / "06-anchor-return-comparison.png")


if __name__ == "__main__":
    main()
