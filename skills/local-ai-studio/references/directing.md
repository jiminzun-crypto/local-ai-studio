# 分镜预检和局部返工

只在制作已获授权时建立作品。共同讨论时先讲最重要的视觉选择和风险，用户不必接触下列命令。所有命令都经本技能 scripts/studio.py，格式见 cli.md。以上一轮审片意见和真实输出为准，不从其他作品找角色。

## 三个时机

1. 制作前对复杂分镜先运行 board "作品目录"。这是离线检查。看 edit 的播放顺序、timeline 的首尾关系、全片引导帧、warnings 和 risks，确认镜头总时长、角色、方位、道具、情绪和声音有交代。用 board "作品目录" --show ID 检查真正送给后端的配方字段。风险分数只用于排查顺序，不能证明画面好坏。有创作判断时在 direction 中指定 priority。
2. 高风险作品用 pilot "作品目录" 按依赖链先做一项，可能是真实生成。每次查看实际结果，再按 review 流程操作。pilot 返回 inspect 时审看指定版本，wait_for_user 时等待明确回复，resume 时只恢复已确认的回执，fix 时先查失败原因。不要循环无人值守地自动通过。首个难镜验证完，重新评估分镜，再用 run 或 --only。用户要求按特定顺序时以用户为准。已有完整素材的新会话先查状态，不重拍。
3. 多镜交付后用 check 核对完整解码，再用 seams 查看整片接缝，或直接 sheet 生成包含接缝提示的本地审片页。复听音量变化，查看构图、动作与遮挡。提供可点击的原片和审片页，注明仅限内部研究、低清待审核。页面可选镜、逐帧看、循环、跳引导点和复制带时间码的意见。它不会自动发送意见或批准。修改方案后先检查交付是否仍然匹配。审片页放在 06_审核 对应版本中，依赖 07_交付 中原片，不要单独移动。

## 设定和连续性

在 plan.json 顶层写 anchors，按所需字段填 image 中文视觉、video 英文视觉、source 原图或上游链接。只有出现 [[名称]] 的步骤才引用该设定。图片 prompt、视频 shot 或完整 prompt、参考主体 subject 字段可插入设定短语。refs、assets 和 guides 中一条 source 占一个完整槽。需要保留外观时明确传图，文字描述本身不会自动增加参考图。不要把旧镜头里的可变状态写进永久设定。多图时让第一张负责构图，标明每张图保留什么，避免同一角色多视图被误画成多人。

以下为完整的虚构示例，jump 的受力时刻和声音需在审片时复核。

~~~json
{
  "ratio":"16:9","seconds":8,
  "anchors":{
    "crane":{"image":"一只白色折纸鹤，左翼一粒青色圆点","video":"one white paper crane with a teal dot on its left wing"},
    "desk":{"image":"侧光从左照入的空木桌，红色书脊在画右","video":"an empty wooden desk lit from the left, a red book spine on the right"},
    "start":{"source":"@key"}
  },
  "steps":[
    {"id":"key","type":"image","seed":8101,"size":[1024,576],"prompt":"微距定格动画，[[desk]]，[[crane]]居左朝右，双翼半展，头尾完整。"},
    {"id":"jump","type":"video","seed":8102,"seconds":4,"assets":{"first":"[[start]]"},"shot":"Macro stop motion. On [[desk]], [[crane]] springs to the right and lands beside the book. Hold through the recoil.","sound":"A papery snap and a soft tap at landing.","music":"N/A"},
    {"id":"fold","type":"video","seed":8103,"seconds":4,"assets":{"first":"@jump.last"},"shot":"Same side view of [[desk]]. Beside the book, [[crane]] folds both wings and settles.","sound":"Paper rustles, then stillness.","music":"N/A"}
  ],
  "direction":{
    "jump":{"priority":true,"scene":"桌面","framing":"近景","move":"固定","contact_frame":64,"out":{"位置":"书边","翅膀":"展开"},"watch":"落点、回弹和纸张轻响"},
    "fold":{"link":"continue","scene":"桌面","in":{"位置":"书边","翅膀":"展开"},"out":{"翅膀":"收拢"}}
  },
  "deliver":["jump","fold"]
}
~~~

- steps 为制作顺序，deliver 为剪辑顺序。contact_frame 是从零起算的本镜计划帧，只标记审片位置。控制动作需要真正的 guides。视频使用 24 fps，剪辑终帧编号不含 end_exclusive。
- in 和 out 用相同键和相同简短词值描述空间与状态。continue 要求相邻镜头首尾有直接绑定、可反向绑定或共用同一帧。两侧明确填写的状态冲突会在生成前报错。auto 给出排查提示。match 表示有意保留视觉关联的切镜，cut 用于重新构图或转场。它们只声明剪辑意图，必须另用 assets 指定实际引导。reason 记录变化理由。连续三段以上要回看第一张设定图，避免反复接力加剧变形。
- 技术命令不会读懂全部故事。核对动作的前因、接触点、受力方向、余波和接镜。关键动作尽量从一张清晰接触图倒推蓄力与下一姿态。

