import io
import os
from PIL import Image

DEFAULT_SIGNATURE_BG_THRESHOLD = 200


def _iter_rgba_pixels(img: Image.Image):
    """Return RGBA pixel iterator compatible across Pillow versions."""
    if hasattr(img, 'get_flattened_data'):
        return img.get_flattened_data()
    return img.getdata()


def strip_signature_background(
    img: Image.Image,
    threshold: int = DEFAULT_SIGNATURE_BG_THRESHOLD,
) -> tuple[Image.Image, bool, int]:
    """
    Convert near-white/bright background pixels (average RGB > threshold) and
    existing transparent pixels to `(255, 255, 255, 0)`.

    Returns `(rgba_image, has_ink, cleared_count)`.
    """
    rgba = img.convert('RGBA')
    datas = _iter_rgba_pixels(rgba)
    new_data = []
    has_ink = False
    cleared_count = 0

    for r, g, b, a in datas:
        if a < 20:
            new_data.append((255, 255, 255, 0))
            continue

        brightness = (r + g + b) / 3
        if brightness > threshold:
            new_data.append((255, 255, 255, 0))
            cleared_count += 1
        else:
            has_ink = True
            new_data.append((r, g, b, a))

    rgba.putdata(new_data)
    return rgba, has_ink, cleared_count


def remove_bg(img_path, output_path, threshold=DEFAULT_SIGNATURE_BG_THRESHOLD):
    """
    Remove bright/white background from `img_path` and write a transparent PNG to `output_path`.
    Writes atomically via a temporary file so in-place replacement is crash-safe.
    Returns `(has_ink, cleared_count)`.
    """
    with Image.open(img_path) as src:
        img, has_ink, cleared_count = strip_signature_background(src, threshold=threshold)

    out_buf = io.BytesIO()
    img.save(out_buf, 'PNG')
    out_bytes = out_buf.getvalue()

    abs_out = os.path.abspath(output_path)
    out_dir = os.path.dirname(abs_out)
    os.makedirs(out_dir, exist_ok=True)
    tmp_path = os.path.join(out_dir, f".tmp_{os.getpid()}_{os.path.basename(abs_out)}")
    try:
        with open(tmp_path, 'wb') as fh:
            fh.write(out_bytes)
        os.replace(tmp_path, abs_out)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return has_ink, cleared_count
