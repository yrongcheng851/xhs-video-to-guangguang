#!/usr/bin/env python3
"""首次配置向导：引导使用者填写自己的店铺、路径、话题。

    python scripts/setup.py              # 交互式填写
    python scripts/setup.py --show       # 查看当前配置
    python scripts/setup.py --check      # 只做环境自检
    python scripts/setup.py --yes        # 非交互，全用默认值

每个问题都能用命令行参数直接回答，便于无人值守：
    python scripts/setup.py --video-pipeline /path/to/pipeline.py \
        --publish-script /path/to/batch_publish.py --work-dir /path/to/output
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import config as cfgmod  # noqa: E402

LINE = "-" * 64
REQUIRED_MODULES = ("requests", "numpy", "imageio_ffmpeg", "playwright", "PIL")


def check_environment() -> list[str]:
    problems = []
    print("环境自检")
    print(LINE)
    v = sys.version_info
    ok = v >= (3, 9)
    print(f"  Python       {v.major}.{v.minor}.{v.micro}  {'OK' if ok else '需 3.9+'}")
    if not ok:
        problems.append("Python 版本过低")
    for mod in REQUIRED_MODULES:
        try:
            __import__(mod)
            print(f"  {mod:<12} OK")
        except ImportError:
            pip_name = {"PIL": "pillow", "imageio_ffmpeg": "imageio-ffmpeg"}.get(mod, mod)
            print(f"  {mod:<12} 缺失 → pip install {pip_name}")
            problems.append(f"缺少 {mod}")
    try:
        import imageio_ffmpeg
        print(f"  ffmpeg       OK  {imageio_ffmpeg.get_ffmpeg_exe()}")
    except Exception:
        print("  ffmpeg       未找到 → pip install imageio-ffmpeg")
        problems.append("找不到 ffmpeg")
    print(LINE)
    return problems


def ask(question: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        raw = input(f"  {question}{suffix}\n  > ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    return raw or default


def ask_yes(question: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    raw = ask(f"{question} ({hint})", "y" if default else "n").lower()
    return raw in ("y", "yes", "1", "true")


def validate_file(path: str, label: str) -> str | None:
    if not path:
        return f"{label}不能为空"
    p = Path(path).expanduser()
    if not p.is_file():
        return f"找不到文件：{p}"
    return None


def validate_cookies(path: str) -> str | None:
    if not path:
        return None
    p = Path(path).expanduser()
    if not p.is_file():
        return f"找不到文件：{p}"
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")[:200_000]
    except OSError as exc:
        return f"读不了：{exc}"
    if "# Netscape HTTP Cookie File" not in text and "\t" not in text:
        return "不像 Netscape 格式的 cookies.txt"
    return None


def show(cfg: dict) -> None:
    print("当前生效配置")
    print(LINE)
    print(f"  配置文件      {cfg['_path'] if Path(cfg['_path']).exists() else '（未初始化）'}")
    print(f"  工作目录      {cfg['work_dir']}")
    print(f"  剪辑脚本      {cfg['video_pipeline'] or '（未设置）'}")
    print(f"  发布脚本      {cfg['publish_script'] or '（未设置）'}")
    print(f"  Python        {cfg['python_bin'] or '当前解释器'}")
    print(f"  cookies       {cfg['cookies'] or '未设置（登录墙时再补）'}")
    shops = cfg.get("shops") or {}
    print(f"  店铺数        {len(shops)}")
    for name, sc in shops.items():
        print(f"    - {name}: 话题 {sc.get('topics') or '[]'}  目录 {sc.get('video_dir') or '默认'}")
    print(LINE)


def wizard(cfg: dict, args) -> dict | None:
    interactive = sys.stdin.isatty() and not args.yes
    print()
    print("xhs-video-to-guangguang 初始化")
    print("=" * 64)
    if not interactive:
        print("（非交互模式：采用传入参数与默认值）")

    work_dir = args.work_dir or cfg["work_dir"]
    video_pipeline = args.video_pipeline or cfg["video_pipeline"]
    publish_script = args.publish_script or cfg["publish_script"]
    cookies = args.cookies if args.cookies is not None else cfg["cookies"]

    if interactive:
        print("\n[1/5] 基础路径")
        work_dir = ask("工作目录（日志、manifest、临时副本都放这）", work_dir)
        Path(work_dir).expanduser().mkdir(parents=True, exist_ok=True)
        print(f"  ✓ {work_dir}")

        print("\n[2/5] 基础技能位置")
        print("      剪辑脚本来自 video-auto-edit；发布器已内置在本包（含挂品弹窗滚动修复），")
        print("      一般直接回车用内置即可，只有想换成自己的版本时才改。")
        while True:
            video_pipeline = ask("video-auto-edit 的 pipeline.py 路径", video_pipeline)
            problem = validate_file(video_pipeline, "剪辑脚本")
            if problem:
                print(f"  ✗ {problem}")
                continue
            break
        while True:
            publish_script = ask("发布器 batch_publish.py 路径（回车=用内置版）", publish_script)
            problem = validate_file(publish_script, "发布脚本")
            if problem:
                print(f"  ✗ {problem}")
                continue
            break

        print("\n[3/5] cookies（可选）")
        print("      小红书登录墙笔记才需要。用浏览器扩展导出 Netscape 格式 cookies.txt。")
        while True:
            cookies = ask("cookies.txt 路径（留空跳过）", cookies)
            problem = validate_cookies(cookies)
            if problem:
                print(f"  ✗ {problem}")
                continue
            if cookies:
                cookies = str(Path(cookies).expanduser())
            break

        print("\n[4/5] 店铺配置")
        print("      一店一条，话题只用该店固定话题；发布器绝不自动挂车。")
        shops = dict(cfg.get("shops") or {})
        while True:
            name = ask("店铺名（直接回车=完成）", "")
            if not name:
                break
            topics_raw = ask("固定话题（多个用逗号分隔）", ",".join(shops.get(name, {}).get("topics", [])))
            topics = [t.strip() for t in topics_raw.split(",") if t.strip()]
            default_dir = str(Path(cfg["work_dir"]) / "videos" / name)
            video_dir = ask("成片目录", shops.get(name, {}).get("video_dir") or default_dir)
            shops[name] = {"topics": topics, "video_dir": video_dir}
            print(f"  ✓ 已加店铺 {name}")
        cfg["shops"] = shops
    else:
        for label, value in (("剪辑脚本", video_pipeline), ("发布脚本", publish_script)):
            problem = validate_file(value, label)
            if problem:
                print(f"✗ {problem}", file=sys.stderr)
                return None

    cfg.update({
        "work_dir": str(Path(work_dir).expanduser()),
        "video_pipeline": str(Path(video_pipeline).expanduser()) if video_pipeline else "",
        "publish_script": str(Path(publish_script).expanduser()) if publish_script else "",
        "cookies": str(Path(cookies).expanduser()) if cookies else "",
    })
    saved = cfgmod.save(cfg, args.config)
    print(f"\n✓ 配置已写入 {saved}")
    show(cfg)
    print("接下来：把链接丢给我，或运行 python scripts/run_flow.py --links '链接1,链接2' --shop 店名")
    return cfg


def main() -> int:
    ap = argparse.ArgumentParser(description="xhs-video-to-guangguang 初始化 / 查看配置")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--yes", "-y", action="store_true")
    ap.add_argument("--work-dir")
    ap.add_argument("--video-pipeline")
    ap.add_argument("--publish-script")
    ap.add_argument("--cookies")
    ap.add_argument("--config")
    args = ap.parse_args()

    cfg = cfgmod.load(args.config)
    if args.show:
        show(cfg)
        return 0
    problems = check_environment()
    if args.check:
        return 1 if problems else 0
    if problems:
        print("先把上面标问题的依赖装上，再跑本向导。", file=sys.stderr)
        return 1
    return 0 if wizard(cfg, args) else 1


if __name__ == "__main__":
    sys.exit(main())
