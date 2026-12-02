#!/usr/bin/env python3
"""检测成片四周是否有黑边（crop 填充后仍残留的情况）。
用法: python check_blackbars.py <video1> <video2> ...
输出 JSON 行。
"""
import sys, json, subprocess
import numpy as np
import imageio_ffmpeg

FF = imageio_ffmpeg.get_ffmpeg_exe()
W, H = 1080, 1440
THRESH = 14          # 判定为黑的行/列平均亮度上限
MIN_BAR = 8          # 少于 8px 视为抗锯齿/压缩噪点，不算黑边


def probe(path, t):
    cmd = [FF, '-v', 'error', '-ss', str(t), '-i', path,
           '-frames:v', '1', '-vf', 'format=gray',
           '-f', 'rawvideo', '-pix_fmt', 'gray', '-']
    r = subprocess.run(cmd, capture_output=True)
    if len(r.stdout) < W * H:
        return None
    return np.frombuffer(r.stdout[:W * H], dtype=np.uint8).reshape(H, W)


def edges(arr):
    row = arr.mean(axis=1)
    col = arr.mean(axis=0)
    def run(vals, rev=False):
        seq = vals[::-1] if rev else vals
        n = 0
        for v in seq:
            if v < THRESH:
                n += 1
            else:
                break
        return n
    return {  # px
        'top': run(row), 'bottom': run(row, True),
        'left': run(col), 'right': run(col, True),
        'center_luma': float(arr[H//3:2*H//3, W//3:2*W//3].mean()),
    }


for path in sys.argv[1:]:
    times = [1, 4, 8, 13, 18]
    frames = []
    for t in times:
        a = probe(path, t)
        if a is not None:
            frames.append({'t': t, **edges(a)})
    if not frames:
        print(json.dumps({'file': path, 'error': 'no frame decoded'}, ensure_ascii=False))
        continue
    bars = {k: max(f[k] for f in frames) for k in ('top', 'bottom', 'left', 'right')}
    dark = min(f['center_luma'] for f in frames)
    has_bar = any(v >= MIN_BAR for v in bars.values()) and dark >= 25
    print(json.dumps({
        'file': path,
        'max_bars_px': bars,
        'min_center_luma': round(dark, 1),
        'has_blackbar': has_bar,
        'frames': frames,
    }, ensure_ascii=False))
