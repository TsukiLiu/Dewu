from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import cv2 as cv
import numpy as np
from PIL import Image, ImageCms, ImageOps
from psd_tools import PSDImage
from psd_tools.constants import Resource

CANVAS_WIDTH = 3000
BACKGROUND = (236, 236, 236)
ASSETS = Path(__file__).resolve().parents[1] / "assets"
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
KERNEL = cv.getStructuringElement(cv.MORPH_ELLIPSE, (5, 5))


@dataclass(frozen=True)
class ProductLayout:
    width: int
    height: int
    center: float
    bottom: int
    colour_offsets: tuple[int, ...] = ()
    max_spread: int = 0


@dataclass(frozen=True)
class CoverLayout:
    height: int
    suffix: str
    logo: str
    logo_position: tuple[int, int]
    single: ProductLayout
    multiple: ProductLayout


LAYOUTS = (
    CoverLayout(
        3000, "-c5.1.jpg", "square.png", (905, 325),
        ProductLayout(1881, 1673, 1500.5, 2540),
        ProductLayout(1950, 1669, 1385.5, 2540, (0, 119, 230), 420),
    ),
    CoverLayout(
        4000, "-c5.1 2.jpg", "portrait.png", (765, 560),
        ProductLayout(2338, 2077, 1516.5, 3309),
        ProductLayout(2318, 1984, 1363, 3222, (0, 142, 273), 384),
    ),
)


@dataclass(frozen=True)
class Product:
    image: Image.Image
    bounds: tuple[int, int, int, int]


