#!/usr/bin/env python3
"""端到端总控：链接 → 剪辑 → 黑边/水印质检 → 中文副本 → manifest → 批量预发布。

红线（写死在本脚本里，不可配置）：
  - 绝不点击「批量发布」按钮；只填好停在发布前，由使用者本人点
  - 绝不自动勾选商品（goods 恒为空）
  - 不删除任何未发布视频；删除已发布成片只在 verify 子命令里、且需 --confirm

用法：
  python run_flow.py --links "链接1,链接2" --shop 店名
  python run_flow.py --links-file links.txt --shop 店名 --no-publish
  python run_flow.py --status                    # 查看配置
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import config as cfgmod  # noqa: E402

EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U0000FE0F]"
)


def emit(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def python_bin(cfg: dict) -> str:
    return cfg.get("python_bin") or sys.executable


def clean_title(text: str) -> str:
    return re.sub(r"\s+", " ", EMOJI_RE.sub("", text or "")).strip()


def shorten_title(text: str, limit: int) -> tuple[str, bool]:
    """原标题 ≤limit 直接用；超长按标点取语义完整的前半句。"""
    t = clean_title(text)
    if len(t) <= limit:
        return t.strip(" ，,。.、"), False
    parts = [p for p in re.split(r"[，,。.；;！!？?、\s]+", t) if p]
    cur = ""
    for part in parts:
        cand = (cur + part) if cur else part
        if len(cand) <= limit:
            cur = cand
        else:
            break
    if cur and len(cur) >= 8:
        return cur, False
    return t[:limit].rstrip(" ，,。.、"), True


def clean_body(text: str) -> str:
    t = text or ""
    t = re.sub(r"#[^#\[\]\s]{0,40}\[话题\]#", "", t)
    t = re.sub(r"#\S{1,40}(?=\s|$)", "", t)
    t = re.sub(r"@\S+", "", t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()[:1000]


def collect_links(args) -> list[str]:
    if args.links:
        return [x.strip() for x in args.links.replace("\n", ",").split(",") if x.strip()]
    if args.links_file:
        return [l.strip() for l in Path(args.links_file).read_text(encoding="utf-8").splitlines()
                if l.strip() and not l.startswith("#")]
    return []


def run_edit(cfg: dict, links: list[str], video_dir: Path, cookies: str) -> list[dict]:
    """逐条剪辑，避免批量一起跑被环境掐断。"""
    py = python_bin(cfg)
    pipeline = cfg["video_pipeline"]
    results = []
    for i, link in enumerate(links, 1):
        emit({"stage": "edit_start", "index": i, "total": len(links)})
        cmd = [py, "-u", pipeline, link, "--out-dir", str(video_dir)]
        if cookies:
            cmd += ["--cookies", cookies]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        found = False
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("output"):
                results.append(rec)
                found = True
                emit({"stage": "edit_done", "index": i, "output": rec["output"],
                      "title": rec.get("title"), "trimmed": rec.get("trimmed")})
        if not found:
            emit({"stage": "edit_failed", "index": i, "error": (proc.stderr or proc.stdout)[-300:]})
    return results


def quality_check(cfg: dict, results: list[dict]) -> None:
    """黑边 + 水印位置检查，结果只报告不自动改（改动需人工确认）。"""
    checker = HERE / "check_blackbars.py"
    for rec in results:
        out = rec["output"]
        if not checker.exists():
            emit({"stage": "quality_skip", "file": out, "reason": "check_blackbars.py 不存在"})
            continue
        proc = subprocess.run(
            [python_bin(cfg), str(checker), out],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        for line in proc.stdout.splitlines():
            if line.startswith("{"):
                emit({"stage": "quality", **json.loads(line)})


def make_cn_copies(results: list[dict], tmp_dir: Path, cfg: dict) -> list[dict]:
    """复制成中文名，避免平台把 xhs_ 文件名拼进正文。"""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for rec in results:
        title = shorten_title(rec.get("title") or Path(rec["output"]).stem,
                              cfg["settings"]["title_max_len"])[0]
        safe = re.sub(r'[\\/:*?"<>|]', "_", title).strip() or "video"
        dst = tmp_dir / f"{safe}.mp4"
        shutil.copy2(rec["output"], dst)
        out.append({**rec, "cn_file": str(dst)})
    return out


def build_manifest(items: list[dict], cfg: dict, shop_cfg: dict) -> dict:
    videos = []
    for item in items:
        title, truncated = shorten_title(item.get("title") or "", cfg["settings"]["title_max_len"])
        if truncated:
            emit({"stage": "title_truncated", "used": title})
        videos.append({
            "file": item["cn_file"],
            "title": title,
            "text": clean_body(item.get("desc") or ""),
            "goods": [],                       # 红线：绝不自动挂车
            "topics": shop_cfg.get("topics") or [],
        })
    return {"videos": videos}


def main() -> int:
    ap = argparse.ArgumentParser(description="小红书链接 → 逛逛批量预发布（端到端编排）")
    ap.add_argument("--links", help="逗号分隔的链接")
    ap.add_argument("--links-file", type=Path, help="每行一个链接的文件")
    ap.add_argument("--shop", help="店铺名（须在 setup.py 里配置过）")
    ap.add_argument("--no-publish", action="store_true", help="只剪辑+质检+生成 manifest")
    ap.add_argument("--status", action="store_true", help="打印当前配置")
    args = ap.parse_args()

    cfg = cfgmod.load()
    if args.status:
        emit({"stage": "config", "work_dir": cfg["work_dir"], "shops": list((cfg.get("shops") or {}).keys())})
        return 0

    links = collect_links(args)
    if not links:
        emit({"stage": "error", "error": "没有链接：传 --links 或 --links-file"})
        return 2
    if not args.shop:
        emit({"stage": "error", "error": "没指定店铺：传 --shop（先跑 setup.py 配置店铺）"})
        return 2
    shop_cfg = (cfg.get("shops") or {}).get(args.shop)
    if not shop_cfg:
        emit({"stage": "error", "error": f"店铺 {args.shop} 未配置，先跑 setup.py"})
        return 2
    for key in ("video_pipeline", "publish_script"):
        if not cfg.get(key) or not Path(cfg[key]).is_file():
            emit({"stage": "error", "error": f"{key} 未配置或文件不存在，先跑 setup.py"})
            return 2

    video_dir = Path(shop_cfg.get("video_dir") or Path(cfg["work_dir"]) / "videos" / args.shop)
    video_dir.mkdir(parents=True, exist_ok=True)
    base = Path(cfg["work_dir"]) / "shops" / args.shop
    (base / "logs").mkdir(parents=True, exist_ok=True)

    results = run_edit(cfg, links, video_dir, cfg.get("cookies") or "")
    ok = [r for r in results if r.get("output")]
    if not ok:
        emit({"stage": "error", "error": "没有剪辑成功的视频"})
        return 1
    quality_check(cfg, ok)
    emit({"stage": "quality_hint",
          "message": "水印位置尚未自动化：请逐帧抽查四角；中途画面翻转的视频，水印可能从底部跳到顶部"})

    items = make_cn_copies(ok, base / "publish_tmp", cfg)
    manifest = build_manifest(items, cfg, shop_cfg)
    manifest_path = base / f"manifest_{time.strftime('%Y%m%d_%H%M%S')}.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    emit({"stage": "manifest", "file": str(manifest_path), "count": len(manifest["videos"])})

    if args.no_publish:
        emit({"stage": "done", "message": "已生成 manifest，未打开发布器"})
        return 0

    # 红线：只调用子脚本预发布，脚本内部停在发布前；本层绝不点发布按钮
    cmd = [
        python_bin(cfg), "-u", cfg["publish_script"],
        "--manifest", str(manifest_path), "--shop", args.shop,
        "--hold", str(cfg["settings"]["hold_seconds"]),
    ]
    # 可选：把店铺根目录传给发布器（覆盖其默认 ~/xhs-video-to-guangguang/qianniu-work/shops）
    env = os.environ.copy()
    if cfg.get("qnp_shops_root"):
        root = str(Path(cfg["qnp_shops_root"]).expanduser())
        env["QNP_SHOPS_ROOT"] = str(Path(root) / "shops") if Path(root).name != "shops" else root
    emit({"stage": "publish_start", "hint": "脚本会填好所有字段并停在发布前；滑块与点发布由你本人完成"})
    return subprocess.call(cmd, env=env)


if __name__ == "__main__":
    sys.exit(main())