## “只改这一镜，其他别动”

- 先用 impact 查影响和依赖。若用户要求邻镜不变，优先保留原始配方，使用候选镜头。需要整体跟随重做时再走普通上游改动流程。
- 将变化写成小 JSON 文件，例如 {"seed":8310,"shot":"更新后的完整英文镜头描述"}。用 alternate "作品目录" jump jump_b --changes "改动文件绝对路径"。这是顶层字段替换，嵌套字段整组给出，null 删除字段。不能改 ID、类型、时长和 gate。候选不自动入剪。需要兼顾两端接缝时，给 alternate 添加 --pin-edges。它保留相邻共用的帧，否则使用原镜头已检查的真实首帧和尾帧，切换为 pair 模式，继承原有中间引导。这个选项不与主体参考或新的 assets、mode 参数混用。用 board --show 核对具体连线。约束图仍可能被重绘，必须复查两端。检查 board --show jump_b 后用 run "作品目录" --only jump_b，再按审核模式 review。候选也计入同一镜头的创作重试预算，不得通过改名无限重试。
- 用 choose "作品目录" jump jump_b --note "选用依据" 切换已检查的候选。若失去原接帧，先对照两帧。仅在确实要保留相邻原镜头、接受该切点时添加 --cut。后续镜头仍引用原版，新的时间线须重新 deliver、check 和 seams。反向 choose 可换回原版。旧交付始终保留。

## 有示范视频时怎么做

角色外观用当前项目的参考图，动作节奏用用户明确指定或有权使用的示范视频。只给了动作视频且没有选定角色图时，先与用户明确主体，按需用 Qwen 2.1 制作并核对静帧。不要擅自从旧项目取图或用普通文生视频代替示范。没有示范视频时，仍可按关键姿态和分段策略制作。

在 plan.json 中可以这样写。将相对路径替换为真实素材。这里只示范计划，读说明时不要启动生成。

~~~json
{
  "ratio": "16:9", "seconds": 5,
  "steps": [{
    "id": "hit", "type": "video", "mode": "ref", "seed": 7142, "seconds": 5,
    "assets": {"ref1": "素材/训练者.png", "motion": "素材/踢靶示范.mp4"},
    "subject": "The adult athlete on the left in a white training shirt and black shorts.",
    "shot": "A single steady side view. Follow <Video 1> for timing. <Subject 1> pivots, strikes the red pad once, withdraws the leg and plants the foot. Keep both feet and the entire pad visible.",
    "sound": "Quiet gym ambience.", "music": "N/A"
  }],
  "direction": {"hit": {"contact_count": 1, "contact_frame": 48, "watch": "看触靶前后。靶垫是否提前后退，支撑脚是否滑移。"}},
  "deliver": ["hit"]
}
~~~

- 主体图也可以写 @上游图名，示范视频也可以写 @上游视频名.output。后者引用已完成的定长视频，会检查依赖与审核。ref 模式不能与首尾帧模式混用。完整 prompt 要同时指明 <Picture 1> 和 <Video 1>。只取示范视频的画面，保留示范原声须另做后期。
- 动作文件用单路 MP4、MOV 或 M4V，至多 18 MiB，约 2–15 秒，必须覆盖本镜时长。plan 先读媒体信息，run 在送入 GPU 前再核对。实际转换由 H3 V2 按 24 fps 完成。重点看脚掌、接触点、重心和道具，参考视频无法保证关节完全复现。
- contact_frame 指计划首次接触的本镜帧号。contact_count 指计划次数，允许 0，追逐不接触可填 0 并省略 contact_frame。两者都不充当实际观测。每次接触只记起始帧，持续压住数帧也只算一次。

## 先对照，再决定是否选片

1. 单镜完成后，先看原片。要对照参考就用 compare P hit --reference，右侧为真正送入 H3 的归档画面，去掉模型额外的尾帧。要比较另一个候选就用 compare P hit --against hit_b，要求两者同帧数。两条命令都只用本机 FFmpeg，返回并排静音 MP4 和本地审片页，不会切换镜头或更改审核状态。
2. 打开页面按左右键逐帧看，左右分别标记接触起始帧。明确没有接触才选“确认零次”。看不清就保持未标注。复制观察记录后核对版本，把实际所见写回对应镜头，示范本身的标记仅用于参照。标记保留在当前网页，刷新前请复制。
3. 例如 review P hit --version 版本号 --decision checked --contacts 46,68 --note "第一下命中，收腿后又踢了一次"。如决定退回返工，改用 rejected。零次写 --contacts none，未判断时省略参数。旧版反馈不会覆盖新镜头。checked 仅代表助手完成检查，accepted 只用于用户明确批准。
4. board 列出全片接触帧和次数偏差，sheet 可从成片跳转到对应帧。次数不符时优先核查重复动作、错位和切点，不用音效掩盖画面。只更新观察记录无需重新生成镜头。
