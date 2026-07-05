# “环境分析与界面化学前沿”公众号自动化工作流

## 目标

每次只提供一篇你感兴趣的论文 PDF，工作流自动完成：

1. 读取论文全文、题图页和元数据。
2. 用 AI 生成中文科研解读，并给出 5 个候选标题。
3. 排版为接近参考文章的公众号格式。
4. 保留完整引用格式、Comments 区和正文 Figure。
5. 把 DOI 或论文 URL 写入“阅读原文”字段。
6. 可选创建微信公众号草稿；满足账号权限时才可进一步自动提交发布。

## 外网访问默认授权

Xiangyu 明确授权本项目正式工作流在需要时默认访问外网，不必再就“是否允许访问外部服务”单独询问。授权范围仅限于完成本公众号论文解读工作流所必需的外部接口：

- AI 文本生成接口：可调用配置文件或命令行指定的 DeepSeek、豆包/火山方舟、OpenAI-compatible 或 OpenAI 后端。允许把本次论文 PDF 抽取文本、PDF 元数据、Figure caption、用户备注、提示词和返工上下文发送给所选 AI 后端，用于生成或修正文献解读 JSON。
- 微信公众号官方接口：可调用 `api.weixin.qq.com` 获取 `access_token`、上传封面素材、上传正文图片、创建或更新草稿、以及在用户明确要求 `--publish` 时提交发布任务。
- DOI、论文链接和文献元数据接口：后续如果脚本加入 DOI/Crossref/出版商元数据补全，可在当前论文工作流内访问这些公开接口以核对题名、作者、期刊、年份、DOI 和引用格式。

该授权不包括任意下载软件、安装依赖、访问与当前论文工作流无关的网站、上传 `.env.local` 或泄露 API key。真实密钥仍只能从本机私有环境变量或 `.env.local` 读取，不得写入公开配置、README、脚本源码或输出文章。

如果 Codex 运行环境的沙箱或审批系统仍要求 `require_escalated` 才能联网，main agent 应按平台权限流程发起申请；这是运行环境的技术限制，不代表项目工作流需要再次确认外网访问意图。申请说明应明确目标服务和数据范围，例如“调用已配置 AI 接口生成文章”或“调用微信官方接口创建草稿”。

## 参考文章版式提炼

你给的两篇 PDF 是公众号文章的图片型导出，文本层基本不可抽取，但能看出版式：

- 标题：AI 每次生成 5 个候选标题，格式为 `期刊 | 贴近原文题名的中文学术标题`，例如 `JACS | 油水界面自发污染物氧化的证据与限制`，竖线前后各保留一个空格；创建草稿时默认使用第 1 个候选标题。标题应尽量贴近论文英文题名的研究对象、方法和核心动作，优先使用原题的中文压缩译名，避免标题党、口语化疑问句和夸张结论。
- 顶部：论文首页或标题区域截图。
- 正文：白底窄栏，中文解读为主，段落较短。
- 小标题：蓝色、居中、结论式或问题式。
- Comments：用与正文小标题一致的蓝色居中格式，保留作者自己的审慎评论。
- 文后：Comments 后加入 `Figures` 小标题，插入正文 Figure 及中文总结性图注；每张图注必须统一以 `图N：` 开头，例如 `图1：`、`图2：`，排版层会兜底补齐；每张图的 caption 与下一张图片之间保留两行空行；最后放 `原文索引` 和固定版权说明，不在正文中显示“阅读原文链接将写入公众号后台”。
- 分割线：每个正文 section、Comments 和 Figures 等标题前插入一条浅蓝分割线。
- 行间距：微信公众号 HTML 正文、图注和文后说明统一使用默认行间距 `1.6`。
- 署名：公众号作者字段固定写 `Sean`，不写 `Xiangyu`。
- 字体：HTML 版优先使用 Helvetica；数字和英文会优先落到 Helvetica，中文使用系统中文字体回退。

## 推荐流程

### 总流程：撰写与裁图并行

后续每次启动正式工作流时，必须拉起一个单独 subagent 专门负责 Figure 裁剪与图片 QA，让图片处理与 main agent 的正文撰写并行：

- main agent：负责论文理解、中文解读、标题、Comments、排版、最终 HTML 和微信草稿箱操作。
- 图片裁剪 subagent：只负责核对和必要时重裁正文 Figure，包括 Figure 数量、页码、完整性、多 panel、坐标轴/标签可读性，以及是否误裁正文栏、英文图注、页眉页脚或参考文字。
- 图片裁剪 subagent 不负责改稿、不调用 AI 写作、不调用微信接口、不发布；如需重裁，优先用同名文件覆盖 `figures/figure_N_page_M.png`，必要时保留原自动裁图备份。
- main agent 必须在推送草稿前检查 subagent 产出的裁图和总览图；只有检查通过后才能使用 `--confirm-figure-crops`。

