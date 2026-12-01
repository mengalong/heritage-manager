# Heritage Manager 1.9.0

历史文化遗产资料管理工具。基于 V1.7.2 的永久 ID、Word 书签和图文构建引擎升级，支持独立项目、可迁移数据目录、浏览器图片管理与离线构建。面向 macOS / Linux 本机个人使用，不是公网或多人协作服务。

## 1. 安装（不覆盖旧项目）

将 ZIP 解压到 `~/code/heritage_manager/`，也可使用任何其他目录。推荐继续使用你已有的 Python 3.12 虚拟环境。

```bash
cd ~/code/heritage_manager
python --version
python -m pip install -r requirements.txt
python build.py --version
python build.py --help
```

如果没有虚拟环境，可创建一个：`python3.12 -m venv .venv`，然后 `source .venv/bin/activate`。Python 3.12 及以上提供 `tomllib`。本版 Web 服务采用标准库 `http.server`，不要求 Flask，也不需要数据库、Node.js 或前端编译工具。

## 2. 迁移现有 V1.7.2 项目

**先关闭 Word，停止旧脚本或正在运行的服务。迁移不删除、修改原项目，不覆盖已存在的目标。**

```bash
cd ~/code/heritage_manager
python migrate_project.py --source "$HOME/code/maya/images_v1.2" --dry-run
python migrate_project.py --source "$HOME/code/maya/images_v1.2"
```

默认目标为 `projects/ancient_america`，项目永久 ID 前缀保持 AM。如果旧目录存在多份原始 Word，请在预览和正式命令中均指定 `--input`，它可以是旧项目内部的相对路径或绝对路径。例如：

```bash
python migrate_project.py --source "$HOME/code/maya/images_v1.2" \
  --input "从文物读懂古代美洲文明_学习手册V1.1.docx" --dry-run
```

迁移前预览输出会列出来源、目标、选中的原稿、文物数及图片库普通文件数量/大小。确认正确后去掉 `--dry-run`。迁移在目标所在文件系统的临时目录复制，校验原稿、主数据和图片库普通文件的 SHA256 后发布。所选原稿在新项目中放到 `documents/`；旧目录中的原稿完全不动。已下载原图、来源 TXT、`artifact.json`、旧缓存、备份和历史输出保留；旧 `output/v17_render_cache` 可复用的文件同时复制到 `cache/render`。旧 `manual.csv` 中位于旧项目内的绝对图片路径转为项目相对路径，外部绝对路径保留，需要时自行重定位。核心目录符号链接会阻止迁移；其他符号链接保留并提示核对。不要把虚拟环境或旧脚本当成项目数据迁移。

已完成 V1.7 永久 ID 初始化的项目 **不要再执行 `build.py --migrate`**。运行：

```bash
python build.py --project ancient_america --check
python build.py --project ancient_america --offline --allow-rights-reserved
```

`--allow-rights-reserved` 仅在有权使用相应非开放授权图片时启用。`--offline` 不联网，使用已存在的本地图片。检查图片数量、书签状态及输出后再决定是否归档旧目录；建议保留旧目录作为完整备份。若迁移程序提示旧 manifest 尚未初始化永久 ID（仅适用于更早的原始古代美洲工具），先用 `python build.py --project ancient_america --migrate --dry-run` 核对，再去掉 `--dry-run`。如果有部分旧 ID 或编号/名称冲突，程序拒绝猜测。

若迁移到自定义外部项目目录：

```bash
python migrate_project.py --source /path/to/old --target /path/to/new --dry-run
python migrate_project.py --source /path/to/old --target /path/to/new
python build.py --project-dir /path/to/new --check
```

外部项目可由 CLI 直接访问。Web 项目列表只扫描 `config.toml` 指定的工作区，不扫描整台电脑。要在网页中管理外部项目，可将工作区设置为包含这些项目目录的父目录。

## 3. 启动本地 Web 管理器

```bash
python server.py
```

自动尝试打开浏览器，也可手工打开 `http://127.0.0.1:8765`。如端口被占用：`python server.py --port 8766`。不自动打开浏览器：`python server.py --no-browser`。关闭服务器：终端按 Ctrl+C（构建期间建议先等待任务结束）。服务固定监听 127.0.0.1；无远程登录或公网部署功能。请勿通过端口转发暴露服务。

网页功能：

