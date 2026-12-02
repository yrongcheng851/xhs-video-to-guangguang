#!/usr/bin/env python3
"""店铺配置与路径解析：一个店铺一个目录，登录态/配置/产物完全隔离。

目录结构：
  shops/
    <shop>/
      session.enc     该店专属登录态（DPAPI 加密，互不覆盖）
      config.json     店铺规则：店名、商品关键词、话题、标题风格
      inbox/          待处理链接（一个链接一行）
      out/            成片
      logs/           运行日志

用法：
  from shop_config import paths, load_config, ensure
  p = ensure("momo")            # 建目录，返回路径字典
  cfg = load_config("momo")     # 读该店规则
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

SHOPS_ROOT = Path(os.environ.get("QNP_SHOPS_ROOT", r"D:\视频\qianniu-work\shops"))


def slug(name: str) -> str:
    """把店名转成安全的目录名（保留中英文数字，其余转 -）。"""
    s = re.sub(r"[^\w\-]+", "-", name.strip(), flags=re.UNICODE).strip("-")
    return s or "shop"


def resolve_shop(shop: str | None = None) -> str:
    value = (shop or os.environ.get("QNP_SHOP", "") or "").strip()
    if not value:
        raise ValueError("未指定店铺：请传 --shop 或设置 QNP_SHOP")
    return value


def shop_dir(shop: str | None = None) -> Path:
    return SHOPS_ROOT / slug(resolve_shop(shop))


def paths(shop: str | None = None) -> dict[str, Path]:
    base = shop_dir(shop)
    return {
        "base": base,
        "session": base / "session.enc",
        "config": base / "config.json",
        "out": base / "out",
        "logs": base / "logs",
        "inbox": base / "inbox",
        "trash": base / "out" / "_trash",
    }


def ensure(shop: str | None = None) -> dict[str, Path]:
    p = paths(shop)
    for key in ("base", "out", "logs", "inbox", "trash"):
        p[key].mkdir(parents=True, exist_ok=True)
    return p


def load_config(shop: str | None = None) -> dict:
    p = paths(shop)
    if p["config"].exists():
        return json.loads(p["config"].read_text(encoding="utf-8"))
    return {}


def save_config(cfg: dict, shop: str | None = None) -> Path:
    p = ensure(shop)
    p["config"].write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return p["config"]


def list_shops() -> list[str]:
    if not SHOPS_ROOT.exists():
        return []
    return sorted(d.name for d in SHOPS_ROOT.iterdir() if d.is_dir())


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "list":
        for s in list_shops():
            cfg = load_config(s)
            print(f"{s}\t{cfg.get('shop_name', '(未配置店名)')}")
    else:
        print(json.dumps({k: str(v) for k, v in paths().items()}, ensure_ascii=False, indent=2))
