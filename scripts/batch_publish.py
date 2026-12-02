#!/usr/bin/env python3
"""光合平台「视频批量发布」半自动：批量上传视频，逐条填标题/正文/智能封面/挂品，停在批量发布前。

用法：
  python batch_publish.py --manifest <json文件>

manifest.json 结构：
  {"videos": [{"file": "...mp4", "title": "...", "text": "...", "goods": ["品牌+产品名"], "topics": ["话题1"]}, ...]}

设计约束：
- 绝不点击「批量发布」按钮；填完所有字段后停在批量发布前，由用户确认后自行点击。
- 表单位于 huodong.taobao.com 的 gg-batch-video iframe 内。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import publish_qianniu as pq  # noqa: E402
from publish_qianniu import (  # noqa: E402
    CredentialStore,
    detect_browser,
    _dismiss_overlays,
    attach_goods,
)

BATCH_URL = "https://creator.guanghe.taobao.com/page/unify/creation-tool/batch-publish"
TITLE_INPUT = "input[placeholder='加个标题让内容更吸引人']"
TEXT_INPUT = "textarea[placeholder*='展开说说'], textarea, [contenteditable='true']"


def find_batch_frame(page):
    for f in page.frames:
        if f.url.startswith("https://huodong.taobao.com") and "batch" in f.url:
            return f
    return None


def expand_batch_iframe(page):
    """撑开批量发布 iframe 让编辑表单可见，同时保留页面滚动能力。

    光合平台给这个 iframe 硬编码了 style="height: 0px"，编辑表单不可见。
    早期版本把 iframe 及往上 6 层祖先全部设成 height:1500px + overflow:visible，
    表单虽然出来了，但整条滚动链被破坏：交付后用户无法下滑到挂品区域。
    现在只撑开 iframe 本身；祖先容器仅在高度确实是 0 时补 min-height，
    且不再强制 overflow:visible —— 把原生滚动能力留给人工挂品。
    """
    for f in page.frames:
        if f.url.startswith("https://huodong.taobao.com") and "batch" in f.url:
            try:
                f.frame_element().evaluate("""el => {
                    // iframe 本身：平台写死 height:0，必须撑开才能看到表单
                    el.style.setProperty('height', '1500px', 'important');
                    el.style.setProperty('min-height', '1500px', 'important');
                    el.style.setProperty('display', 'block', 'important');
                    el.style.setProperty('overflow', 'visible', 'important');
                    // 祖先容器：只在高度被写死为 0 时补 min-height，
                    // 不动 overflow —— 否则整条滚动链失效，挂品时下不了滑
                    let n = el.parentElement;
                    for (let i = 0; i < 5 && n; i++) {
                        if (n.getBoundingClientRect().height < 10) {
                            n.style.setProperty('min-height', '1500px', 'important');
                        }
                        if (getComputedStyle(n).display === 'none') {
                            n.style.setProperty('display', 'block', 'important');
                        }
                        n = n.parentElement;
                    }
                }""")
                diag = f.frame_element().evaluate("""el => {
                    const out = [];
                    let n = el.parentElement;
                    for (let i = 0; i < 5 && n; i++) {
                        const cs = getComputedStyle(n);
                        out.push(cs.overflowY + '/' + Math.round(n.getBoundingClientRect().height));
                        n = n.parentElement;
                    }
                    return out;
                }""")
                print(json.dumps({"stage": "iframe_scroll_diag", "ancestors": diag}, ensure_ascii=False), flush=True)
            except Exception:
                pass
            return f
    return None


def wait_generation_done(bf, max_s=90):
    """挂车后平台会生成智能封面/标题，此期间列表点击会被忽略，等生成结束。"""
    deadline = time.time() + max_s
    while time.time() < deadline:
        try:
            txt = bf.evaluate("() => document.body.innerText || ''")
            busy = any(k in txt for k in ("生成中", "请稍等", "正在生成"))
            if not busy:
                return True
        except Exception:
            return False
        time.sleep(2)
    return False


def set_ai_optimize(bf, enabled=True):
    """设置「AI优化」开关状态（默认开启，用户 2026-11-27 定的规则）。

    注意：AI优化开启时平台会用关联商品自动生成标题/封面，并把「添加商品」
    替换成「去看看」；本流程 auto_goods=false 不挂车，所以开启不影响填表。
    """
    try:
        r = bf.evaluate("""(enabled) => {
            const all = [...document.querySelectorAll('*')];
            const aiNode = all.find(e => e.children.length === 0 && e.textContent.trim() === 'AI优化');
            if (!aiNode) return {ok: false, reason: 'no AI node'};
            let n = aiNode.parentElement;
            for (let i = 0; i < 4 && n; i++) {
                const s = n.querySelector('[role=switch], .next-switch');
                if (s) {
                    const on = s.getAttribute('aria-checked') === 'true' || s.className.includes('next-switch-on');
                    if (on !== enabled) { s.click(); return {ok: true, was_on: on, now_on: enabled}; }
                    return {ok: true, was_on: on, now_on: on};
                }
                n = n.parentElement;
            }
            return {ok: false, reason: 'no switch'};
        }""", enabled)
        print(json.dumps({"stage": "ai_optimize", "ok": r.get("ok"), "enabled": enabled, **r}, ensure_ascii=False))
        return r.get("ok", False)
    except Exception as e:
        print(json.dumps({"stage": "ai_optimize", "ok": False, "error": str(e)}, ensure_ascii=False))
        return False


def set_creator_declaration(bf):
    """勾选创作者声明「内容无需标注」（用户 2026-11-27 定的规则，默认勾选）。"""
    try:
        r = bf.evaluate("""() => {
            const all = [...document.querySelectorAll('*')];
            const node = all.find(e => e.children.length === 0 && e.textContent.trim().includes('内容无需标注'));
            if (!node) return {ok: false, reason: 'no declaration node'};
            // 优先点关联的 radio / label，其次点文本节点本身
            let target = node.closest('label');
            if (!target) {
                let n = node;
                for (let i = 0; i < 5 && n; i++) {
                    const r = n.querySelector('input[type=radio], input[type=checkbox], [role=radio], [role=checkbox]');
                    if (r) { target = r; break; }
                    n = n.parentElement;
                }
            }
            if (!target) target = node.parentElement || node;
            target.click();
            return {ok: true, clicked: target.tagName};
        }""")
        print(json.dumps({"stage": "creator_declaration", **r}, ensure_ascii=False))
        return r.get("ok", False)
    except Exception as e:
        print(json.dumps({"stage": "creator_declaration", "ok": False, "error": str(e)}, ensure_ascii=False))
        return False


def cleanup_filename_in_fields(bf, title):
    """清掉「推荐标题」正文框里平台预填的视频文件名（用户规则：正文绝不带文件名）。

    文件名可能以 xhs_ 或 hs_ 开头（历史清理曾把 x 吃掉变成 hs_），统一用 x?hs_ 识别。
    正文框是 contenteditable/textarea，必须用 Playwright fill('') 走真实输入事件，
    React 受控组件才会真正更新；只改 textContent 会被重渲染覆盖。
    """
    import re as _re
    pat = _re.compile(r"x?hs_[0-9a-f]{8,}_3x4_[^\s]*|\.mp4")
    hits = []

    # 0) 先探测所有含文件名的元素（不修改），下一轮据此精准处理
    try:
        probe = bf.evaluate("""() => {
            const out = [];
            // 探测所有含文件名的元素，跳过左侧视频列表（.batchListWrap 等）
            const all = [...document.querySelectorAll('input, textarea, [contenteditable], div, span, p')];
            for (const e of all) {
                if (e.closest('.batchListWrap, .batchItemWrap, .batchItemTitle')) continue;
                let v = '';
                try { v = e.value || ''; } catch(err) {}
                if (!v) v = e.textContent || '';
                if (!/x?hs_[0-9a-f]{8,}_3x4_/.test(v)) continue;
                if (v.length > 120) continue;  // 排除整页大容器
                const r = e.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;
                out.push({
                    tag: e.tagName,
                    cls: (e.className || '').toString().slice(0, 100),
                    ce: e.getAttribute('contenteditable'),
                    role: e.getAttribute('role'),
                    val: (v || '').slice(0, 60),
                    parentCls: (e.parentElement && e.parentElement.className || '').toString().slice(0, 80)
                });
            }
            return out.slice(0, 12);
        }""")
        print(json.dumps({"stage": "cleanup_probe", "found": probe}, ensure_ascii=False), flush=True)
    except Exception:
        pass

    try:
        inputs = bf.locator("input:not([type=file]), textarea, [contenteditable=true]")
        n = inputs.count()
        for i in range(n):
            el = inputs.nth(i)
            v = ""
            try:
                v = el.input_value(timeout=1000)
            except Exception:
                try:
                    v = el.inner_text(timeout=1000)
                except Exception:
                    continue
            if not v or not pat.search(v):
                continue
            ph = ""
            try:
                ph = el.get_attribute("placeholder") or ""
            except Exception:
                pass
            tag = ""
            try:
                tag = el.evaluate("e => e.tagName")
            except Exception:
                pass
            hits.append({"index": i, "tag": tag, "ph": ph[:40], "old": v[:60]})
            # 正文框一律清空；只有标题框（placeholder 含"标题"）才填真标题
            fill_val = title if (title and tag == "INPUT" and "标题" in ph) else ""
            try:
                el.fill(fill_val, timeout=5000)
            except Exception as e1:
                # contenteditable 有时 fill 失败，退化：全选+删除
                try:
                    el.click(timeout=2000)
                    bf.keyboard.press("ControlOrMeta+A")
                    bf.keyboard.press("Backspace")
                    if fill_val:
                        bf.keyboard.type(fill_val)
                except Exception:
                    pass
            time.sleep(0.3)
            # 回读验证
            try:
                after = el.input_value(timeout=1000)
            except Exception:
                try:
                    after = el.inner_text(timeout=1000)
                except Exception:
                    after = "?"
            hits[-1]["after"] = after[:60]
            hits[-1]["clean_ok"] = not pat.search(after or "")
    except Exception as e:
        hits.append({"error": str(e)[:120]})

    r = {"ok": True, "cleaned": hits}
    print(json.dumps({"stage": "cleanup_filename", **r}, ensure_ascii=False))
    return r


def scroll_all_top(frame):
    """把 frame（外层页面或 iframe）里所有滚动容器归零，避免交付时停在页面底部。"""
    try:
        frame.evaluate("""() => {
            window.scrollTo(0, 0);
            if (document.documentElement) document.documentElement.scrollTop = 0;
            if (document.body) document.body.scrollTop = 0;
            document.querySelectorAll('*').forEach(el => {
                try {
                    if (el.scrollTop > 0) el.scrollTop = 0;
                    if (el.scrollLeft > 0) el.scrollLeft = 0;
                } catch (e) {}
            });
        }""")
    except Exception:
        pass


def install_dialog_scroll_fix(page, bf):
    """给挂品弹窗的商品列表装滚动修复器（供用户手动挂品时用）。

    批量发布 iframe 被撑高到 1500px 后，弹窗内商品列表按 iframe 的 100vh
    计算高度，超出真实屏幕且 overflow:hidden —— 商品列表滚不动、下面的
    商品选不到。这里只定位「商品卡片所在的那一个列表容器」，放开它的滚动。

    严格边界（上一版把弹窗整体压高度、遍历所有后代改样式，裁掉了底部
    「确定」按钮）——本版绝不碰弹窗本体、footer、按钮，
    只改商品列表容器本身，不碰商品数据，不代替用户勾选。
    """
    try:
        real_vh = page.evaluate("() => window.innerHeight")
    except Exception:
        real_vh = 800
    try:
        bf.evaluate("""(vh) => {
            if (window.__xhsggDialogScrollFix) return;
            window.__xhsggDialogScrollFix = true;
            let timer = null;
            const apply = () => {
                // 只处理可见的弹窗；找不到商品卡片就直接返回，一律不动
                const dialogs = [...document.querySelectorAll(
                    '.next-dialog, [role="dialog"], [class*="Dialog"], [class*="dialog"]')]
                    .filter(d => { const r = d.getBoundingClientRect();
                                   return r.width > 100 && r.height > 100; });
                if (!dialogs.length) return;
                const dlg = dialogs[dialogs.length - 1];
                const cards = dlg.querySelectorAll(
                    "div[class*='itemCard'], [class*='goodsCard'], [class*='productCard']");
                if (!cards.length) return;  // 不是挂品弹窗，完全不碰

                // 从第一张商品卡片往上找最近的「内容溢出但被 hidden 锁住」容器
                // 只改这一层，改完立刻 break，不向弹窗/footer 方向扩散
                let el = cards[0].parentElement;
                for (let i = 0; i < 12 && el && el !== dlg; i++) {
                    const cs = getComputedStyle(el);
                    const sh = el.scrollHeight, ch = el.clientHeight;
                    if (sh > ch + 20 && (cs.overflowY === 'hidden' || cs.overflowY === 'clip')) {
                        // 双保险：底部操作区（含确定/取消按钮）绝不碰
                        const tail = (el.innerText || '').slice(-150);
                        if (/确\\s*定|确\\s*认|取\\s*消/.test(tail)) break;
                        el.style.setProperty('overflow-y', 'auto', 'important');
                        el.style.setProperty('max-height',
                            Math.min(ch, vh - 240) + 'px', 'important');
                        el.style.setProperty('-webkit-overflow-scrolling', 'touch', 'important');
                        el.__xhsggFixed = true;
                        break;  // 只修最近这一层
                    }
                    el = el.parentElement;
                }
            };
            const schedule = () => {
                clearTimeout(timer);
                timer = setTimeout(apply, 300);
            };
            new MutationObserver(schedule).observe(document.body,
                {childList: true, subtree: true});
            schedule();
        }""", real_vh)
        print(json.dumps({"stage": "dialog_scroll_fix", "installed": True,
                          "viewport_h": real_vh, "scope": "list_only"}, ensure_ascii=False), flush=True)
    except Exception as e:
        print(json.dumps({"stage": "dialog_scroll_fix", "installed": False,
                          "error": str(e)[:120]}, ensure_ascii=False), flush=True)


def _shot(page, work_dir, name):
    try:
        path = work_dir / f"{name}_{int(time.time())}.png"
        page.screenshot(path=str(path))
        return str(path)
    except Exception:
        return ""


def fill_topics(bf, topics):
    """批量发布 iframe 内填话题（同单条逻辑）。返回成功添加数。"""
    added = 0
    for topic in topics:
        try:
            bf.get_by_text("点击添加话题", exact=False).first.click(timeout=5000)
            time.sleep(2)
            inp = bf.locator("input[placeholder='输入关键词搜索']").first
            inp.fill(topic, timeout=5000)
            time.sleep(1)
            try:
                bf.get_by_text("搜索", exact=True).first.click(timeout=3000)
            except Exception:
                inp.press("Enter")
            time.sleep(2.5)
            card = bf.locator("div[class*='topic-content']").first
            card.click(timeout=5000)
            added += 1
            time.sleep(1)
            try:
                confirm = bf.get_by_text("确认提交", exact=True).first
                if confirm.is_visible(timeout=2000):
                    confirm.click(timeout=5000)
            except Exception:
                pass
            time.sleep(1.5)
            _dismiss_overlays(bf)
        except Exception:
            _dismiss_overlays(bf)
            continue
    _dismiss_overlays(bf)
    return added


def select_smart_cover(bf):
    """选智能封面。平台生成封面是异步的，卡片可能没及时出现，调用方会重试。"""
    try:
        from publish_qianniu import _robust_click
        smart = bf.get_by_text("智能封面", exact=True).first
        if smart.count():
            try:
                smart.scroll_into_view_if_needed(timeout=3000)
            except Exception:
                pass
        if smart.count() and smart.is_visible(timeout=3000):
            _robust_click(smart, timeout=5000)
            time.sleep(3)
        cover_card = bf.locator("div[class*='cover'], div[class*='Cover']", has_text="封面根据视频内容").first
        if cover_card.count() and cover_card.is_visible(timeout=2000):
            if _robust_click(cover_card, timeout=5000):
                _dismiss_overlays(bf)
                return True
        # 兜底：若智能封面弹窗里有「使用」/「应用」按钮，直接点
        for btn_txt in ("使用", "应用", "确定"):
            try:
                b = bf.get_by_text(btn_txt, exact=True).last
                if b.count() and b.is_visible(timeout=1500):
                    if _robust_click(b, timeout=4000):
                        _dismiss_overlays(bf)
                        return True
            except Exception:
                continue
        _dismiss_overlays(bf)
    except Exception:
        pass
    return False


def edit_one(bf, meta):
    """编辑当前视频：标题、正文、智能封面、话题、挂品。返回结果 dict。"""
    res = {"title": False, "text": False, "cover": False, "goods": 0, "topics": 0}

    if meta.get("title"):
        try:
            bf.locator(TITLE_INPUT).first.fill(meta["title"], timeout=10000)
            res["title"] = True
        except Exception:
            pass

    # 正文：原文为空时也要主动清空，覆盖平台在正文框预填的视频文件名
    try:
        if meta.get("text"):
            bf.locator(TEXT_INPUT).first.fill(meta["text"], timeout=10000)
        else:
            bf.locator(TEXT_INPUT).first.fill("", timeout=10000)
        res["text"] = True
    except Exception:
        pass

    # 智能封面：平台生成有延迟，首次没选上就等2秒重试一次
    res["cover"] = select_smart_cover(bf)
    if not res["cover"]:
        time.sleep(2)
        res["cover"] = select_smart_cover(bf)

    # 话题：偶发弹窗未加载，失败重试一次
    if meta.get("topics"):
        res["topics"] = fill_topics(bf, meta["topics"])
        if not res["topics"]:
            time.sleep(2)
            res["topics"] = fill_topics(bf, meta["topics"])

    # 挂品（搜索全选）
    if meta.get("goods"):
        res["goods"], _ = attach_goods(bf, meta["goods"], select_all=True)

    # 清掉平台预填在「推荐标题」等框里的视频文件名（用户规则：正文/标题不带文件名）
    res["cleanup"] = cleanup_filename_in_fields(bf, meta.get("title", ""))
    # 创作者声明：默认勾选「内容无需标注」
    res["declaration"] = set_creator_declaration(bf)

    return res


def batch_publish(manifest: dict, headful: bool = True, hold_s: int = 600, timeout_s: int = 1800) -> int:
    videos = manifest.get("videos", [])
    if not videos:
        print(json.dumps({"ok": False, "error": "manifest 缺少 videos"}, ensure_ascii=False))
        return 3

    store = CredentialStore(pq.SESSION_FILE)
    session = store.load()
    if not session:
        print(json.dumps({"ok": False, "error": "未找到登录态，请先运行 publish_qianniu.py --login"}, ensure_ascii=False))
        return 2

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headful, executable_path=detect_browser(), args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(storage_state=session["storage_state"], viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(BATCH_URL, wait_until="domcontentloaded", timeout=90000)
        time.sleep(5)

        # 关新手引导弹窗 + 隐藏遮罩（否则批量 iframe 不加载）
        for _ in range(6):
            closed = False
            for txt in ("我知道了", "下一步", "知道了", "跳过", "关闭", "立即开始"):
                try:
                    page.get_by_text(txt, exact=False).first.click(timeout=1500)
                    closed = True
                    time.sleep(1)
                    break
                except Exception:
                    continue
            if not closed:
                break
        try:
            page.evaluate("""() => {
                document.querySelectorAll('.guide-mask, .my-guide-arrow, .next-overlay-wrapper.opened .next-modal-mask').forEach(e => {
                    e.style.setProperty('display','none','important');
                    e.style.setProperty('pointer-events','none','important');
                });
            }""")
        except Exception:
            pass
        time.sleep(3)

        bf = find_batch_frame(page)
        if bf is None:
            deadline = time.time() + 60
            while time.time() < deadline and bf is None:
                time.sleep(3)
                bf = find_batch_frame(page)
        if bf is None:
            shot = _shot(page, pq.WORK_DIR, "batch_iframe_missing")
            frames_info = [f.url[:120] for f in page.frames]
            print(json.dumps({"ok": False, "error": "未找到批量发布 iframe", "screenshot": shot, "page_url": page.url, "frames": frames_info}, ensure_ascii=False))
            return 2
        time.sleep(3)

        # 1) 批量上传
        files = [m["file"] for m in videos if m.get("file")]
        if not files:
            print(json.dumps({"ok": False, "error": "没有有效的视频文件"}, ensure_ascii=False))
            return 3
        try:
            bf.locator("input[type='file']").first.set_input_files(files, timeout=120000)
            print(json.dumps({"ok": True, "stage": "upload", "message": f"已上传 {len(files)} 个视频"}, ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({"ok": False, "stage": "upload", "error": f"批量上传失败: {exc}"}, ensure_ascii=False))
            return 2

        # 等转码/列表渲染
        time.sleep(25)

        # 撑开 iframe 高度，点亮编辑表单（页面硬编码 height:0）
        expand_batch_iframe(page)
        time.sleep(2)
        # AI优化：默认开启（用户规则）。不挂车时不影响填表。
        set_ai_optimize(bf, True)
        time.sleep(1)
        # 撑高后「添加商品」等按钮被推到视口外（y≈900 > 视口 900），滚动到表单区
        try:
            page.evaluate("() => window.scrollTo(0, 600)")
            time.sleep(1)
        except Exception:
            pass

        # 2) 逐个编辑
        results = []
        for idx, m in enumerate(videos):
            name = Path(m["file"]).name
            # 切换视频：精确点左侧列表 .batchItemTitle（不用 get_by_text，避免点到右侧预览浮层的同名文本）
            if idx > 0:
                # 挂车后平台会生成智能封面/标题，生成期间列表点击会被忽略
                wait_generation_done(bf)
                switched = False
                for attempt in range(6):
                    try:
                        # Playwright 的 click 在撑高的 iframe 里会落空，必须用 iframe 内 JS 直接点卡片
                        r = bf.evaluate("""(target) => {
                            const els = [...document.querySelectorAll('.batchItemTitle')]
                                .filter(e => e.textContent.includes(target));
                            if (!els.length) return {ok:false, n:0};
                            let n = els[0];
                            for (let i=0; i<3 && n; i++) {
                                if (n.classList.contains('batchItemWrap')) break;
                                n = n.parentElement;
                            }
                            n.click();
                            return {ok:true, n:els.length, cls:n.className};
                        }""", name[:30])
                        time.sleep(4)
                        active = bf.locator(".batchItemWrap-active").first.inner_text(timeout=3000)
                        prefix = name[:20]
                        if prefix in active or (name[:12] in active and "已上传" in active):
                            switched = True
                            break
                    except Exception:
                        pass
                    time.sleep(2)
                print(json.dumps({"stage": "switch", "index": idx, "target": name[:30], "ok": switched}, ensure_ascii=False))
                if not switched:
                    shot = _shot(page, pq.WORK_DIR, "batch_switch_failed")
                    print(json.dumps({"ok": False, "stage": "switch_failed", "index": idx,
                                      "target": name, "screenshot": shot}, ensure_ascii=False))
                    return 2
            # 每条视频的「AI优化」是独立状态，切视频后可能重置；逐条确保开启。
            set_ai_optimize(bf, True)
            time.sleep(1)
            # 每次编辑前把外层页面滚到表单区，确保「添加商品」等按钮进入视口
            try:
                page.evaluate("() => window.scrollTo(0, 600)")
                page.mouse.move(0, 0)  # 移开鼠标，避免视频列表悬停预览浮层挡住编辑区
                time.sleep(1)
            except Exception:
                pass
            r = edit_one(bf, m)
            # 填完读回标题验证是否填在当前条
            try:
                cur = bf.locator(TITLE_INPUT).first.input_value(timeout=3000)
                r["title_verified"] = (cur == m.get("title"))
            except Exception:
                r["title_verified"] = False
            r["file"] = m.get("file")
            results.append(r)
            print(json.dumps({"ok": True, "stage": "edit", "index": idx, "file": m.get("file"), **r}, ensure_ascii=False))
            time.sleep(2)

        # 3) 交付前最终清理：平台把文件名渲染进正文展示区（div.sc-jmfXTE > span），
        #    这是 React 渲染的展示节点，必须在每次切卡填完后、截图前清一次。
        def final_strip_filenames():
            try:
                return bf.evaluate("""() => {
                    const els = [...document.querySelectorAll('div[class*="sc-"] span, div[class*="sc-"]')];
                    const out = [];
                    for (const e of els) {
                        if (e.children.length > 0) continue;
                        const t = e.textContent || '';
                        if (!/x?hs_[0-9a-f]{8,}_3x4_/.test(t)) continue;
                        const clean = t.replace(/x?hs_[0-9a-f]{8,}_3x4_[^\\s]*/g, '').trim();
                        e.textContent = clean;
                        out.push(t.slice(0, 70));
                    }
                    return out;
                }""")
            except Exception:
                return []

        final_strip_filenames()
        # 3) 停在批量发布前：装挂品弹窗滚动修复器，再把滚动容器归零
        #    （修复器必须装在这之后——scroll_all_top 会把列表 scrollTop 归零，
        #     但不会撤销 overflow/max-height 样式，两者不冲突）
        install_dialog_scroll_fix(page, bf)
        scroll_all_top(page)
        scroll_all_top(bf)
        try:
            page.mouse.move(0, 0)
            time.sleep(1)
        except Exception:
            pass
        shot = _shot(page, pq.WORK_DIR, "batch_ready")
        print(json.dumps({
            "ok": True,
            "stage": "ready",
            "mode": "semi-auto",
            "edited": len(results),
            "results": results,
            "screenshot": shot,
            "message": f"已批量填好 {len(results)} 条，停在批量发布前。请确认后自行点击「批量发布」。",
        }, ensure_ascii=False))

        # 保持窗口打开，等用户确认后点批量发布（不自动关闭）
        # hold_s<=0 = 长期驻留，由用户手动关闭浏览器窗口才退出（用户 2026-11-27 定的规则）
        if hold_s > 0:
            try:
                time.sleep(hold_s)
            except KeyboardInterrupt:
                pass
        else:
            print(json.dumps({"stage": "hold", "message": "窗口长期驻留，请手动关闭浏览器窗口以结束脚本。"}, ensure_ascii=False), flush=True)
            try:
                while True:
                    time.sleep(2)
            except KeyboardInterrupt:
                pass
        try:
            context.close()
            browser.close()
        except Exception:
            pass
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="光合平台视频批量发布半自动")
    ap.add_argument("--manifest", type=Path, required=True, help="manifest.json（videos 数组）")
    ap.add_argument("--hold", type=int, default=600, help="填完后保持窗口打开的秒数（默认 600）")
    ap.add_argument("--shop", type=str, help="店铺标识（对应 shops/<name>/，隔离登录态与产物）")
    args = ap.parse_args()

    # 指定店铺后切换全局路径，用该店自己的登录态和截图目录
    if args.shop:
        os.environ["QNP_SHOP"] = args.shop
        pq.WORK_DIR = pq.SHOPS_ROOT / args.shop
        pq.SESSION_FILE = pq.WORK_DIR / "session.enc"

    if not args.manifest.exists():
        print(json.dumps({"ok": False, "error": f"找不到 manifest: {args.manifest}"}, ensure_ascii=False))
        return 3
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    return batch_publish(manifest, headful=True, hold_s=args.hold)


if __name__ == "__main__":
    raise SystemExit(main())