- 顶部项目下拉框切换项目；当前原稿下拉框可以选择项目根目录或 `documents/` 下的不同 Word 原稿（生成版不允许作为原稿）
- 按文明、名称、永久 ID、章节编号搜索，筛选有图、缺图、关联异常
- 点击「补充图片」，选择多张照片、拖拽或在弹窗中粘贴剪贴板图片；系统会从原文件名自动识别每张图片的名称（去除扩展名和常见编号前缀），单张上传时可在保存前修改
- 打开文物卡片的「AI资料包」，把专用提示词直接复制给能联网搜索、下载图片并生成文件的工具，无需预先准备图片。提示词会带上当前文物的检索线索，要求工具核实出处、下载图片、逐图填写同名 JSON 并交付 ZIP。JSON 模板随系统的图片字段自动更新。收到 ZIP 后，回到该文物卡片预览并确认导入
- 「本次下载图片上限」默认 10 张，可在复制前调整。该数值会写入本次提示词，ZIP 导入按资料包的安全阈值校验
- ZIP 解析后可查看每张图片的缩略图及说明，支持上移、下移、移除和恢复原列表。确认后仅导入保留的图片，按预览顺序加入已有图片之后
- 点击「批量搜图」先核对待搜索名单。默认选中主列表当前筛选范围内关联正常的缺图文物。候选列表按无图和有图分组，可切换筛选并结合名称、ID 或章节查找。有图文物默认按已入库图片数从少到多排列，也可反向排序。切换筛选或排序时保留已勾选的文物
- 点击「搜索所选文物」才开始任务。默认每件最多 5 张候选，可调为 1 至 10 张，单批最多 100 件。顶部的「搜图任务」按待审核、进行中和已结束展示当前项目的任务，文物列表也会在有待审核任务时显示数量和入口
- 批量搜图会读取受信任的公开参考页面、已知的 Met 实物编号，并通过 Wikimedia Commons 按文物名称或参考页外文标题检索。不需要大模型密钥。候选达到长边 800、短边 400 像素后才进入审核，优先采用馆藏图和档案已登记的图片。没有明确关联的网页封面和检索结果会被排除。审核页显示原图尺寸，单件可用外文名或别名重新搜索
- 搜图任务和审核页共用网站标题栏与项目切换。候选图优先采用来源提供的中文名，其次使用条目中文名称。来源原题可供核对
- 新候选会从自身出处尝试补填空白档案。历史待审核图片可点击「补齐已搜到的候选」批量重读。支持馆藏目录的材质、尺寸、馆藏、发现时间、出土地和备注等字段，以及明确关联到单一文物的 Wikidata 资料。遗址参考页的概述可供核对考古背景
- 逐图审核默认展开文物属性与备注。「出处与资料补填」可查找中文、英文及西班牙文维基百科。选中确实对应照片的条目后，可补入其关联的结构化字段，并记录详情页供复核。也可核实后补入当前项目文物档案中的文明、年代和馆藏信息
- 点击「审核图片」可放大、编辑字段、排序、移除或用本地图片替换候选。替换图使用独立资料，确认前可恢复搜到的图。候选和本地替换只有审核确认后才进入正式图片库
- 资料包中的每张图片必须配一个根目录下的同名 UTF-8 JSON，例如 `01_遗址航拍图.jpg` 与 `01_遗址航拍图.json`；JSON 可无损保存说明和备注中的段落、换行和空行。已有资料包缺少「备注」时仍可导入
- 资料包按图片实际内容识别格式，支持后缀为 `.jpg` 或 `.mpo` 的多图 JPEG。保留源文件内容，预览和手册显示主画面。图片检查失败时会提示具体文件名
- 普通网页批量上传继续采用单图 20MB、每批20张和浏览器端合计55MB的交互限制；资料包上限提高为 200MB且不设固定图片张数，另保留单文件50MB、解压后1GB和异常文件数等安全阈值
- 自动分配两位文件序号并保留原格式，例如首张 `航拍图.jpg` 保存为 `01.jpg`，同时在 `01.json` 中保存图片名称和详细档案；不重复下载或覆盖同一张图，使用 SHA256 字节级去重（不同压缩版本不视作重复）
- 点击图片可在详情查看器中预览，支持缩放、拖动和全屏。普通预览会显示图片档案，全屏时可专注看图，用「退出全屏」返回。TIFF 在浏览器中展示 JPEG 预览，原始文件仍保留
- 单图可编辑独立的图片名称、来源、说明、文明、年代、类型、制作者、材质、工艺、尺寸、保存状况、馆藏机构与地址、馆藏编号、出土地、发现时间、考古背景及流传入藏信息；Word 图注优先使用图片名称，未填写时沿用文物名称
- 替换允许不同格式，保留序号，旧图及出处进入回收站；回收站恢复采用复制方式且保留备份
- 上下调整图片顺序会写入 `.image_order.json`，不修改图片名；Word、Excel、HTML 都使用该顺序。Finder 中直接追加的新照片排在显式排序之后
- 输入直接图片 URL 导入，需确认许可；只接受 `config.toml` 中受信任的 HTTPS 域名，不自动跟随重定向。不是通用网页/搜索结果图片解析器。新增可信域名需手工编辑配置。若官网下载失败，仍可手工保存原图并上传
- 「基础信息」只维护整组图片共用的所属文明、年代、收藏机构、文物介绍、官方资料链接、Met 对象号和内部备注；详细档案归属于每张图片。文物介绍会写入生成手册的对应标题之后、图片之前，但不修改原始 Word
- 生成的 Excel 包含“文物档案”和逐图记录的“图片档案”工作表；静态 HTML 图鉴会展示已经填写的逐图片属性，空属性自动隐藏
- 永久 ID/文物名称的变更需用 Word 书签修复，而不是直接改名；基础信息同时写入 manifest 和 artifact.json
- 「本地目录 / 参考资料」可复制路径，在 Mac 上打开 Finder（Linux 仅复制路径）
- 「生成手册」选择离线/联网、输出目录、文件前缀、Word 文件名；也可仅更新 Excel/HTML。显示实际 CLI 构建日志；「查看生成成果」可下载 Word、Excel、HTML、ZIP 和核对清单
- 「注册 / 修复书签」在原稿中新增或调整三级标题后保存并关闭 Word，再输入完整标题注册/修复；「检查关联」查看书签冲突、缺失及未绑定标题

