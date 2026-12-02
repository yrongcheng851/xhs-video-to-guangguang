#!/usr/bin/env python3
"""配置读写层。所有个人信息都来自使用者自己跑 setup.py 填的配置，
本模块不含任何默认值里的真实店铺/路径/账号。

查找顺序：环境变量 > 指定配置文件 > ~/.xhs-video-to-guangguang/config.json
"""
from __future__ import annotations

import json
import os
from pathlib import Path

CONFIG_NAME = "config.json"
DEFAULT_PATH = Path.home() / ".xhs-video-to-guangguang" / CONFIG_NAME

# 包内自带的发布器（修复了挂品弹窗滚动，别人装包即用）
BUNDLED_PUBLISHER = Path(__file__).resolve().parent / "publisher" / "batch_publish.py"

# 环境变量覆盖（CI/无交互场景用）
ENV_VARS = {
    "work_dir": "XHS2GG_WORK_DIR",
    "video_pipeline": "XHS2GG_VIDEO_PIPELINE",
    "publish_script": "XHS2GG_PUBLISH_SCRIPT",
    "python_bin": "XHS2GG_PYTHON",
    "cookies": "XHS2GG_COOKIES",
}

DEFAULTS = {
    "work_dir": str(Path.home() / "Videos" / "xhs-video-to-guangguang"),
    "video_pipeline": "",                      # 必填：video-auto-edit 的 pipeline.py 绝对路径
    "publish_script": str(BUNDLED_PUBLISHER),  # 默认用包内发布器（已修复挂品弹窗滚动）
    "python_bin": "",       # 留空 = 当前解释器
    "cookies": "",          # 可选：Netscape cookies.txt
    "qnp_shops_root": "",   # 可选：发布器店铺根目录（默认 ~/xhs-video-to-guangguang/qianniu-work/shops）
    "shops": {},            # {店名: {topics: [], video_dir: "", account_note: ""}}
    "settings": {
        "hold_seconds": 0,          # 0 = 长期驻留，用户手动关窗口
        "title_max_len": 20,
        "auto_goods": False,        # 红线：绝不自动挂车
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = json.loads(json.dumps(base))  # deep copy
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str | Path | None = None) -> dict:
    """读取配置，返回合并了默认值的字典，附加 _path 字段。"""
    target = Path(path).expanduser() if path else DEFAULT_PATH
    data = {}
    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    cfg = _merge(DEFAULTS, data)
    for key, env in ENV_VARS.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    cfg["_path"] = str(target)
    return cfg


def save(cfg: dict, path: str | Path | None = None) -> Path:
    """写入配置（去掉 _path 等运行时字段）。"""
    target = Path(path).expanduser() if path else DEFAULT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in cfg.items() if not k.startswith("_")}
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def write_target(path: str | Path | None = None) -> str:
    target = Path(path).expanduser() if path else DEFAULT_PATH
    return str(target)
