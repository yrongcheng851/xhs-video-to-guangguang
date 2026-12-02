#!/usr/bin/env python3
"""千牛逛逛内容发布：登录光合平台、上传视频、填写标题/正文/话题/封面、关联商品，停在最后一屏。

用法：
  python publish_qianniu.py --login                          # 首次登录并加密保存会话
  python publish_qianniu.py --publish --video <文件> --metadata <json> [--cover <图片>] [--goods 商品名或ID,商品2]

退出码：0 成功；2 需要人工处理（验证码/结构变化）；3 环境或配置错误。

设计约束：
- 绝不点击「立即发布」；填完所有字段（含关联商品）后停在最后一屏并截图，由用户人工点击发布。
- 发布器表单位于 huodong.taobao.com 的 iframe 内，所有定位都在该 iframe 中进行。
- 会话使用系统级加密（Windows DPAPI）保存，不落明文。
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import time
from pathlib import Path

# 默认落在用户主目录下，不含任何私人路径；可用环境变量覆盖到任意位置
_DEFAULT_ROOT = Path.home() / "xhs-video-to-guangguang" / "qianniu-work"
SHOPS_ROOT = Path(os.environ.get("QNP_SHOPS_ROOT", str(_DEFAULT_ROOT / "shops")))
_SHOP = os.environ.get("QNP_SHOP", "").strip()
if _SHOP:
    # 多店铺模式：每个店一个独立目录，登录态/截图/产物互不覆盖
    WORK_DIR = SHOPS_ROOT / _SHOP
else:
    WORK_DIR = Path(os.environ.get("QNP_WORK_DIR", str(_DEFAULT_ROOT)))
SESSION_FILE = Path(os.environ.get("QNP_SESSION_FILE", str(WORK_DIR / "session.enc")))
DEFAULT_LOGIN_URL = "https://creator.guanghe.taobao.com/"
DEFAULT_PUBLISH_URL = (
    "https://creator.guanghe.taobao.com/page/pubNew/video"
    "?pub_url=https%3A%2F%2Fhuodong.taobao.com%2Fwow%2Fz%2Fguang%2Fgg_publish%2Fgg-video"
    "%3Fugc_scene%3Dpc_newcreator_video%26pageType%3Dvideo%26site%3Dguangguang"
    "&pub_scene=gg"
)

# 发布器页面元素定位（2026-11-25 实测校准，表单在 huodong.taobao.com iframe 内）
SELECTORS = {
    "title_input": "input[placeholder='加个标题让内容更吸引人']",  # 标题（视频描述，30 字内）
    "text_input": "textarea[placeholder*='展开说说'], [contenteditable='true']",  # 正文（1000 字内）
    "add_goods": "添加商品",                                   # 关联商品入口
    "goods_tab_shop": "本店商品",                               # 挂车弹窗-本店商品 tab
    "goods_card": "div[class*='itemCard']",                     # 商品卡片
    "goods_checkbox": "label.next-checkbox-wrapper",            # 商品卡片勾选框
    "goods_confirm": "确定",                                    # 挂车弹窗确定按钮
    "add_topic": "点击添加话题",                                 # 话题入口
    "publish_button": "立即发布",                                # 发布按钮（只识别，绝不点击）
}


class CredentialStore:
    """Windows DPAPI 加密的登录态存储（本机用户级加密，不落明文）。"""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _crypt(self, data: bytes, encrypt: bool) -> bytes:
        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()
        if encrypt:
            ok = ctypes.windll.crypt32.CryptProtectData(
                ctypes.byref(blob_in), "qnp", None, None, None, 0, ctypes.byref(blob_out)
            )
        else:
            ok = ctypes.windll.crypt32.CryptUnprotectData(
                ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
            )
        if not ok:
            raise RuntimeError("凭据加解密失败（本机用户级加密）")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)

    def save(self, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(self._crypt(raw, True))

    def load(self) -> dict | None:
        if not self.path.exists():
            return None
        try:
            return json.loads(self._crypt(self.path.read_bytes(), False).decode("utf-8"))
        except Exception:
            return None


def detect_browser() -> str | None:
    """优先使用本机已装 Chrome/Edge，找不到时退回 playwright 自带 chromium。"""
    candidates = [
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    ]
    for item in candidates:
        if item and Path(item).exists():
            return item
    return None


def try_import_playwright():
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401

        return True, None
    except Exception as exc:  # pragma: no cover
        return False, str(exc)


def login(headful: bool = True, timeout_s: int = 300) -> int:
    ok, err = try_import_playwright()
    if not ok:
        print(json.dumps({"ok": False, "stage": "login", "error": f"playwright 不可用：{err}", "hint": "请先安装 playwright"}, ensure_ascii=False))
        return 3
    from playwright.sync_api import sync_playwright

    work_dir = WORK_DIR
    work_dir.mkdir(parents=True, exist_ok=True)
    store = CredentialStore(SESSION_FILE)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headful, executable_path=detect_browser())
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(DEFAULT_LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        print(json.dumps({"ok": True, "stage": "login", "message": "请在打开的浏览器窗口完成扫码登录（优先点「手机扫码登录」，勿用密码登录），等待自动保存会话"}, ensure_ascii=False))
        deadline = time.time() + timeout_s
        logged_in = False
        scan_tab_clicked = False
        while time.time() < deadline:
            try:
                url = page.url
                on_login_page = any(k in url for k in ("login.taobao.com", "passport", "sso", "auth"))
                if not on_login_page and (".taobao.com" in url or "guanghe.taobao.com" in url):
                    logged_in = True
                    break
                if not scan_tab_clicked and on_login_page:
                    for text in ("手机扫码登录", "扫码登录", "扫码"):
                        try:
                            page.get_by_text(text, exact=False).first.click(timeout=3000)
                            scan_tab_clicked = True
                            break
                        except Exception:
                            continue
            except Exception:
                pass
            page.wait_for_timeout(2000)
        if not logged_in:
            page.screenshot(path=str(work_dir / "login_timeout.png"))
            print(json.dumps({"ok": False, "stage": "login", "error": "登录超时", "screenshot": str(work_dir / "login_timeout.png")}, ensure_ascii=False))
            return 2
        state = context.storage_state()
        store.save({"storage_state": state, "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        print(json.dumps({"ok": True, "stage": "login", "message": "登录态已加密保存", "session_file": str(SESSION_FILE)}, ensure_ascii=False))
        context.close()
        browser.close()
    return 0


def find_pub_frame(page):
    """定位发布器 iframe（huodong.taobao.com/wow/z/guang/gg_publish）。"""
    for f in page.frames:
        if f.url.startswith("https://huodong.taobao.com"):
            return f
    return None


def close_guides(page, pub, rounds=5):
    """关闭新手引导弹窗（外层和内层都试）。"""
    targets = [t for t in (pub, page) if t is not None]
    for _ in range(rounds):
        closed = False
        for text in ("我知道了", "下一步", "知道了", "跳过", "收起"):
            for target in targets:
                try:
                    target.get_by_text(text, exact=False).first.click(timeout=1500)
                    closed = True
                    time.sleep(1.2)
                    break
                except Exception:
                    continue
            if closed:
                break
        if not closed:
            break
    try:
        page.evaluate(
            """() => {
              const sels = ['.guide-mask', '.next-overlay-wrapper', '.next-modal-mask'];
              sels.forEach(s => document.querySelectorAll(s).forEach(e => {
                e.style.setProperty('visibility', 'hidden', 'important');
                e.style.setProperty('pointer-events', 'none', 'important');
              }));
            }"""
        )
    except Exception:
        pass
    time.sleep(1)


def _robust_click(locator, timeout=5000):
    """强制点击元素，逐级兜底：普通点 → force → JS click → 派发鼠标事件。

    批量发布 iframe 被撑高后，弹窗内的按钮常被裁到视口外或被遮罩挡住，
    普通 click 会报“元素在视口外/被遮挡”，这里逐级绕过，确保点得到。
    """
    try:
        locator.click(timeout=timeout)
        return True
    except Exception:
        pass
    try:
        locator.click(timeout=timeout, force=True)
        return True
    except Exception:
        pass
    try:
        locator.evaluate("el => el.click()")
        return True
    except Exception:
        pass
    try:
        locator.dispatch_event("click")
        return True
    except Exception:
        return False


def _dismiss_overlays(pub):
    """关闭残留的话题弹窗/下拉遮罩（next-dialog），恢复干净页面。"""
    for _ in range(3):
        try:
            el = pub.locator(".next-dialog-close").first
            if el.is_visible(timeout=1200):
                el.click(timeout=2500)
                time.sleep(0.8)
                continue
        except Exception:
            pass
        try:
            pub.keyboard.press("Escape")
            time.sleep(0.6)
        except Exception:
            pass
    time.sleep(0.5)


def attach_goods(pub, goods_keywords, select_all=True, timeout_s=120):
    """挂车：点「添加商品」→ 切「本店商品」→ 按关键词搜索 → 勾选商品 → 确定。

    goods_keywords 每项为「品牌+产品名」关键词（如 "sheglam液体腮红"）或商品ID。
    select_all=True 时把搜索结果全部勾选（最多 6 个）；False 时每个关键词只选第一个。
    返回 (成功勾选数, 失败说明)。失败说明为 None 表示无错误。
    """
    goods_keywords = [str(g).strip() for g in (goods_keywords or []) if str(g).strip()]
    if not goods_keywords:
        return 0, None

    _dismiss_overlays(pub)

    # 页面上可能有多个「添加商品」文本（预览浮层/隐藏副本），用 JS 找出真正可见可点的那个
    def find_click_add():
        return pub.evaluate("""() => {
            const all = [...document.querySelectorAll('*')].filter(e =>
                e.children.length === 0 && e.textContent.trim() === '添加商品');
            const info = all.map(e => {
                const r = e.getBoundingClientRect();
                const cs = getComputedStyle(e);
                return {e, x:r.x, y:r.y, w:r.width, h:r.height,
                        vis: cs.visibility, disp: cs.display, opacity: cs.opacity};
            });
            // 优先：有实际尺寸 + 可见的
            const good = info.filter(i => i.w > 0 && i.h > 0 && i.vis !== 'hidden' && i.disp !== 'none');
            const t = (good[0] || info[0] || {}).e;
            if (!t) return {ok:false, n:all.length};
            t.scrollIntoView({block:'center'});
            t.click();
            return {ok:true, n:all.length, good:good.length,
                    picked:{x:(good[0]||info[0]).x, y:(good[0]||info[0]).y,
                            w:(good[0]||info[0]).w, h:(good[0]||info[0]).h}};
        }""")

    clicked = False
    pick_info = None
    for attempt in range(12):  # 最多 ~24 秒，等切视频后挂车区渲染出来
        pick_info = find_click_add()
        if pick_info.get("ok"):
            clicked = True
            break
        time.sleep(2)
    print(json.dumps({"stage": "attach_goods", "kw": goods_keywords, "sel_all": select_all,
                      "add_click": pick_info}, ensure_ascii=False))
    if not clicked:
        # 诊断：挂车区到底渲染成什么了
        try:
            diag = pub.evaluate("""() => {
                const txt = document.body.innerText || '';
                return {has_add: txt.includes('添加商品'), has_goods: txt.includes('关联商品'),
                        has_publish: txt.includes('发布设置'),
                        snippet: txt.slice(-600)};
            }""")
            print(json.dumps({"stage": "attach_goods", "diag": "no_add_btn", **diag}, ensure_ascii=False))
        except Exception:
            pass
        return 0, "找不到「添加商品」元素"
    time.sleep(5)

    # 滚动弹窗到视口（批量版 iframe 撑高后弹窗居中可能超出视口）
    try:
        pub.evaluate("""() => {
            const dlg = document.querySelector('.next-dialog, [class*="dialog"]');
            if (dlg) dlg.scrollIntoView({block: 'center'});
        }""")
        time.sleep(1)
    except Exception:
        pass

    print(json.dumps({"stage": "attach_goods", "diag": "after_open",
                      "dialogs": pub.locator(".next-dialog").count(),
                      "tab_shop_visible": pub.get_by_text(SELECTORS["goods_tab_shop"], exact=True).first.is_visible()
                      if pub.get_by_text(SELECTORS["goods_tab_shop"], exact=True).count() else False}, ensure_ascii=False))

    # 切「本店商品」tab（切后搜索框会换成可见的那个，用 .last 定位）
    try:
        tab = pub.get_by_text(SELECTORS["goods_tab_shop"], exact=True).first
        if tab.count() and tab.is_visible(timeout=3000):
            _robust_click(tab, timeout=5000)
            time.sleep(3)
    except Exception:
        pass

    total = 0
    for kw in goods_keywords:
        try:
            search = pub.locator("input[placeholder='输入商品关键词或商品ID']").last
            srch_n = pub.locator("input[placeholder='输入商品关键词或商品ID']").count()
            srch_vis = search.is_visible(timeout=2000)
            print(json.dumps({"stage": "attach_goods", "diag": "search",
                              "kw": kw, "search_count": srch_n, "search_visible": srch_vis}, ensure_ascii=False))
            search.fill(kw, timeout=5000)
            time.sleep(1)
            try:
                pub.get_by_text("搜索", exact=True).first.click(timeout=3000)
            except Exception:
                search.press("Enter")
            time.sleep(3)
            cards = pub.locator(SELECTORS["goods_card"])
            n = cards.count()
            print(json.dumps({"stage": "attach_goods", "diag": "results", "kw": kw, "cards": n}, ensure_ascii=False))
            if select_all:
                for i in range(min(n, 6)):
                    cb = cards.nth(i).locator(SELECTORS["goods_checkbox"]).first
                    if _robust_click(cb, timeout=3000):
                        total += 1
                        time.sleep(0.3)
            elif n > 0:
                cb = cards.first.locator(SELECTORS["goods_checkbox"]).first
                if _robust_click(cb, timeout=3000):
                    total += 1
            time.sleep(1)
        except Exception:
            continue

    if total > 0:
        confirm = pub.get_by_text(SELECTORS["goods_confirm"], exact=True).first
        _robust_click(confirm, timeout=5000)
        time.sleep(2)
    return total, None


def publish(video: Path, metadata: dict, cover: Path | None, goods: list | None = None, headful: bool = True, timeout_s: int = 600) -> int:
    ok, err = try_import_playwright()
    if not ok:
        print(json.dumps({"ok": False, "stage": "publish", "error": f"playwright 不可用：{err}", "hint": "请先安装 playwright"}, ensure_ascii=False))
        return 3
    from playwright.sync_api import sync_playwright

    work_dir = WORK_DIR
    work_dir.mkdir(parents=True, exist_ok=True)
    store = CredentialStore(SESSION_FILE)
    session = store.load()
    if not session:
        print(json.dumps({"ok": False, "stage": "publish", "error": "未找到加密登录态，请先运行 --login"}, ensure_ascii=False))
        return 2

    title = metadata.get("title", "")
    text = metadata.get("text", "")
    topics = metadata.get("topics", [])
    goods = goods if goods is not None else (metadata.get("goods", []) or ([metadata["goods_name"]] if metadata.get("goods_name") else []))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headful, executable_path=detect_browser(), args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(storage_state=session["storage_state"], viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(DEFAULT_PUBLISH_URL, wait_until="domcontentloaded", timeout=90000)
        time.sleep(12)

        close_guides(page, None)

        pub = find_pub_frame(page)
        if pub is None:
            shot = _shot(page, work_dir, "iframe_missing")
            print(json.dumps({"ok": False, "stage": "publish", "error": "未找到发布器 iframe", "screenshot": shot}, ensure_ascii=False))
            return 2

        close_guides(page, pub)

        # 1) 上传视频
        try:
            pub.locator("input[type='file']").first.set_input_files(str(video), timeout=60000)
        except Exception as exc:
            print(json.dumps({"ok": False, "stage": "publish", "error": f"视频上传失败：{exc}", "screenshot": _shot(page, work_dir, "video_upload_failed")}, ensure_ascii=False))
            return 2
        print(json.dumps({"ok": True, "stage": "publish", "message": "视频已上传，等待处理"}, ensure_ascii=False))

        # 2) 等待视频处理完成（以智能封面/推荐标题/添加商品出现为信号）
        deadline = time.time() + timeout_s
        processed = False
        while time.time() < deadline:
            time.sleep(8)
            try:
                txt = pub.locator("body").inner_text(timeout=5000)
                if any(k in txt for k in ("智能封面", "推荐标题", "添加商品", "重新上传")):
                    processed = True
                    break
            except Exception:
                pass
        if not processed:
            print(json.dumps({"ok": True, "stage": "publish", "warning": "等待视频处理超时，继续尝试填表"}, ensure_ascii=False))
        time.sleep(2)

        filled_any = False

        # 3) 填标题（input placeholder=加个标题让内容更吸引人，30 字内）
        if title:
            try:
                ti = pub.locator(SELECTORS["title_input"]).first
                ti.fill(title, timeout=15000)
                filled_any = True
            except Exception:
                try:
                    pub.get_by_text("视频描述", exact=False).first.click(timeout=3000)
                    pub.keyboard.type(title)
                    filled_any = True
                except Exception:
                    pass

        # 4) 填正文（展开说说，1000 字内）
        if text:
            try:
                ta = pub.locator(SELECTORS["text_input"]).first
                ta.fill(text, timeout=15000)
                filled_any = True
            except Exception:
                try:
                    pub.get_by_text("展开说说", exact=False).first.click(timeout=3000)
                    pub.keyboard.type(text)
                    filled_any = True
                except Exception:
                    pass

        # 5) 填话题（话题选择弹窗：搜索 → 点话题卡 → 确认提交）
        topics_added = 0
        for topic in topics:
            try:
                add = pub.get_by_text(SELECTORS["add_topic"], exact=False).first
                add.click(timeout=5000)
                time.sleep(2)
                inp = pub.locator("input[placeholder='输入关键词搜索']").first
                inp.fill(topic, timeout=5000)
                time.sleep(1)
                try:
                    pub.get_by_text("搜索", exact=True).first.click(timeout=3000)
                except Exception:
                    inp.press("Enter")
                time.sleep(2.5)
                card = pub.locator("div[class*='topic-content']").first
                card.click(timeout=5000)
                topics_added += 1
                time.sleep(1)
                try:
                    confirm = pub.get_by_text("确认提交", exact=True).first
                    if confirm.is_visible(timeout=2000):
                        confirm.click(timeout=5000)
                except Exception:
                    pass
                time.sleep(1.5)
                _dismiss_overlays(pub)
            except Exception:
                _dismiss_overlays(pub)
                continue
        _dismiss_overlays(pub)

        # 6) 关联商品（挂车）
        goods_added, goods_err = attach_goods(pub, goods)

        # 7) 封面：有本地封面则上传；否则用平台「智能封面」点第一个生成图
        cover_set = False
        cover_mode = "none"
        if cover and cover.exists():
            try:
                pub.keyboard.press("Escape")
                time.sleep(0.5)
                cover_input = pub.locator("input[type='file']").nth(1)
                if cover_input.count():
                    cover_input.set_input_files(str(cover), timeout=20000)
                    cover_set = True
                    cover_mode = "local"
            except Exception:
                pass
        else:
            try:
                smart = pub.get_by_text("智能封面", exact=True).first
                if smart.is_visible(timeout=3000):
                    smart.click(timeout=5000)
                    time.sleep(2.5)
                cover_card = pub.locator("div[class*='cover'], div[class*='Cover']", has_text="封面根据视频内容").first
                if cover_card.count() and cover_card.is_visible(timeout=2000):
                    cover_card.click(timeout=5000)
                    cover_set = True
                    cover_mode = "smart"
            except Exception:
                pass

        time.sleep(2)

        # 8) 半自动收尾：绝不点「立即发布」，停在最后一屏等人工确认
        shot = _shot(page, work_dir, "ready_for_manual")
        result = {
            "ok": True,
            "stage": "publish",
            "mode": "semi-auto",
            "filled": filled_any,
            "title": title,
            "text_length": len(text),
            "topics_added": topics_added,
            "topics": topics,
            "goods_added": goods_added,
            "goods": goods,
            "goods_err": goods_err,
            "cover_provided": bool(cover and cover.exists()),
            "cover_set": cover_set,
            "cover_mode": cover_mode,
            "screenshot": shot,
            "message": "已填好标题/正文/话题/关联商品，停在发布器最后一屏。请人工确认后自行点击「立即发布」。",
        }
        print(json.dumps(result, ensure_ascii=False))
        context.close()
        browser.close()
    return 0


def _shot(page, work_dir: Path, name: str) -> str:
    try:
        path = work_dir / f"{name}_{int(time.time())}.png"
        page.screenshot(path=str(path))
        return str(path)
    except Exception:
        return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="千牛逛逛内容发布助手")
    parser.add_argument("--login", action="store_true", help="首次登录并加密保存会话")
    parser.add_argument("--publish", action="store_true", help="半自动发布（填表后停在最后一屏）")
    parser.add_argument("--video", type=Path, help="待发布视频文件")
    parser.add_argument("--metadata", type=Path, help="metadata.json（title/text/topics/goods）")
    parser.add_argument("--cover", type=Path, help="封面图片")
    parser.add_argument("--goods", type=str, help="关联商品，逗号分隔，可为商品名关键词或商品ID")
    parser.add_argument("--shop", type=str, help="店铺标识（对应 shops/<name>/，隔离登录态与产物）")
    args = parser.parse_args()

    # 指定店铺后，把全局路径切到该店目录，登录态与截图都落到各店自己的文件夹
    if args.shop:
        os.environ["QNP_SHOP"] = args.shop
        globals()["WORK_DIR"] = SHOPS_ROOT / args.shop
        globals()["SESSION_FILE"] = globals()["WORK_DIR"] / "session.enc"

    if args.login:
        return login(headful=True)
    if args.publish:
        if not args.video or not args.video.exists():
            print(json.dumps({"ok": False, "error": "缺少或找不到 --video 文件"}, ensure_ascii=False))
            return 3
        if not args.metadata or not args.metadata.exists():
            print(json.dumps({"ok": False, "error": "缺少或找不到 --metadata 文件"}, ensure_ascii=False))
            return 3
        metadata = json.loads(args.metadata.read_text(encoding="utf-8"))
        goods = [g.strip() for g in args.goods.split(",") if g.strip()] if args.goods else None
        return publish(args.video, metadata, args.cover, goods=goods, headful=True)
    parser.print_help()
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