AI 资料包格式为：

```text
文物资料包.zip
├── 01_遗址航拍图.jpg
├── 01_遗址航拍图.json
├── 02_器物正面图.png
└── 02_器物正面图.json
```

每组图片和 JSON 的主文件名必须完全一致，开头数字决定导入顺序。JSON 顶层为对象，字段值均为字符串；无法确认的值留空，不能删减字段或自行增加字段。长说明中的换行以标准 JSON 字符串转义保存，导入后会还原。单个 ZIP 上限 200MB，不设固定图片张数；单文件上限50MB，解压后内容上限1GB。

“版权 / 许可”用于记录网络或馆藏图片的版权状态和再利用条件，例如 `Public Domain`、`CC BY 4.0` 或“馆方版权所有，仅供学习研究”。个人学习通常可以在合理范围内使用资料，但不等于图片自动进入公有领域。该字段已从日常图片录入和资料包必填模板中隐藏；已有许可数据仍会保留，正式构建官方来源的非开放图片时仍需显式确认使用权限。

图片上传后网页立即重新扫描资源库，静态 HTML、Excel 和 Word 不会自动改写，需点击构建或仅更新索引。原来的静态 HTML 图鉴继续生成并支持离线浏览；它本身仍为只读，真正上传使用 `server.py` 的管理界面。浏览器关闭后本地服务器仍在终端运行。

## 4. 通用项目结构

```
heritage_manager/
  build.py                 CLI 入口
  server.py                Web 入口
  migrate_project.py       旧项目安全复制迁移
  config.toml              全局工作区及本机服务配置
  requirements.txt
  core/                    共用构建引擎、图片处理和项目路径管理
  web/index.html           本地管理界面
  tests/test_integration.py
  projects/
    ancient_america/
      project.toml
      manifest.json
      documents/           含永久 ID 书签的原始 Word
      manual_images/       AM0003_文物名称/01.jpg、01.json、artifact.json...
      output/              生成成果和原有历史输出
      cache/               渲染缓存
      backup/              主数据及 Word 修改前备份
      trash/               可恢复图片副本
```

代码与数据分离。`config.toml` 中的相对工作区路径以该配置文件所在目录为基准。`project.toml` 中的数据路径以项目根目录为基准。项目内部数据路径须在该项目根目录内，不能让两个项目共用同一图片、缓存、备份或输出目录。CLI 显式 `-i/-o/--output-dir` 的相对路径继续沿用 V1.7.2 的规则：相对于执行命令时的终端工作目录；Web 路径相对于当前项目根目录，输出限定在配置的输出目录下。

整体移动 `heritage_manager` 或项目目录后，只要相对配置保持有效，即可重新启动，不需要修改代码。如果工作区在其他磁盘，可将 `config.toml` 的 `projects_dir` 改为绝对路径。

示例全局配置：

```toml
[app]
name = "Heritage Manager"
default_project = "ancient_america"
[workspace]
projects_dir = "./projects"
[server]
port = 8765
```

