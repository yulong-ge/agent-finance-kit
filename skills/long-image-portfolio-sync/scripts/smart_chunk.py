#!/usr/bin/env python3
"""
长图智能分块工具 — 按浅黄色横向板块标题条自动检测并结构化分块。
适用色域前提：标题条背景满足 RGB (R > 200, G > 180, B < 170)、单行占比 > 30%、连续高度 > 10px。
可选依赖：Pillow + NumPy（可通过 `uv sync --extra vision` 或 `--with pillow --with numpy` 安装）。

用法:
    uv run --extra vision python skills/long-image-portfolio-sync/scripts/smart_chunk.py <image_path> <output_dir>
输出:
    chunk_00.jpg, chunk_01.jpg, ... + manifest.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Tuple


def compute_content_ranges(
    yellow_bands: List[Tuple[int, int]],
    total_height: int,
    max_content_h: int = 680,
) -> List[Dict[str, Any]]:
    """根据标题条起止行计算非重叠内容切片，避免边界错位与零高度切片。"""
    if not yellow_bands:
        raise ValueError("未检测到有效黄色标题条，无法进行结构化分块")
    if total_height <= 0:
        raise ValueError(f"图片高度无效: {total_height}")
    if max_content_h <= 0:
        raise ValueError(f"max_content_h 必须大于 0: {max_content_h}")

    chunks: List[Dict[str, Any]] = []
    for i, (_band_start, band_end) in enumerate(yellow_bands):
        content_start = band_end + 1
        content_end = yellow_bands[i + 1][0] if i + 1 < len(yellow_bands) else total_height
        content_h = content_end - content_start
        if content_h <= 0:
            continue

        if content_h <= max_content_h:
            chunks.append(
                {
                    "section": i,
                    "sub": 0,
                    "content_range": (content_start, content_end),
                }
            )
        else:
            n_sub = (content_h + max_content_h - 1) // max_content_h
            for j in range(n_sub):
                cs = content_start + (content_h * j) // n_sub
                ce = content_start + (content_h * (j + 1)) // n_sub if j < n_sub - 1 else content_end
                if ce > cs:
                    chunks.append({"section": i, "sub": j, "content_range": (cs, ce)})

    if not chunks:
        raise ValueError("标题条之间无有效内容区域，无法生成分块")
    return chunks


def detect_yellow_bands(img: Any, width: int, min_band_height: int = 10) -> List[Tuple[int, int]]:
    """检测黄色标题条的起止 y 坐标（闭区间）。"""
    import numpy as np

    arr = np.array(img.convert("RGB"))
    yellow_mask = (arr[:, :, 0] > 200) & (arr[:, :, 1] > 180) & (arr[:, :, 2] < 170)
    yellow_per_row = yellow_mask.sum(axis=1)
    threshold = width * 0.3
    yellow_rows = yellow_per_row > threshold

    bands: List[Tuple[int, int]] = []
    in_band = False
    start = 0
    for y in range(len(yellow_rows)):
        if yellow_rows[y] and not in_band:
            start = y
            in_band = True
        elif not yellow_rows[y] and in_band:
            if y - start > min_band_height:
                bands.append((start, y - 1))
            in_band = False
    if in_band and len(yellow_rows) - start > min_band_height:
        bands.append((start, len(yellow_rows) - 1))
    return bands


def generate_chunks(
    img: Any,
    yellow_bands: List[Tuple[int, int]],
    output_dir: str,
    max_content_h: int = 680,
    scale: float = 1.5,
) -> List[Dict[str, Any]]:
    """按标题条生成结构化分块图片与 manifest.json。"""
    from PIL import Image

    if scale <= 0:
        raise ValueError(f"scale 必须大于 0: {scale}")

    w, h = img.size
    chunks = compute_content_ranges(yellow_bands, h, max_content_h=max_content_h)
    os.makedirs(output_dir, exist_ok=True)

    header_crops = {
        i: img.crop((0, s, w, e + 1)) for i, (s, e) in enumerate(yellow_bands)
    }

    manifest: List[Dict[str, Any]] = []
    for idx, chunk in enumerate(chunks):
        sec = chunk["section"]
        cs, ce = chunk["content_range"]
        header = header_crops[sec]
        content = img.crop((0, cs, w, ce))

        combined = Image.new("RGB", (w, header.height + content.height), (255, 255, 255))
        combined.paste(header, (0, 0))
        combined.paste(content, (0, header.height))

        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(combined.height * scale)))
        fname = f"chunk_{idx:02d}.jpg"
        combined.resize((new_w, new_h), Image.LANCZOS).save(
            os.path.join(output_dir, fname), quality=98
        )

        manifest.append(
            {
                "idx": idx,
                "file": fname,
                "section": sec,
                "sub": chunk["sub"],
                "content_y": [cs, ce],
                "resized_to": [new_w, new_h],
            }
        )
        print(f"  chunk {idx}: section={sec} sub={chunk['sub']} -> {fname} ({new_w}x{new_h})")

    with open(os.path.join(output_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="按黄色标题条对长图进行结构化分块")
    parser.add_argument("image_path", help="输入图片路径")
    parser.add_argument("output_dir", help="分块输出目录")
    parser.add_argument("--max-content-height", type=int, default=680, help="单个分块最大内容区高度")
    parser.add_argument("--scale", type=float, default=1.5, help="输出放大倍数")
    return parser


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        from PIL import Image
    except ImportError as exc:
        print(f"错误: 缺少可选依赖 Pillow ({exc})，请使用 uv run --with pillow --with numpy 运行。", file=sys.stderr)
        return 1

    try:
        with Image.open(args.image_path) as img:
            w, h = img.size
            print(f"图片尺寸: {w}x{h}")
            bands = detect_yellow_bands(img, w)
            print(f"检测到 {len(bands)} 个黄色标题条")
            manifest = generate_chunks(
                img,
                bands,
                args.output_dir,
                max_content_h=args.max_content_height,
                scale=args.scale,
            )
    except (OSError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1

    print(f"\n生成 {len(manifest)} 个分块")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
