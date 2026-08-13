#!/usr/bin/env python3
"""
长图智能分块工具 — 按黄色标题条自动检测并结构化分块
用法: python smart_chunk.py <image_path> <output_dir>
输出: chunk_00.jpg, chunk_01.jpg, ... + manifest.json
"""
from PIL import Image
import numpy as np
import os, json, sys

def detect_yellow_bands(img, w):
    """检测黄色标题条位置"""
    arr = np.array(img.convert('RGB'))
    yellow_mask = (arr[:,:,0] > 200) & (arr[:,:,1] > 180) & (arr[:,:,2] < 170)
    yellow_per_row = yellow_mask.sum(axis=1)
    threshold = w * 0.3
    yellow_rows = yellow_per_row > threshold
    
    bands = []
    in_band = False
    start = 0
    for y in range(len(yellow_rows)):
        if yellow_rows[y] and not in_band:
            start = y; in_band = True
        elif not yellow_rows[y] and in_band:
            if y - start > 10:
                bands.append((start, y-1))
            in_band = False
    if in_band and len(yellow_rows) - start > 10:
        bands.append((start, len(yellow_rows)-1))
    return bands

def generate_chunks(img, yellow_bands, output_dir, max_content_h=680, scale=1.5):
    """按标题条生成分块"""
    w, h = img.size
    os.makedirs(output_dir, exist_ok=True)
    
    # 预提取每个标题条
    header_crops = {}
    for i, (s, e) in enumerate(yellow_bands):
        header_crops[i] = img.crop((0, s, w, e+1))
    
    chunks = []
    for i in range(len(yellow_bands)):
        content_start = yellow_bands[i][1] + 1
        content_end = yellow_bands[i+1][0] - 1 if i+1 < len(yellow_bands) else h
        content_h = content_end - content_start
        
        if content_h <= max_content_h:
            chunks.append({'section': i, 'sub': 0, 'content_range': (content_start, content_end)})
        else:
            n_sub = (content_h + max_content_h - 1) // max_content_h
            sub_size = content_h / n_sub
            for j in range(n_sub):
                cs = int(content_start + j * sub_size)
                ce = int(content_start + (j+1) * sub_size) if j < n_sub-1 else content_end
                chunks.append({'section': i, 'sub': j, 'content_range': (cs, ce)})
    
    manifest = []
    for idx, chunk in enumerate(chunks):
        sec = chunk['section']
        cs, ce = chunk['content_range']
        header = header_crops[sec]
        content = img.crop((0, cs, w, ce))
        
        combined = Image.new('RGB', (w, header.height + content.height), (255, 255, 255))
        combined.paste(header, (0, 0))
        combined.paste(content, (0, header.height))
        
        new_w = int(w * scale)
        new_h = int(combined.height * scale)
        fname = f'chunk_{idx:02d}.jpg'
        combined.resize((new_w, new_h), Image.LANCZOS).save(
            os.path.join(output_dir, fname), quality=98)
        
        manifest.append({
            'idx': idx, 'file': fname,
            'section': sec, 'sub': chunk['sub'],
            'content_y': [cs, ce],
            'resized_to': [new_w, new_h]
        })
        print(f"  chunk {idx}: section={sec} sub={chunk['sub']} -> {fname} ({new_w}x{new_h})")
    
    with open(os.path.join(output_dir, 'manifest.json'), 'w') as f:
        json.dump(manifest, f, indent=2)
    
    return manifest

if __name__ == '__main__':
    if len(sys.argv) < 3:
        print("用法: python smart_chunk.py <image_path> <output_dir>")
        sys.exit(1)
    
    img = Image.open(sys.argv[1])
    w, h = img.size
    print(f"图片尺寸: {w}x{h}")
    
    bands = detect_yellow_bands(img, w)
    print(f"检测到 {len(bands)} 个黄色标题条")
    
    manifest = generate_chunks(img, bands, sys.argv[2])
    print(f"\n生成 {len(manifest)} 个分块")