`project.toml` 主要配置项如下；迁移会自动生成，不要手工重分配永久 ID：

```toml
[project]
id = "ancient_america"
name = "古代美洲文明"
artifact_id_prefix = "AM"
[paths]
manifest = "manifest.json"
images = "manual_images"
output = "output"
cache = "cache"
backup = "backup"
trash = "trash"
legacy_output = "output"
manual = "manual.csv"
[document]
input = "documents/你的原始手册.docx"
output = "古代美洲文明_配图版.docx"
[image]
max_width_cm = 12.45
max_height_cm = 7.11
```

`document.output` 可为空，自动使用输入文档名称加 `_图像补充版.docx`。填写时只接受 `.docx` 文件名。更换原稿时可修改 `document.input`，也可使用 CLI `-i` 或网页选择。原稿仍按原工具约定，使用 Word 的二级标题组织文明、三级标题组织文物。Word 图注仅包含图片编号和名称：单图 JSON 中有“图片名称”时使用该名称，否则沿用文物名称。图片出处保留在 JSON、核对清单、图鉴及 ZIP，不在图注中重复显示；历史 TXT 旁车文件继续兼容读取。

## 5. 新建其他研究项目

```bash
python build.py --create-project ancient_china --name "中华文明" --id-prefix CN
python build.py --list-projects
```

也可以在网页中点击「新建项目」。程序创建空白 Word 原稿及独立项目配置。编辑 `projects/ancient_china/documents/手册.docx`，添加二级文明标题和三级文物标题，然后保存关闭 Word：

```bash
python build.py --project ancient_china --register --heading "01.1　文物名称"
python build.py --project ancient_china --check
```

新文物使用 CN0001 等永久 ID，独立于美洲项目的 AM0001 等。以后在浏览器切换到相应项目即可上传图片。不同研究项目不会混用 ID、图像目录或构建结果。

## 6. CLI 速查

```bash
python build.py --help
python build.py --version
python build.py --list-projects
python build.py --project ancient_america --check
python build.py --project ancient_america --list
python build.py --project ancient_america --offline --allow-rights-reserved
python build.py --project ancient_america --index
python build.py --project ancient_america --offline --allow-rights-reserved \
  --output-dir projects/ancient_america/output/V2.0 --prefix 美洲V2
python build.py --project ancient_america \
  -i projects/ancient_america/documents/另一个原稿.docx \
  -o projects/ancient_america/output/自定义配图版.docx --offline
python build.py --project ancient_america --register --heading "99.1　新增文物"
python build.py --project ancient_america --repair --artifact-id AM0003 \
  --heading "01.2　奥尔梅克4号巨型头像"
```

已有 `--refresh`、`--import-csv`、`--accept-name-change` 等参数保留。`--refresh` 明确要求重新尝试官方取图，默认优先复用本地已取得的照片。不要和 `--offline` 同时使用。`--import-csv` 只接受已登记永久 ID（`永久ID` 或 `artifact_id` 列），拒绝将旧章节号猜测映射到文物。原始 Word 不得作为输出；不要使用已生成的配图手册作为原稿。输出同名文件会更新，请使用不同输出目录/前缀留存版本。

## 7. 数据保护与边界

- 目录移动不改变文物 ID。复制迁移不修改原项目；正式迁移拒绝已有目标目录，校验失败不发布临时副本
- Web 写入和 CLI 构建共享项目进程锁；修改原稿前先结束构建并保存、关闭 Word。Word 自身不遵循脚本锁，不要同时编辑原稿
- 保留已删除章节的图片资源；丢失、重复或名称冲突的书签不能猜测插入
- 图片原文件及出处分离保存，网页来源编辑不要求非空；身份和版权须人工核实。联网下载与 URL 导入不保证对所有博物馆可用。未实现通用网页解析、自动识别照片身份或多用户公网服务
- Web 仅本机访问，写入需要随机请求令牌，检查来源及路径；URL 导入限可信 HTTPS 域名。项目配置和本地数据应由本人维护，不要导入不可信配置或暴露服务
- 本版使用 Python 标准库 HTTP 服务而非初始方案中的 Flask。构建模块保留 V1.7.2 的核心逻辑，避免一次性重写书签和文档生成逻辑

## 8. 测试与当前限制

运行 `python tests/test_integration.py`（只在临时目录生成模拟数据，不改变正式项目）。如需浏览器测试，另装 `playwright` 和 Chromium 后加 `--browser`；正常运行不需要这些依赖。

