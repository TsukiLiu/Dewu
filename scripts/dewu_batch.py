# /// script
# requires-python = ">=3.12"
# dependencies = ["Pillow>=11,<14", "numpy>=2,<3", "opencv-python-headless>=4.10,<6", "psd-tools>=1.10,<2"]
# ///

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageCms, ImageDraw, ImageFont, ImageOps

from composition import BACKGROUND, LAYOUTS, read_product, read_psd, render_style, render_white

SOURCE_TYPES = {'.psd', '.jpg', '.jpeg', '.png', '.tif', '.tiff', '.webp'}
SKU_TEXT = r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}'
SKU = re.compile(SKU_TEXT)
STYLE_FOLDER = re.compile(r'S[0-9]+', re.I)
SIDE = re.compile(rf'(?P<sku>{SKU_TEXT})-(?P<view>[yd])(?P<number>[1-9][0-9]*)', re.I)
COVER = re.compile(rf'(?P<sku>{SKU_TEXT})-c5\.1(?: 2)?', re.I)


@dataclass(frozen=True)
class Pair:
    front: Path
    back: Path


def require_directory(path: Path) -> Path:
    path = path.expanduser().resolve(strict=True)
    if not path.is_dir():
        raise ValueError(f'这不是文件夹：{path}')
    return path


def discover(root: Path, finished: bool = False) -> list[Path]:
    paths = []
    for folder, subfolders, files in os.walk(root):
        subfolders[:] = [name for name in subfolders if not name.startswith('.')
                         and (finished or not re.fullmatch(r'套图成品(?: [0-9]+)?', name))]
        for name in files:
            path = Path(folder) / name
            if name.startswith('.') or path.suffix.lower() not in SOURCE_TYPES:
                continue
            if finished or not COVER.fullmatch(path.stem):
                paths.append(path)
    return sorted(paths, key=lambda path: str(path.relative_to(root)).casefold())


def inferred_sku(root: Path, path: Path) -> str:
    match = SIDE.fullmatch(path.stem) or COVER.fullmatch(path.stem)
    if match:
        return match['sku'].upper()
    folders = path.relative_to(root).parts[:-1] + (root.name,)
    return next((part.upper() for part in folders if STYLE_FOLDER.fullmatch(part)), 'unassigned')


def caption_font() -> ImageFont.ImageFont:
    for path in ('/System/Library/Fonts/Supplemental/Arial Unicode.ttf',
                 '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'):
        if Path(path).is_file():
            return ImageFont.truetype(path, 14)
    return ImageFont.load_default(size=14)


def thumbnail(path: Path, limit: tuple[int, int]) -> Image.Image:
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened)
        image.thumbnail(limit, Image.Resampling.LANCZOS)
        return image.convert('RGBA')


def source_priority(path: Path) -> int:
    if path.suffix.lower() == '.psd' or SIDE.fullmatch(path.stem) or COVER.fullmatch(path.stem):
        return 0
    with Image.open(path) as image:
        return 1 if min(image.size) / max(image.size) >= 0.9 else 2