这个并行方式只压缩等待时间，不取消图片质量门槛。

脚本内部也会配合这一流程：PDF 解析阶段先抽取正文文本、Figure 编号、caption、页码和裁剪框；随后 Figure 图片渲染与核查包生成会进入后台任务，与 AI 正文生成同时进行。main agent 在渲染 HTML 和推送草稿前会等待图片任务完成并复核结果。

### 1. 输入

放入论文 PDF，并尽量附上原文链接。脚本会自动读取当前目录的 `.env.local`；如果没有这个文件，也可以临时设置环境变量：

```powershell
$env:DEEPSEEK_API_KEY="你的 DeepSeek API Key"
python .\wechat_article_workflow.py ".\paper.pdf" --source-url "https://doi.org/..." --note "我想重点评论机制证据是否充分"
```

如果还没有配置 API key，可先生成占位稿和提示词包：

```powershell
python .\wechat_article_workflow.py ".\paper.pdf" --source-url "https://doi.org/..." --no-ai
```

默认 AI 后端是 DeepSeek：

```yaml
ai:
  provider: deepseek
  model: deepseek-v4-flash
  base_url: https://api.deepseek.com
  api_key_env: DEEPSEEK_API_KEY
```

如果要临时改用 OpenAI，可在命令行加：

```powershell
python .\wechat_article_workflow.py ".\paper.pdf" --provider openai
```

如果要临时改用豆包/火山方舟，可使用 OpenAI-compatible Chat Completions 接口：

```powershell
$env:ARK_API_KEY="你的火山方舟 API Key"
python .\wechat_article_workflow.py ".\paper.pdf" --provider doubao
```

对应配置为：

```yaml
ai:
  provider: doubao
  # 默认豆包模型：Doubao Seed 2.0 Pro；方舟 API 调用使用具体模型 ID。
  model: doubao-seed-2-0-pro-260215
  base_url: https://ark.cn-beijing.volces.com/api/v3
  api_key_env: ARK_API_KEY
  response_format_json: false
```

也可以把长期使用的本机密钥写入 `.env.local`：

```text
DEEPSEEK_API_KEY=你的 DeepSeek API Key
ARK_API_KEY=你的火山方舟 API Key
WECHAT_APPID=你的 AppID
WECHAT_APPSECRET=你的 AppSecret
```

`.env.local` 是本机私有文件，已被 `.gitignore` 忽略；不要把真实密钥写入 `config.example.yaml`、README、脚本源码或可公开分享的文件。

### 2. 解析

脚本会在 `outputs/` 下为每次运行建立一个独立目录，输出：

- `extracted_text.txt`：本地 PDF 文本抽取结果。
- `pdf_metadata.json`：页数、文本质量、PDF 元数据。
- `title_shot.png`：第一页上方题名区域截图，用作正文题图；未显式指定 `--cover` 时，也默认作为公众号封面图上传。
- `figures/`：正文 Figure 图片，默认跳过第一页 TOC/Graphical Abstract。
- `figure_crop_review.html`：逐图核查页面，左侧列出 Figure 元数据，中间显示 PDF 原页红框位置，右侧显示最终 crop。
- `figures_contact.png`：当前正文 Figure 总览。
- `figure_pages_contact.png`：包含 Figure 的 PDF 来源页对照总览。
- `figure_review_checklist.md`：Figure 裁剪核查清单和修图后推送命令。
- `ai_prompt.txt`：可复制给任意 AI 的完整提示词。

如果 PDF 是扫描件或图片型 PDF，本地文本抽取会标记为 `low_or_image_pdf`。DeepSeek 和豆包当前按 OpenAI-compatible 文本接口调用，不直接上传 PDF 文件；遇到图片型 PDF 时，需要先做 OCR，或换成可复制文本的论文 PDF。OpenAI 后端可作为备选，用于直接上传 PDF。

### 3. AI 解读

提示词在 `Prompt_article_interpretation.md`，要求 AI 输出结构化 JSON：

- 5 个候选公众号标题，`title_cn` 默认等于第 1 个候选标题。
- 论文题名、作者、年份、DOI、原文链接。
- 摘要 digest，最终推送到公众号草稿箱时与标题相同。
- 导入段，首段必须体现通讯作者及其单位/地址。
- 4-6 个正文小节。
- Comments 评论区。
- 正文 Figure 的中文总结性图注，图注必须以 `图N：` 开头，并与正文同字号、加粗。
- 完整 citation。

写作原则是“解释论文”，不是翻译摘要；必须说明研究问题、实验设计、核心证据、机制限制和环境意义。

段落长度自动返工只作为编辑步骤处理。首轮 AI 生成会发送论文全文文本；如果只是段落字数不合格，返工轮只发送必要元数据、Figure caption、上次完整 JSON 和未通过段落清单，不再重复发送 `extracted_text.txt` 全文，以减少等待时间和 token 成本。