交付前实际通过：旧项目复制、SHA256 校验、路径移动、项目隔离、API 多图上传/去重/非法图片拒绝、排序、出处编辑、回收恢复、跨格式替换、原稿版本切换、书签定位、Word 精简图注、Excel/HTML/ZIP、成果下载及访问校验。使用原始56项底表和手册的临时副本另行完成了书签核对和离线构建。环境为 Linux / Python 3.13.5；目标兼容 Python 3.12+，尚未在实际 macOS/Python 3.12 环境验收。JavaScript 通过语法检查，后端使用真实本地 HTTP 请求进行了集成测试；本环境 Chromium 拒绝访问本地 HTTP 地址，未完成浏览器点击、拖拽和粘贴实机验证。未进行博物馆在线图片真实下载测试。

## 9. 待开发功能

### 图鉴工坊 · 提纲成稿

状态为待开发，启动口令为「开始做提纲成稿」。

输入手册标题、导读、分组、文物或遗址条目和可选参考链接。预览并调整文字、分组和顺序后，系统生成采用 Word 内置标题样式的原稿，为条目分配永久 ID、写入书签并登记到项目。确认后可直接开始搜图和配图。

首版以用户提供的提纲和正文为输入，无需配置模型密钥。「仰韶文化」可作为首个验证专题。仅凭主题生成有出处的正文草稿可另行规划。

### 文博足迹

状态为待开发，启动口令为「开始做文博足迹」。

- 网站顶部提供「图鉴工坊」和「文博足迹」两个入口，复用图片预览和逐图档案编辑功能。
- 以一条参观记录为导入单位，每条记录对应一个场馆、一个参观日期和至多一个展览。同日同馆参观多个展览时，可以按展览分别建档，例如为首都博物馆的通史展和玛雅展各建一条记录，再分别导入照片。从本机目录批量导入用户已从手机选好的照片，保留原文件格式和拍摄元数据，将原图复制到系统资料库，并支持稍后补图。
- 「文博足迹」资料库与 `projects/` 同级。原图按 `原图/<年份>/<日期>_<场馆>_<参观编号>/` 存放，文件名用「导入序号_原文件名」。重传内容相同的照片时，按 SHA-256 复用原图并记录本次参观的关联。
- 参观记录、文物与照片的关联、展签识别结果、图片角色、备注、排序等保存在 `档案.sqlite3`。图库路径相对于资料库根目录记录。备份原图和数据库即可整体迁移，缩略图缓存可重建。
- 本机目录导入提供「导入成功后将原图移入废纸篓」开关，默认关闭。开启时确认本次来源目录和所选照片数。系统逐张校验库内文件和对应源文件的 SHA-256，保存导入记录后，再把本次校验成功且源文件仍匹配的原图移入系统废纸篓。导入失败的原文件留在原目录，移入废纸篓失败的照片仍以已导入状态显示，并提示哪些原文件仍留在源目录。
- 在本机识别展签文字，结合拍摄时间和画面相似度给出分组建议。时间优先取 EXIF，缺失时尝试从原文件名解析（如 `2026-11-05 135440.heic`），再缺失则保留导入顺序。标明时间来源，归属不明的照片进入待确认。
- 人工核对展签原图、识别文字和候选分组，可移动照片、合并或拆分组。确认后生成文物或遗迹档案，保留每张原图及独立说明。同一张照片可人工关联到多件文物，共用库内原图。复访可将照片追加到同一档案，并保留各自的参观出处。
- 参观详情默认展示已填写的年代、文物类型、材质和馆藏机构。通过「展示设置」选择常显属性，该设置适用于文博足迹的所有文物。其余有值字段在「更多属性」中展开查看。属性和说明可编辑，文物说明保留段落并展示在「展签与识别原文」上方。
- 首版支持按参观、场馆和年代浏览，年代维度可跨馆查阅。数据中独立记录考古文化和遗址，为后续组合检索保留字段。
- 首版一起交付「加入图鉴项目」。从已整理的照片中选择要使用的图片，指定目标项目和已有文物条目，将图片副本、已确认的说明和拍摄出处带入，供项目独立编辑和离线生成。
- 首版在用户当前的 Mac 上完成验收，无需配置大模型密钥。用一次有展签的陈列馆参观和一次展签较少的遗址馆参观验证完整流程。

后续可按文物名称、馆藏机构和编号查找博物馆目录、考古报告等公开资料，核对文物身份后，生成带出处的铭文释读、历史背景和文物价值等补充内容。用户可逐条采纳到文物说明，再用已确认的内容整理可编辑的讲解词草稿。
