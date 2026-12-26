# 原项目内执行
PowerShell 使用 `$studio=Join-Path $HOME '.codex\skills\local-ai-studio\scripts\studio.py'`。保留当前工作目录，所有命令为 `python -B -X utf8 $studio 操作 "作品目录" 其他参数`。用户无需执行。技术中心源位置由此入口解析。使用绝对作品路径。纯讨论无需命令。

## 建立
1. 读已有作品下 project.json、01_创作方案/plan.json 和当前反馈。新作品才用 init "项目根\影像作品\片名" --brief "用户原意和已确认条件" --mode auto（或 director、step）。不要覆盖已有目录。用 note 作品目录 --note "决定或用户改动" 保存决定和失败经验。每个作品独立，不把用户素材或私人经验存入个人技能。
2. 将方案写入作品目录的 01_创作方案/plan.json。UTF-8 JSON 示例如下，仅写需要的步骤。按明确授权范围制作。
```json
{
 "ratio":"16:9","seconds":10,
 "steps":[
  {"id":"hero","type":"image","seed":8721,"size":[1024,576],"prompt":"原创角色及环境、机位、用光、画面边界"},
  {"id":"angle","type":"image","seed":8722,"refs":["@hero"],"prompt":"同一人物换机位，写明保留特征"},
  {"id":"s01","type":"video","seed":8723,"seconds":5,"assets":{"first":"@angle"},"shot":"Live action. Describe one action and its end state.","sound":"Soft footsteps.","music":"N/A"},
  {"id":"s02","type":"video","seed":8724,"seconds":5,"assets":{"first":"@s01.last"},"shot":"Continue the action in the same direction.","sound":"Soft footsteps.","music":"N/A"}
 ],"deliver":["s01","s02"]
}
```
- 每项必须有唯一 id、type、整数 seed。图片只填 prompt，无 refs 时可给 32 倍数的 size。refs 1 张为编辑，2–4 张为合成，第一张定画幅，其余供外观。编辑时可给 mask 指向同尺寸白改黑保留的红通道 PNG 和 feather 整数。只改指定区域先看原片，再用几何形状或用户蒙版约束，核对外部像素。用户提供的文件可用绝对路径或相对作品目录。输出只有图片时 deliver 列图像 id，省略 seconds。
- 视频填 seconds、英文 shot、sound、music，或按规范写完整 prompt。assets 可用 first、last、ref1、ref2、audio、mid、motion，参考模式另给 subject、subject2，成片中间帧用 guides 数组，每项有 frame 和 image。@上游图名、@镜头.last、@镜头.first 必须引用已经列出的步骤。含图片时自己先检查成图再进入 H3。长片按照分镜列出，每镜 3–15 秒，整片 seconds 与交付帧数一致。步骤可按风险测试优先排序，deliver 独立定义顺序。需用户明确通过的步骤设置 gate 为 true。
3. plan 作品目录 离线预估，核对影响。run 作品目录 --only ID 做单步，run 作品目录 执行到需检查处。status 看进度；resume 恢复已有任务。自行查看实际输出后用 review 作品目录 ID --decision checked --note "所见"，checked 只代表助手检查。用户明确通过才可记 accepted，逐项模式和导演关键步骤须用户验收。失败记 rejected，分析后修改提示或参数，再 plan。勿反复提交同一方案。已完成项自动跳过。重做用原 id 改配方并保留旧版。
4. 所有入剪项和上游检查完再执行 deliver 作品目录。图片直接交付；视频按序合成并完整解码，核对画幅、接缝和音频。新版本入 07_交付，回到原会话链接实际输出。archive 作品目录 默认只作盘点，追加 --apply 只归档旧记录，不删除原件。doctor 不需要作品目录，核对模板与运行环境，默认不启动。

## 续做和可控修改

- 新会话里只知道项目名时，用 list "项目根目录" 查该项目直属的 影像作品 目录。已有作品先 status，必要时 check。查阅不需要 doctor 或启动服务。以现行 plan.json、最新版本记录和 06_审核 清单为准，初稿分镜可能保留原始意图。多个候选都符合时让用户辨认。先看是否有停在 submitting 或 running 的记录，按回执恢复。无法确定提交结果时查两个队列和对应 history，不能通过改种子绕开。
- 改动前用 impact "作品目录" 步骤名 查下游、邻接切点和声音。计划步骤的顺序决定生产顺序，deliver 列表决定装配顺序。只改一个镜头而后继应锁定时，把后继的上游引用明确锁定在旧版已查验文件。注意改变引用本身会使配方失效。可直接保留原镜头为独立步骤，给替代镜头新 id，只更新 deliver 中那一项，保留旧依赖供其余镜头使用。重剪前后复核两个接缝。
- 用户修改协作方式时使用 configure "作品目录" --mode director --retries 2 --note "用户要求和依据"。director 在有 gate 的关键步骤等待，step 逐项等待，auto 由助手核对。关键步骤在各模式都要尊重 gate，勿自行解除。预估时间含本工程有记录的服务中位数或初始估值，audit "作品目录" 报告各版本秒数，分清排队、服务、废弃尝试和制作用时。
- 失败先看该步骤 request、preflight、history 或 direct.log。技术失败和视觉退回分开记录。检查完同一个版本后再改。实际成图与早期文字相冲突时，写清变化并修订依赖动作、声音和机位，保留旧分镜作历史。审片记录注明实际看见和听到的内容。
- 交付后用 check 核对文件摘要与完整解码。交付目录只放版本化作品，06_审核 保留装配与审核依据。过往版本登记在 archive，归档不移动、删除或覆盖素材。不要在对话中将 checked 说成用户通过。


## 导演与审片命令

外部项目应以完整路径代替下文的 P。详细字段及示例见 [分镜与返工](directing.md)。

| 操作 | 作用 |
|---|---|
| board P | 只读时间线、连续关系、风险和建议先拍步骤 |
| board P --show ID | 查展开设定后的单步输入、指引和状态 |
| pilot P | 仅在允许生成时使用，每次推进一项或返回检查点 |
| alternate P 旧ID 新ID --changes 改动文件 --pin-edges | 另建候选，尽量保留前后接缝，中间引导沿用原配方。图片候选和不需要定首尾时省略 --pin-edges |
| choose P 旧ID 新ID --note "选用依据" | 仅切换选片，不提交生成。若接帧关系断开，需核实后显式 --cut |
| compare P ID --reference | 生成镜头与实际动作参考的静音对照页，无需合片 |
| compare P ID --against 另一ID | 对齐同长度的两个镜头或候选，逐帧标记与复制记录 |
| review P ID --version 版本号 --decision checked --contacts 18,47 --note "所见" | 记录实看接触帧。零次用 none，未观察时省略 --contacts |
| seams P | 只读检查真实交付文件的镜头接缝，报告帧号从 0 开始 |
| sheet P | 生成或重用此版本的本地审片页，不改变审核状态 |

遇到“只改一镜”时，上文提及的直接编辑 deliver 是手工备选路径。优先使用候选命令，省去手工改动依赖。