### 4. 排版

脚本会生成：

- `article.md`：便于你人工修改。
- `article_wechat.html`：可复制到公众号编辑器，或用于 API 草稿箱。
- `article.json`：AI 结构化结果，便于二次生成。
- `title_candidates.txt`：5 个候选标题，便于在公众号后台手动替换。

公众号标题在本工作流中限制为 64 个可见字符以内，按中文字符/汉字数量理解，不按 UTF-8 字节数计算；格式固定为 `期刊 | 贴近原文题名的中文学术标题`。推送草稿默认使用第 1 个候选标题，推送摘要固定使用同一个标题，避免标题和摘要不一致。标题后半句应优先来自论文英文题名的中文压缩译名，保留研究对象、方法名、反应/过程和核心观测手段；只有在长度允许且不牺牲严谨性时，才加入“证据、机制、原位监测、环境意义”等解读角度。正文支持 HTML，但会过滤 JS；正文图片需要通过微信接口上传后替换为微信图片 URL。脚本会尽量把过长标题重写到限制内，并避免以省略号结尾。

排版固定要求：

- 微信公众号作者字段写 `Sean`。
- 正文、图注、文后说明行间距使用 `1.6`。
- 每个 section 标题前加一行浅蓝分割线。
- Figures 中每张图的 caption 与下一张图片之间保留两行空行。
- 文后引用标签使用 `原文索引`，不使用 `Reference`。
- DOI 或论文 URL 只写入公众号后台 `content_source_url`，正文中不显示“阅读原文链接将写入公众号后台：...”。
- 推送最后固定加入：`本推送仅用于学术交流。如有侵权或错误，请联系删除或修改。`

### 5. 审核

建议默认每篇都人工审核一次：

- 是否误读论文结论。
- 是否把假设写成事实。
- 引用格式和 DOI 是否准确。
- Comments 是否符合你的个人判断。
- 是否涉及未授权大段转载图表或摘要。

#### Figure 裁剪核查

正文 Figure 必须在创建公众号草稿前核查。自动裁图只能作为初稿，不允许再执行“自动裁图 -> 自动上传草稿”的无阻断流程。

每次生成输出目录后，先打开：

```text
outputs/<本次输出目录>/figure_crop_review.html
outputs/<本次输出目录>/figures_contact.png
outputs/<本次输出目录>/figure_pages_contact.png
```

逐图确认：

- Figure 编号和 PDF 页码是否正确。
- 是否包含完整图体和所有必要 panel。
- 是否误裁入正文栏、页眉页脚、英文图注或参考文字。
- 是否只裁到局部 panel，漏掉同一 Figure 的其它部分。
- 坐标轴、标签和关键标注是否可读。

后续每次正式工作流都要求调用单独的图片裁剪 subagent 做并行图片处理与 QA。subagent 的职责只限于核对 Figure 数量、页码、完整性、是否误裁正文栏/局部 panel、是否漏掉坐标轴/标签/多 panel，并在必要时重新裁图；不负责改稿、不调用微信接口。若发现错误，手工或由 subagent 重新裁图后，用同名文件覆盖 `figures/figure_N_page_M.png`。main agent 必须复核 subagent 产出的图片后，才能添加 `--confirm-figure-crops`。

### 6. 创建公众号草稿

准备环境变量，或在 `.env.local` 中写入同名字段：

```powershell
$env:WECHAT_APPID="你的 AppID"
$env:WECHAT_APPSECRET="你的 AppSecret"
```

推荐采用两段式流程。第一步只生成文章和图片核查包，不推送：

```powershell
python .\wechat_article_workflow.py ".\paper.pdf" `
  --source-url "https://doi.org/..."
```

核查并必要时修正 `outputs/<本次输出目录>/figures/` 后，再从同一个输出目录创建草稿：

```powershell
python .\wechat_article_workflow.py `
  --push-output-dir ".\outputs\<本次输出目录>" `
  --confirm-figure-crops `
  --push-draft
```

如果要更新已有草稿：

```powershell
python .\wechat_article_workflow.py `
  --push-output-dir ".\outputs\<本次输出目录>" `
  --confirm-figure-crops `
  --update-draft-media-id "已有media_id"
