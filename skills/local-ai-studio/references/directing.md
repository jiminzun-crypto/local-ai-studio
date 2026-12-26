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
