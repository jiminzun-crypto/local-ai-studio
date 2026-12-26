# Local AI Studio · 本地 AI 影像工作室

在 Codex 里用中文讨论创意、安排分镜、制作图片与视频，并按镜头保留每一次修改。图片由本机 Qwen Image 2.1 处理，视频由 MiniMax H3 生成，FFmpeg 负责后期和检查。

> **适用环境**　Windows · Python 3.12 · Codex
>
> 可以先用 [离线分镜示例](examples/README.md) 了解工作流程。实际生成需要另外部署两个专用的 ComfyUI 环境。仓库不包含模型权重、运行环境、个人作品或账号凭据。

## 从一句话开始

安装技能后，在创作项目的 Codex 会话里输入这样的需求。

> 用 $local-ai-studio 和我设计一支 15 秒的海港短片。主角是一座多年没有亮过的灯塔。先给我两个不同的结尾，等方向定下来再拍。关键画面让我确认，其余镜头你先审。

| 阶段 | 工作室做什么 |
| --- | --- |
| 构思与分镜 | 把故事拆成镜头，记录画幅、时长、角色设定、依赖关系和风险 |
| 设计静帧 | 从文字出图，用多图参考固定外观，或只修改指定区域 |
| 试拍与续镜 | 先验证最难的动作，以首尾帧、引导帧或上一镜的真实尾帧接续 |
| 审片 | 检查解码和音画，查看关键帧、剪辑接缝和本地审片页 |
| 局部返工 | 先看改动范围，再做候选版本，选择后复查相邻镜头 |

每个作品独立存放在创作项目的 `影像作品/作品名/` 下。你可以选 `auto` 自主试拍、`director` 关键节点确认，或 `step` 逐项审核。仅讨论时不启动生成。

## 对照示范与试拍

已有角色图和动作示范时，工作室会先检查视频时长，再按画面参考的方式交给 H3。试拍结束就能用 `compare` 并排查看模型收到的示范和试拍，也可以比较两个候选。审片页支持同步慢放、逐帧标记和复制记录。实际接触帧由看片者标注，工作室计算次数和时机偏差。见 [动作参考示例和审片操作](skills/local-ai-studio/references/directing.md)。

## 快速开始

下载整个仓库并解压，保留目录结构。在包含本文件的目录打开 PowerShell，确认正在使用 Python 3.12。以下命令只安装工作室工具和用户级技能。

~~~powershell
python --version
python -m pip install -r requirements.txt
python -B -X utf8 install_skill.py
~~~

安装脚本将技能复制到当前用户的 `.codex/skills/local-ai-studio`，记录仓库位置。已有同名技能时会停止并保留原文件。请保留仓库。如果移动了它，可将环境变量 `LOCAL_AI_STUDIO_ROOT` 指向新的仓库根目录。

新开 Codex 会话，使用 `$local-ai-studio`。也可以直接执行下面的只读命令，检查技能入口。

~~~powershell
$studio = Join-Path $HOME '.codex\skills\local-ai-studio\scripts\studio.py'
python -B -X utf8 $studio --root
python -B -X utf8 $studio --help
~~~

## 生成前的环境要求

目前适配固定的 Windows 本机部署。用默认安装的通用 ComfyUI 时，需要先配置相应模型、节点和工作流。安装脚本不会替你修改现有推理环境。

| 组件 | 默认环境 |
| --- | --- |
| 图片 | `127.0.0.1:8190`，部署目录 `D:\qwen2.1image\ComfyUI_windows_portable` |
| 视频 | `127.0.0.1:8189`，部署目录 `D:\Mini Max H3`，需要兼容的 H3 节点、模型、启动脚本和基础工作流 |
| 后期 | PATH 中可用的 `ffmpeg` 和 `ffprobe`，支持 H.264 与 AAC |
| 显卡 | 现有调度按两套服务共享一张 NVIDIA 显卡设计。实际显存需求取决于模型、量化和分辨率 |

- **Qwen**　[专用节点源码](qwen2.1image/q21_nodes) 对应 ComfyUI 下的 `custom_nodes/Q21_Local`。[API 模板](qwen2.1image/workflows/api) 对应便携版根目录下的 `workflows/Q21_Local`。启动器是 `D:\qwen2.1image\q21_start.py`。需要兼容的 GGUF 加载节点、QwenImage21Cache、编码器和 VAE。工作室从已部署目录读取模板，部署前请先备份已有文件。
- **H3**　部署根目录需提供 `Start-MiniMax-H3.ps1`、`workflows/h3-640x352-api.json`、`ComfyUI/input`、`logs`、`models` 和 `output`。这些外部依赖请按自己的部署准备。可另外安装 [MiniMax H3 的提示词技能](https://github.com/minimax-ai/minimax-h3/tree/main/skills/h3-prompt-writing)。本仓库保留自己的调度与适配代码。
- **运行检查**　`python -B -X utf8 $studio doctor` 可查看环境和两端服务状态。使用同一仓库副本调用两个服务，以共享提交锁。请勿将私人创作目录放进公开仓库。

## 文档与测试

- [工作流与复杂动作审片](本机影像工作流.md) · [图片操作](qwen2.1image/Q21_使用说明.md) · [视频操作](H3Studio/v2/操作指南.md)
- [技能说明](skills/local-ai-studio/SKILL.md) · [操作命令](skills/local-ai-studio/references/cli.md) · [分镜与选片](skills/local-ai-studio/references/directing.md) · [制作与验收](skills/local-ai-studio/references/production.md)

从仓库根目录执行下面两组测试。第一组涵盖工作室主流程，部分测试用 FFmpeg 生成临时测试信号。第二组还需本机 H3 基础工作流和相应目录，使用模拟队列，不提交推理。

~~~powershell
python -B -X utf8 -m unittest discover -s Studio/tests
python -B -X utf8 -m unittest discover -s H3Studio/tests
~~~

### 已知边界

本地视频引擎单镜头最长 15 秒。长片须分段制作。关键帧能引导画面，仍要检查身份漂移、遮挡、肢体结构和实际接触时刻。复杂动作分段策略的效果需要逐片验证。

视频默认仅限内部研究。先生成同画幅低清待审核稿，明确通过比例、构图与动作后才能继续高清流程。工作室不会自动发布。使用外部模型、插件与素材时请分别核对其来源和使用条件。
