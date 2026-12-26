# 无需显卡的分镜示例

在 Windows 上安装仓库根目录 requirements.txt 所列 Python 依赖后，打开仓库目录的 PowerShell。下面的命令会在系统临时目录建立一个独立示例工程，读取 [plan.json](plan.json)，检查灯塔首图到 5 秒视频的依赖。它不会启动模型、提交任务或写入当前作品。

~~~powershell
$entry = '.\skills\local-ai-studio\scripts\studio.py'
$demo = Join-Path $env:TEMP ("studio-demo-" + [guid]::NewGuid().ToString("N"))
python -B -X utf8 $entry init $demo --brief "雾港灯塔" --mode director
Copy-Item -LiteralPath '.\examples\plan.json' -Destination (Join-Path $demo '01_创作方案\plan.json')
python -B -X utf8 $entry plan $demo
python -B -X utf8 $entry board $demo
~~~

输出中应先列出 harbor 静帧，后列出 beam 镜头。视频首帧引用 @harbor，两个步骤都还没有生成。想演练局部修改，可以运行下面的命令，查看更换首图会影响哪个镜头。

~~~powershell
python -B -X utf8 $entry impact $demo harbor
~~~
