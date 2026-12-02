# 小红书视频搬运至淘宝逛逛

把小红书 / 抖音分享链接，一条龙整理成淘宝逛逛能发的 3:4 竖屏成片，并半自动预发布到千牛光合平台。

- **逐条剪辑**：去片尾水印卡、等比裁剪 1080×1440 不变形、保留原声、moov 前置
- **质检**：逐帧查黑边与水印位置（含水印中途翻转的情况），发现问题先报告
- **半自动预发布**：批量上传、填标题正文话题、选智能封面，**停在发布前**
- **红线**：绝不自动点发布、绝不自动挂车；滑块、发布、商品确认由使用者本人完成

这是一个 WorkBuddy Skill（编排层），也是普通 Python 命令行工具。剪辑复用 `video-auto-edit`，发布器已内置在本仓库，本仓库负责把它们串起来并固化多店运营的踩坑经验。

## 工作流程

```
小红书/抖音链接
    ↓ 逐条剪辑（video-auto-edit）
3:4 成片
    ↓ 黑边检测 + 水印位置逐帧扫描
质检报告（有问题先告诉你）
    ↓ 中文名副本 + 生成 manifest
待发布清单
    ↓ 批量预发布（内置发布器）
发布器填好、停在发布前
    ↓ 你本人拖滑块 + 点发布
已发布
    ↓ 核查审核结果 → 删除成片释放空间
```

## 前置依赖

| 依赖 | 用途 | 获取 |
|---|---|---|
| Python 3.9+ | 运行脚本 | python.org |
| `video-auto-edit` | 下载、去片尾卡、转 3:4 | 本作者另一个仓库 |
| 发布器 | 千牛光合平台半自动填表、挂品弹窗滚动修复 | **已内置**在 `scripts/publisher/`，无需另装 |
| pip 包 | requests, numpy, imageio-ffmpeg, playwright, pillow | `pip install -r requirements.txt` |

不需要系统 ffmpeg（`imageio-ffmpeg` 自带）。

## 快速开始

```bash
git clone <本仓库地址>
cd xhs-video-to-guangguang
python -m venv .venv
# Windows: .venv\Scripts\pip install -r requirements.txt
.venv/bin/pip install -r requirements.txt

# 首次配置：向导会引导你填自己的店铺、路径、话题；本仓库不含任何预设店铺/账号
.venv/bin/python scripts/setup.py

# 干活
.venv/bin/python scripts/run_flow.py --links "https://xhslink.cn/o/xxxx" --shop 你的店铺名
```

Windows 把 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`。

`setup.py` 也可以无交互运行，每项都能用命令行参数指定：

```bash
python scripts/setup.py --video-pipeline /path/to/video-auto-edit/scripts/pipeline.py \
    --work-dir /path/to/output --yes
# 发布器用包内内置的，--publish-script 可不传
```

## 作为 WorkBuddy Skill 使用

把本目录放到 `~/.workbuddy/skills/xhs-video-to-guangguang/`，然后对 WorkBuddy 说：

> 把这几条链接剪成逛逛视频，查一下黑边和水印，然后批量发

或者直接甩链接 + 说「按这套走」，它会跑完整流程并停在发布前。

## 命令速查

```bash
python scripts/setup.py --show                  # 查看配置
python scripts/setup.py --check                 # 环境自检
python scripts/run_flow.py --links "链接1,链接2" --shop 店名
python scripts/run_flow.py --links-file links.txt --shop 店名 --no-publish   # 只剪辑质检
python scripts/check_blackbars.py video.mp4     # 单查黑边
```

## 安全说明

- 不含任何账号、密码、Cookie、逛逛号、真实店铺名——全部由使用者通过 `setup.py` 自己填写。
- 登录态由基础技能加密保存在本机，不进本仓库，不回显。
- 发布动作永远由人完成；脚本只做到填好表单。
- 删除视频只删已发布成功的，且需要使用者确认。

## 目录结构

```
xhs-video-to-guangguang/
├── SKILL.md                    # WorkBuddy 技能说明
├── scripts/
│   ├── setup.py                # 配置向导
│   ├── config.py               # 配置读写
│   ├── run_flow.py             # 端到端总控
│   ├── check_blackbars.py      # 黑边检测
│   └── publisher/              # 内置发布器（无需另装 qianniu-publish）
│       ├── batch_publish.py    # 批量填表、停在发布前
│       ├── publish_qianniu.py  # 登录态 / 上传 / 封面
│       └── shop_config.py      # 店铺话题配置
├── references/
│   ├── workflow.md             # 流程详解与踩坑
│   └── troubleshooting.md      # 故障处理
└── README.md
```

## License

MIT — 见 LICENSE。
