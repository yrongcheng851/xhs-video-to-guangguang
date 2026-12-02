---
name: xhs-video-to-guangguang
display_name: 小红书视频搬运至淘宝逛逛
display_name_en: XHS Video to Taobao Guangguang
description: 小红书视频搬运至淘宝逛逛。把小红书/抖音分享链接批量整理成淘宝逛逛可发的 3:4 竖屏成片，并半自动预发布到千牛光合平台。接收链接后自动完成逐条剪辑（去片尾卡、等比裁剪、保留原声）、黑边与水印位置质检、中文名副本、生成 manifest、批量填好标题正文话题封面并停在发布前。This skill should be used when the user provides 小红书/抖音 links and asks to 剪辑、去水印、转 3:4、发逛逛、批量发布、或做成逛逛素材，especially for e-commerce shops publishing short videos to Taobao Guangguang.
description_zh: 小红书视频搬运至淘宝逛逛。把小红书/抖音分享链接批量整理成淘宝逛逛可发的 3:4 竖屏成片，并半自动预发布到千牛光合平台；自动完成剪辑、黑边与水印质检、中文名副本、生成 manifest、填好标题正文话题封面，并停在发布前等待人工确认。
description_en: Turn Xiaohongshu or Douyin share links into 3:4 vertical videos ready for Taobao Guangguang. The workflow handles editing, black-bar and watermark checks, Chinese filenames, manifests, draft filling, and stops right before publishing for manual confirmation.
agent_created: true
version: 1.2.1
---

# 小红书链接 → 淘宝逛逛批量预发布

端到端编排层：把「链接 → 成片 → 预发布」串成一条流水线，沉淀多店运营里踩过的坑。剪辑与发布由两个基础技能承担，本技能负责编排、质检和红线把关。

## 何时使用

- 用户粘来一条或多条小红书 / 抖音分享文本、短链，要做逛逛素材。
- 用户说「剪完发逛逛」「批量发布」「做成 3:4 竖屏」。
- 用户要求查黑边、去水印、核对发布结果。

## 前置条件

只有剪辑技能需另行安装（路径在 `setup.py` 里配置），发布器已内置：

- `video-auto-edit`：下载 + 去片尾卡 + 转 3:4。`pipeline.py` 输出 JSON 行，含 `output/title/desc`。
- 发布器（已内置于 `scripts/`）：千牛光合平台半自动填表。`batch_publish.py` 负责上传、关 AI 优化、切卡、填字段、智能封面、给挂品弹窗装滚动修复器，**停在发布前**。无需另装 `qianniu-publish`，配置里 `publish_script` 默认指向包内这份。

首次使用运行配置向导，把个人路径和店铺信息填进去（本技能不含任何预设店铺/账号/路径）：

```bash
python scripts/setup.py
```

向导会问：工作目录、两个基础脚本路径、可选 cookies、以及每个店铺的固定话题与成片目录。也可用 `--show` / `--check` / `--yes` 或命令行参数无交互运行。

## 完整流程（用户说「按这套走」时，一路做到发布前，不必逐步追问）

1. **逐条剪辑**：调用 `video-auto-edit/pipeline.py`，一次一条（批量并行易被环境掐断）。默认 3:4 中心裁剪 1080×1440、去片尾水印卡、保留原声、moov 前置。`run_flow.py` 已按此实现。
2. **查黑边**：对每条成片跑 `scripts/check_blackbars.py`（ffmpeg 抽帧 + numpy 扫四周连续暗行列，阈值 14、最小 8px、中心亮度>25 防误判暗场景）。发现黑边**先报告用户**，不擅自改。源素材自带黑边时，测左右连续暗列宽度 L/R，按 `crop=W-L-R:H:L:0 → scale=1080:-2 → 中心 crop=1080:1440` 重做。
3. **查水印位置**：逐帧扫一遍——部分视频中途画面翻转，水印会从底部跳到顶部，**不要默认只裁一个角**。发现平台/作者水印时，按水印出现的时间段分段裁掉，再等比放大回 1080×1440，音频 copy。裁完抽帧复核四角干净。目前 `run_flow.py` 只自动查黑边并输出 `quality_hint`，水印这一项仍需人工抽帧抽查，别漏。
4. **中文名副本**：成片复制成中文名放 `shops/<店名>/publish_tmp/`。坑：平台会把上传文件名拼进正文展示区，JS 改不动，只有让文件名本身是中文才根治。
5. **生成 manifest**：`标题` 取小红书原标题（≤20 字直接用，超长按标点取语义完整前半句，不硬切）；`正文` 取原文、剔除 `#话题[话题]#` 与 `@提及`，原文为空就留空、不套模板；`话题` 只用该店固定话题；`goods` 恒为空、不挂车。
6. **批量预发布**：调用内置 `scripts/batch_publish.py --manifest <manifest路径> --shop <店名> --hold 0`，脚本自动上传、逐条关 AI 优化、等生成、切卡、填标题正文、选智能封面、给挂品弹窗装滚动修复器、滚动容器归零，停在批量发布前。**绝不点击发布按钮**。
7. **交付前核对**：日志里每条应为 `cover:true, topics:1`。`cover:false` 时先看截图确认平台是否已默认选中封面（可能是误报）；话题漏填则重试一次。交付时给出截图路径和待确认项。
8. **人工收尾**：滑块验证、点「批量发布」、挂车商品，全部由使用者本人完成。发布完停掉驻留进程。
9. **发布后核查 + 删视频**（用户要求时）：只读查「内容管理→作品管理」核对发布状态与公域审核结果；公域审核不通过的先留着别删、告知可申诉，不擅自提交；确认发布成功的成片按 manifest 清单核对后删除释放空间（用 PowerShell .NET `[IO.File]::Delete()`，别用 os.remove）。

## 红线（不可配置、不可覆盖）

- 自动化止步于预发布；发布按钮、滑块、挂车一律人工。
- 不自动勾选商品，`goods` 永远是空数组。
- 只删已发布成功的成片；未发布的、审核没过的一律不动。
- 不在对话里回显密码、Token、Cookie；登录态只加密存本地。
- 长视频（≥200s）逐条跑、用 ultrafast；不要用关闭沙箱的方式跑 ffmpeg。

## 脚本用法

```bash
# 配置
python scripts/setup.py                 # 交互向导
python scripts/setup.py --show          # 看配置
python scripts/setup.py --check         # 环境自检

# 端到端
python scripts/run_flow.py --links "链接1,链接2" --shop 店名
python scripts/run_flow.py --links-file links.txt --shop 店名 --no-publish   # 只剪+质检

# 单查黑边
python scripts/check_blackbars.py video1.mp4 video2.mp4
```

所有脚本输出 JSON 行，便于解析。

## 详细参考

- `references/workflow.md`：每步的原理、参数、踩坑细节。
- `references/troubleshooting.md`：登录态过期、封面误报、沙箱删除等故障处理。

## 与其他技能的关系

本技能是编排层，不重复实现剪辑和发布：
- 剪辑能力来自 `video-auto-edit`
- 发布能力已内置在 `scripts/`（源自 `qianniu-publish`，含挂品弹窗滚动修复）
- 本技能的价值是把两者串成一条线，并把黑边/水印/封面误报/删视频等经验固化下来