def white_background_alpha(rgb: Image.Image) -> tuple[Image.Image, Image.Image]:
    pixels = np.asarray(rgb)
    contrast = 255 - pixels.min(axis=2)
    border = np.concatenate((contrast[0], contrast[-1], contrast[:, 0], contrast[:, -1]))
    if np.mean(border <= 12) < 0.98:
        raise ValueError("需要白底正面图或透明底正面图。")
    binary = (contrast >= 22).astype(np.uint8)
    binary = cv.morphologyEx(binary, cv.MORPH_CLOSE, KERNEL)
    contours, _ = cv.findContours(binary, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    if not contours:
        raise ValueError("无法从白底分离衣服轮廓，可改用透明底 PNG。")
    contour = max(contours, key=cv.contourArea)
    if cv.contourArea(contour) < contrast.size * 0.02:
        raise ValueError("识别到的衣服轮廓太小，可改用透明底 PNG。")

    foreground = cv.drawContours(np.zeros_like(contrast), [contour], 0, 255, cv.FILLED)
    core = cv.erode(foreground, KERNEL)
    edge = (cv.dilate(foreground, KERNEL) > 0) & (core == 0)
    peak = cv.dilate(contrast, KERNEL)[edge].clip(22)
    values = np.clip(contrast[edge] / peak, 0, 1)
    alpha = core.copy()
    alpha[edge] = np.round(values * 255).astype(np.uint8)

    # Undo the white matte along antialiased edges before compositing on grey.
    edge_pixels = alpha[edge] > 0
    recovered = pixels[edge].copy()
    recovered[edge_pixels] = np.clip(
        255 - (255 - recovered[edge_pixels]) * (255.0 / alpha[edge][edge_pixels, None]),
        0, 255,
    ).astype(np.uint8)
    unmatte = pixels.copy()
    unmatte[edge] = recovered
    return Image.fromarray(unmatte), Image.fromarray(alpha)


def read_psd(path: Path) -> tuple[Image.Image, bytes | None]:
    document = PSDImage.open(path)
    visible = [layer for layer in document if layer.visible]
    if len(visible) == 1:
        layer = visible[0]
        if (layer.kind == "pixel" and layer.opacity == 255 and not layer.has_mask()
                and not layer.has_vector_mask() and not layer.clipping and not layer.has_effects()):
            image = layer.topil(apply_icc=False)
            if image is not None:
                return image, document.image_resources.get_data(Resource.ICC_PROFILE)
    image = document.composite(force=True, ignore_preview=True, apply_icc=False)
    return image, document.image_resources.get_data(Resource.ICC_PROFILE)


def read_product(path: Path) -> Product:
    if path.suffix.lower() == ".psd":
        image, profile = read_psd(path)
    else:
        with Image.open(path) as original:
            image = ImageOps.exif_transpose(original)
        profile = image.info.get("icc_profile")

    alpha = None
    if "A" in image.getbands() or "transparency" in image.info:
        channel = image.convert("RGBA").getchannel("A")
        if channel.getextrema() != (255, 255):
            alpha = channel
    profile_image = image if image.mode in {"L", "RGB", "CMYK", "LAB"} else image.convert("RGB")
    if profile:
        rgb = ImageCms.profileToProfile(
            profile_image, ImageCms.ImageCmsProfile(io.BytesIO(profile)), SRGB, outputMode="RGB",
        )
    else:
        rgb = image.convert("RGB")
    if alpha is None:
        rgb, alpha = white_background_alpha(rgb)
    bounds = alpha.point(lambda value: 255 if value >= 192 else 0).getbbox()
    visible = alpha.getbbox()
    if bounds is None or visible is None:
        raise ValueError("正面图里没有可见衣服。")
    rgb.putalpha(alpha)
    left, top, _, _ = visible
    x0, y0, x1, y1 = bounds
    return Product(rgb.crop(visible), (x0 - left, y0 - top, x1 - left, y1 - top))


def colour_centers(layout: ProductLayout, total: int) -> tuple[float, ...]:
    if total == 1:
        return (layout.center,)
    group_center = layout.center + layout.colour_offsets[-1] / 2
    if total <= len(layout.colour_offsets):
        offsets = layout.colour_offsets[:total]
    else:
        step = min(layout.max_spread / 4, layout.max_spread / (total - 1))
        offsets = tuple(step * index for index in range(total))
    return tuple(group_center + offset - offsets[-1] / 2 for offset in offsets)


def paste_product(canvas: Image.Image, product: Product, layout: ProductLayout, center: float) -> None:
    x0, y0, x1, y1 = product.bounds
    scale = min(layout.width / (x1 - x0), layout.height / (y1 - y0))
    size = (max(1, round(product.image.width * scale)), max(1, round(product.image.height * scale)))
    resized = product.image.resize(size, Image.Resampling.LANCZOS)
    x = round(center - (x0 + x1) * scale / 2)
    y = round(layout.bottom - y1 * scale)
    canvas.paste(resized, (x, y), resized.getchannel("A"))


def render_style(products: list[Product], folder: Path, sku: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for spec in LAYOUTS:
        layout = spec.single if len(products) == 1 else spec.multiple
        centers = colour_centers(layout, len(products))
        canvas = Image.new("RGB", (CANVAS_WIDTH, spec.height), BACKGROUND)
        for product, center in reversed(list(zip(products, centers, strict=True))):
            paste_product(canvas, product, layout, center)
        with Image.open(ASSETS / spec.logo) as logo:
            canvas.paste(logo, spec.logo_position)
        save_jpeg(canvas, folder / (sku + spec.suffix))


def render_white(product: Product, destination: Path) -> None:
    left, top, right, bottom = product.bounds
    scale = 2777 / max(right - left, bottom - top)
    image = product.image
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    resized = image.resize(size, Image.Resampling.LANCZOS)
    origin = (round((3000 - (left + right) * scale) / 2), round((3000 - (top + bottom) * scale) / 2))
    canvas = Image.new("RGB", (3000, 3000), "white")
    canvas.paste(resized, origin, resized.getchannel("A"))
    save_jpeg(canvas, destination)


def save_jpeg(image: Image.Image, path: Path) -> None:
    image.save(path, format="JPEG", quality=96, subsampling=0, dpi=(72, 72), icc_profile=SRGB.tobytes())