```

有正文 Figure 时，`--push-draft`、`--update-draft-media-id` 和 `--publish` 默认都要求显式添加 `--confirm-figure-crops`。不推荐使用 `--skip-figure-review`；只有在确认没有图片风险时才使用。

脚本会执行：

1. 获取 `access_token`。
2. 上传封面为永久素材，得到 `thumb_media_id`；默认封面为本次输出目录的 `title_shot.png`，也可用 `--cover ".\cover.png"` 覆盖。
3. 上传正文中的本地图片，替换为微信图片 URL。
4. 调用 `/cgi-bin/draft/add` 创建草稿。

#### 微信中文编码规则

为避免公众号草稿箱出现中文乱码，所有微信草稿、发布等 JSON 请求必须使用脚本中的 `post_wechat_json()`：

```python
body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
headers = {"Content-Type": "application/json; charset=utf-8"}
```

不要直接用 `requests.post(..., json=payload)` 调用微信草稿接口；该写法可能让微信后台把中文内容按错误编码显示为乱码。读取微信返回内容时，也优先用 `resp.content.decode("utf-8")` 后再 `json.loads()`，不要依赖 `resp.json()` 自动猜测 `text/plain` 响应编码。

#### 中文文本写入与乱码防护

项目产物包含大量中文，main agent 或 subagent 修改 `article.json`、`article.md`、`article_wechat.html`、提示词、配置、主控文档等文本文件时，必须避免通过 Windows 命令行管道传递中文源码或中文 literal。

- 禁止使用 PowerShell here-string、`echo`、管道或重定向把含中文的内联 Python/脚本片段传给解释器后再写入文件，例如 `@'...中文...'@ | python -`。这类路径可能在 Windows 代码页转换时把中文替换成 `?`，导致本地 JSON/HTML 已经被污染，再被正常 UTF-8 推送到公众号草稿箱。
- 含中文内容的人工修正优先使用 `apply_patch` 直接编辑 UTF-8 文件；如必须运行脚本批量修正，脚本中不要内嵌中文正文，而应从已存在的 UTF-8 文件读取替换内容，或先用可靠的 UTF-8 文件方式保存脚本后再执行。
- 不要用 `Set-Content`、`Out-File`、`>`、`>>`、`echo` 等默认编码不明确的方式写入中文项目文件；确需使用 PowerShell 写文本时必须显式指定 `-Encoding UTF8`，并在写入后立即读取核验。
- 推送或更新微信草稿前，main agent 必须检查本次输出目录中的 `article.json`、`article.md`、`article_wechat.html` 和 `article_wechat_uploaded.html`，确认不存在连续问号或替换字符，例如用 `rg -n "\?{2,}|�" <文件列表>`。如命中，必须先修复本地文件并重新渲染，禁止继续调用 `--push-draft`、`--update-draft-media-id` 或 `--publish`。
- 若草稿箱出现乱码，应先检查本地 `article.json` 和 `article_wechat_uploaded.html` 是否已乱码；只有本地文件正常时，才继续排查微信接口编码或后台展示问题。

### 7. 自动提交发布

仅在你明确加 `--publish` 时才会调用：

```powershell
python .\wechat_article_workflow.py ".\paper.pdf" `
  --source-url "https://doi.org/..." `
  --publish
```

注意：微信官方文档显示，发布接口 `/cgi-bin/freepublish/submit` 对公众号是“仅认证”，服务号可用；并且 2025 年 7 月起，个人主体账号、企业主体未认证账号及不支持认证的账号会被回收发布相关接口权限。即使接口返回成功，也只是提交发布任务成功，不代表最终发布完成，还可能因原创声明、平台审核等失败。

因此建议长期采用：

```text
自动解析 PDF -> main agent 撰写正文与图片裁剪 subagent 并行 -> main agent 复核图片和正文 -> 自动进草稿箱 -> 人工预览和修改 -> 手动发布
```

## 项目文件

```text
config.example.yaml                 配置样例
Prompt_article_interpretation.md     AI 解读提示词
wechat_article_workflow.py           本地 CLI 工作流
README.md                           给仓库使用者的安装、配置与运行说明
AGENTS.md                           本项目主控说明和协作规则
outputs/                             输出目录，每次运行直接生成一个时间戳子目录
```

## 微信接口依据

- 草稿箱：官方文档列出 `/cgi-bin/draft/add`、`/cgi-bin/draft/update`、`/cgi-bin/draft/batchget` 等草稿管理接口。
- 新增草稿：`title`、`author`、`digest`、`content`、`content_source_url`、`thumb_media_id`、`need_open_comment`、`only_fans_can_comment` 是核心字段；`content_source_url` 就是点击“阅读原文”后的 URL。
- 素材管理：封面图使用永久素材 `/cgi-bin/material/add_material`；正文图片使用 `/cgi-bin/media/uploadimg`。
- 发布能力：`/cgi-bin/freepublish/submit` 用于将草稿提交发布，但账号权限和审核结果会影响最终发布。

## 后续可增强

- 加入 DOI/Crossref 自动补全引用。
- 加入 OCR 处理扫描版论文。
- 加入 HTML 预览截图检查。
- 如需要更强品牌统一性，可在默认 `title_shot.png` 封面之外建立固定封面模板。
- 加入 Zotero/文献库同步。
- 对同一篇论文输出“短版”和“长版”两种公众号稿。