def inspect_sources(root: Path, output: Path, finished: bool) -> None:
    paths = discover(root, finished)
    raster = {(path.parent, path.stem.casefold()): path for path in paths if path.suffix.lower() != '.psd'}
    psd = {(path.parent, path.stem.casefold()) for path in paths if path.suffix.lower() == '.psd'}
    groups: dict[str, list[tuple[int, Path]]] = defaultdict(list)
    for path in paths:
        key = (path.parent, path.stem.casefold())
        if path.suffix.lower() == '.psd' or key not in psd:
            try:
                rank = source_priority(path)
            except (OSError, ValueError):
                rank = 3
            groups[inferred_sku(root, path)].append((rank, path))
    if not groups:
        raise ValueError('没有找到可用的 PSD 或栅格图。')
    output.mkdir(parents=True, exist_ok=False)
    font = caption_font()
    inventory = {}
    for sku, items in sorted(groups.items()):
        records = []
        ordered = [path for _, path in sorted(items)]
        for offset in range(0, len(ordered), 20):
            page = ordered[offset:offset + 20]
            columns = min(5, len(page))
            width, height = 236, 255
            sheet = Image.new('RGB', (width * columns, height * ((len(page) + columns - 1) // columns)), (248,)*3)
            draw = ImageDraw.Draw(sheet)
            name = f'{sku}-{offset // 20 + 1}.jpg'
            for index, path in enumerate(page):
                number = offset + index + 1
                preview = raster.get((path.parent, path.stem.casefold()), path)
                error = None
                x, y = (index % columns) * width, (index // columns) * height
                try:
                    try:
                        thumb = thumbnail(preview, (width - 10, height - 37))
                    except (OSError, ValueError):
                        if path.suffix.lower() != '.psd':
                            raise
                        merged, _ = read_psd(path)
                        merged.thumbnail((width - 10, height - 37), Image.Resampling.LANCZOS)
                        thumb = merged.convert('RGBA')
                    sheet.paste(thumb, (x + (width - thumb.width) // 2, y + 3), thumb.getchannel('A'))
                except (OSError, ValueError, RuntimeError) as exc:
                    error = str(exc)
                    draw.text((x + 8, y + 25), 'Preview unavailable', fill='#444', font=font)
                draw.text((x + 5, y + height - 32), f'{number:02d}  {path.name[:25]}', fill='#171717', font=font)
                subfolder = path.parent.relative_to(root)
                if subfolder.parts:
                    draw.text((x + 5, y + height - 17), subfolder.as_posix()[-25:], fill='#484848', font=font)
                record = {'id': number, 'path': path.relative_to(root).as_posix(), 'sheet': name}
                if error:
                    record['preview_error'] = error
                records.append(record)
            sheet.save(output / name, quality=91)
        inventory[sku] = records
    (output / 'inventory.json').write_text(json.dumps(inventory, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(output)


def source_path(root: Path, value: str) -> Path:
    path = Path(value)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError(f'素材路径须相对于源目录：{value}')
    resolved = (root / path).resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_file() or resolved.suffix.lower() not in SOURCE_TYPES:
        raise ValueError(f'无效素材路径：{value}')
    return resolved


def read_manifest(root: Path, manifest: Path) -> dict[str, list[Pair]]:
    data = json.loads(manifest.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not data:
        raise ValueError('清单须包含款号和对应的正反面配对。')
    styles = {}
    used = set()
    for name, entries in sorted(data.items()):
        sku = name.upper()
        if not SKU.fullmatch(sku) or sku in styles or not isinstance(entries, list) or not entries:
            raise ValueError(f'款号或配对无效：{name}')
        pairs = []
        for entry in entries:
            if not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) for key in ('front', 'back')):
                raise ValueError(f'{sku} 缺少 front 或 back 路径。')
            front, back = (source_path(root, entry[key]) for key in ('front', 'back'))
            if front == back or used.intersection((front, back)):
                raise ValueError(f'{sku} 重复使用素材：{front.name} / {back.name}')
            used.update((front, back))
            pairs.append(Pair(front, back))
        styles[sku] = pairs
    return styles


def named_styles(root: Path) -> dict[str, list[Pair]]:
    groups = defaultdict(dict)
    known_folders = set()
    for path in discover(root):
        guess = inferred_sku(root, path)
        if guess != 'unassigned':
            known_folders.add(guess)
        match = SIDE.fullmatch(path.stem)
        if not match:
            continue
        sku, view, number = match['sku'].upper(), match['view'].lower(), int(match['number'])
        path = source_path(root, path.relative_to(root).as_posix())
        index = (number, view)
        existing = groups[sku].get(index)
        if existing is not None:
            same_stem = existing.parent == path.parent and existing.stem.casefold() == path.stem.casefold()
            if not same_stem or (existing.suffix.lower() == '.psd') == (path.suffix.lower() == '.psd'):
                raise ValueError(f'{sku} 有重复的 {view}{number} 素材，请提供清单。')
            if existing.suffix.lower() == '.psd':
                continue
        groups[sku][index] = path
    if not groups or known_folders.difference(groups):
        raise ValueError('有未按 y/d 命名的款号。请先生成缩略图，再提供正反面配对清单。')
    styles = {}
    for sku, images in sorted(groups.items()):
        numbers = {number for number, _ in images}
        if numbers != set(range(1, len(numbers) + 1)):
            raise ValueError(f'{sku} 的颜色编号存在跳号，请核对素材或使用清单。')
        styles[sku] = []
        for number in sorted(numbers):
            try:
                styles[sku].append(Pair(images[number, 'y'], images[number, 'd']))
            except KeyError as exc:
                raise ValueError(f'{sku} 第 {number} 色的正反面素材不齐。') from exc
    return styles


def validate_jpeg(path: Path, dimensions: tuple[int, int], background: tuple[int, int, int]) -> None:
    with Image.open(path) as image:
        if image.format != 'JPEG' or image.size != dimensions or image.mode != 'RGB':
            raise ValueError(f'成品格式或尺寸错误：{path}')
        profile = image.info.get('icc_profile')
        if not profile or 'sRGB' not in ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(profile))):
            raise ValueError(f'成品缺少 sRGB 配置：{path}')
        w, h = dimensions
        if any(image.getpixel(point) != background for point in ((0, 0), (w-1, 0), (0, h-1), (w-1, h-1))):
            raise ValueError(f'成品背景或边界异常：{path}')
        if all(low == high for low, high in image.getextrema()):
            raise ValueError(f'成品是空白图：{path}')


def validate_batch(batch: Path) -> dict[str, int]:
    counts = {}
    for folder in sorted(batch.iterdir()):
        if not folder.is_dir() or not SKU.fullmatch(folder.name):
            raise ValueError(f'成品目录结构异常：{folder}')
        sku = folder.name
        files = {path.name for path in folder.iterdir()}
        sides = [SIDE.fullmatch(Path(name).stem) for name in files]
        colours = {int(item['number']) for item in sides if item}
        if not colours or colours != set(range(1, len(colours) + 1)):
            raise ValueError(f'{sku} 的白底图缺少有效的颜色编号。')
        expected = {sku + spec.suffix for spec in LAYOUTS}
        for number in colours:
            for side in ('y', 'd'):
                expected.add(f'{sku}-{side}{number}.jpg')
        if files != expected:
            raise ValueError(f'{sku} 有缺图或多余文件：{sorted(files ^ expected)}')
        for filename in expected:
            is_cover = COVER.fullmatch(Path(filename).stem)
            size = (3000, 4000 if filename.endswith(' 2.jpg') else 3000)
            validate_jpeg(folder / filename, size, BACKGROUND if is_cover else (255,)*3)
        counts[sku] = len(expected)
    if not counts:
        raise ValueError('没有成品款号。')
    return counts


def destination_path(root: Path, output: Path | None) -> Path:
    if output is not None:
        output = output.expanduser().absolute()
        if os.path.lexists(output):
            raise FileExistsError(f'成品目录已存在：{output}')
        return output
    index, destination = 2, root / '套图成品'
    while os.path.lexists(destination):
        destination = root / f'套图成品 {index}'
        index += 1
    return destination


def finish(batch: Path, target: Path) -> None:
    counts = validate_batch(batch)
    if os.path.lexists(target):
        raise FileExistsError(f'成品目录已存在：{target}')
    batch.rename(target)
    print(f'已保存到 {target}')
    for sku, count in counts.items():
        print(f'{sku} · {count} 张')
    print(f'合计 {sum(counts.values())} 张')


def render_batch(styles: dict[str, list[Pair]], target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix='.dewu-') as temporary:
        batch = Path(temporary) / 'batch'
        for sku, pairs in styles.items():
            folder = batch / sku
            folder.mkdir(parents=True)
            print(f'处理中 {sku} · {len(pairs)} 色', flush=True)
            fronts = []
            for number, pair in enumerate(pairs, 1):
                for view, path in (('y', pair.front), ('d', pair.back)):
                    try:
                        product = read_product(path)
                    except (OSError, ValueError, RuntimeError, ImageCms.PyCMSError) as exc:
                        raise ValueError(f'读取素材失败：{path} · {exc}') from exc
                    if view == 'y':
                        fronts.append(product)
                    render_white(product, folder / f'{sku}-{view}{number}.jpg')
            render_style(fronts, folder, sku)
        finish(batch, target)


def publish_batch(batch: Path, target: Path) -> None:
    if target.resolve().is_relative_to(batch):
        raise ValueError('成品目标目录须位于试跑目录之外。')
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix='.dewu-') as temporary:
        copy = Path(temporary) / 'batch'
        shutil.copytree(batch, copy)
        finish(copy, target)


def main() -> int:
    parser = argparse.ArgumentParser(description='得物服装灰底套图和正反面白底图')
    commands = parser.add_subparsers(dest='command', required=True)
    inspect_parser = commands.add_parser('inspect', help='生成缩略图与素材路径清单')
    inspect_parser.add_argument('source', type=Path)
    inspect_parser.add_argument('--output', required=True, type=Path)
    inspect_parser.add_argument('--finished', action='store_true', help='缩略图包含灰底成品')
    render_parser = commands.add_parser('render', help='生成灰底和白底成品')
    render_parser.add_argument('source', type=Path)
    render_parser.add_argument('--manifest', type=Path)
    render_parser.add_argument('--output', type=Path)
    publish_parser = commands.add_parser('publish', help='核验并按款号保存试跑成品')
    publish_parser.add_argument('source', type=Path, help='原素材目录')
    publish_parser.add_argument('batch', type=Path, help='试跑成品目录')
    publish_parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        root = require_directory(args.source)
        if args.command == 'inspect':
            inspect_sources(root, args.output.expanduser().absolute(), args.finished)
        else:
            target = destination_path(root, args.output)
            if args.command == 'render':
                styles = read_manifest(root, args.manifest.expanduser()) if args.manifest else named_styles(root)
                render_batch(styles, target)
            else:
                publish_batch(require_directory(args.batch), target)
    except (OSError, ValueError, RuntimeError, ImageCms.PyCMSError) as exc:
        print(f'处理失败 · {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
