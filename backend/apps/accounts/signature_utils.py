import io
import os
from PIL import Image, ImageFilter

DEFAULT_SIGNATURE_BG_THRESHOLD = 200
DEFAULT_LOCAL_CONTRAST_THRESHOLD = 25


def _iter_rgba_pixels(img: Image.Image):
    """Return RGBA pixel iterator compatible across Pillow versions."""
    if hasattr(img, 'get_flattened_data'):
        return img.get_flattened_data()
    return img.getdata()


def _estimate_local_background(rgba: Image.Image) -> tuple[Image.Image, Image.Image]:
    """
    Estimate smooth local paper illumination after compositing onto white so
    already-transparent pixels remain bright (255) instead of turning black (0).
    """
    w, h = rgba.size
    white_bg = Image.new('RGBA', (w, h), (255, 255, 255, 255))
    composited = Image.alpha_composite(white_bg, rgba)
    gray = composited.convert('L')

    small_w = max(8, w // 8)
    small_h = max(8, h // 8)
    bg_small = gray.resize((small_w, small_h), Image.Resampling.BILINEAR)
    bg_small = bg_small.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(3))
    bg = bg_small.resize((w, h), Image.Resampling.BILINEAR)
    return gray, bg


def strip_signature_background(
    img: Image.Image,
    threshold: int = DEFAULT_SIGNATURE_BG_THRESHOLD,
    local_contrast: int = DEFAULT_LOCAL_CONTRAST_THRESHOLD,
) -> tuple[Image.Image, bool, int]:
    """
    Convert bright/white background pixels (`(r + g + b) / 3 > threshold`),
    shaded paper pixels without ink contrast (`local_bg - luminance < local_contrast`),
    and existing transparent pixels to `(255, 255, 255, 0)`.

    Returns `(rgba_image, has_ink, cleared_count)`.
    """
    rgba = img.convert('RGBA')
    gray, bg = _estimate_local_background(rgba)

    rgba_data = _iter_rgba_pixels(rgba)
    gray_data = _iter_rgba_pixels(gray)
    bg_data = _iter_rgba_pixels(bg)

    new_data = []
    has_ink = False
    cleared_count = 0

    for (r, g, b, a), g_val, bg_val in zip(rgba_data, gray_data, bg_data):
        if a < 20:
            new_data.append((255, 255, 255, 0))
            continue

        brightness = (r + g + b) / 3
        if brightness > threshold or (local_contrast > 0 and (bg_val - g_val) < local_contrast):
            new_data.append((255, 255, 255, 0))
            cleared_count += 1
        else:
            has_ink = True
            new_data.append((r, g, b, a))

    rgba.putdata(new_data)
    return rgba, has_ink, cleared_count


def remove_bg(
    img_path,
    output_path,
    threshold=DEFAULT_SIGNATURE_BG_THRESHOLD,
    local_contrast=DEFAULT_LOCAL_CONTRAST_THRESHOLD,
):
    """
    Remove bright/shaded paper background from `img_path` and write a transparent
    PNG to `output_path` atomically via a temporary file.
    Returns `(has_ink, cleared_count)`.
    """
    with Image.open(img_path) as src:
        img, has_ink, cleared_count = strip_signature_background(
            src,
            threshold=threshold,
            local_contrast=local_contrast,
        )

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
