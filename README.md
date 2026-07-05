# 微信公众号论文解读自动化工作流

这个仓库用于把单篇论文 PDF 自动处理成微信公众号科研解读稿：抽取 PDF 文本和题图、生成中文结构化解读、渲染公众号 HTML、生成 Figure 裁剪核查包，并可选调用微信公众号接口创建或更新草稿。

仓库不包含论文 PDF、运行输出、微信草稿响应或本机密钥。使用者需要提供自己的 PDF 和 API key。

## 功能

- 从论文 PDF 抽取正文、首页题名区域截图和正文 Figure。
- 调用 DeepSeek、豆包/火山方舟或 OpenAI 生成中文论文解读 JSON。
- 输出 `article.md`、`article.json`、`article_wechat.html` 和 5 个候选标题。
- 生成 `figure_crop_review.html`、`figures_contact.png`、`figure_pages_contact.png`，用于推送前核查图片裁剪。
- 可选上传封面和正文图片，并创建、更新或提交发布微信公众号草稿。

## 环境准备

建议使用 Python 3.11 或更新版本。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS/Linux 可使用：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 配置密钥

把 `.env.example` 作为模板，在本地创建 `.env.local`，填入需要的密钥。`.env.local` 已被 `.gitignore` 忽略，不要提交到 GitHub。

```text
DEEPSEEK_API_KEY=你的 DeepSeek API Key
ARK_API_KEY=你的火山方舟 API Key
OPENAI_API_KEY=你的 OpenAI API Key
OPENAI_MODEL=可选 OpenAI 模型名
WECHAT_APPID=你的公众号 AppID
WECHAT_APPSECRET=你的公众号 AppSecret
```

默认配置文件是 `config.example.yaml`，默认 AI 后端为 DeepSeek。若想长期使用 DeepSeek V4 Pro，可用 `--config config.deepseek-v4-pro.yaml`。

## 基本使用

只生成文章和核查包，不推送公众号草稿：

```powershell
python .\wechat_article_workflow.py ".\paper.pdf" --source-url "https://doi.org/..." --note "我想重点评论机制证据是否充分"
```

如果还没有 AI key，可先生成占位稿和完整提示词包：

```powershell
python .\wechat_article_workflow.py ".\paper.pdf" --source-url "https://doi.org/..." --no-ai
```

临时切换 AI 后端：

```powershell
python .\wechat_article_workflow.py ".\paper.pdf" --provider doubao
python .\wechat_article_workflow.py ".\paper.pdf" --provider openai
```

每次运行会在 `outputs/<时间戳_论文名>/` 下生成结果。重点查看：

- `article.md`：便于人工修改的 Markdown 稿。
- `article_wechat.html`：可复制到公众号编辑器，或用于 API 草稿箱。
- `article.json`：结构化文章数据，可用于二次渲染。
- `title_candidates.txt`：5 个候选标题。
- `figure_crop_review.html`：逐图核查页面。
- `figures_contact.png`：正文 Figure 总览。
- `figure_pages_contact.png`：PDF 来源页对照。

## 推送微信公众号草稿

推荐先生成文章和图片核查包，确认 Figure 裁剪正确后，再从同一个输出目录创建草稿：

```powershell
python .\wechat_article_workflow.py `
  --push-output-dir ".\outputs\<本次输出目录>" `
  --confirm-figure-crops `
  --push-draft
```

更新已有草稿：

```powershell
python .\wechat_article_workflow.py `
  --push-output-dir ".\outputs\<本次输出目录>" `
  --confirm-figure-crops `
  --update-draft-media-id "已有media_id"
```

只有在明确要提交发布任务时才使用：

```powershell
python .\wechat_article_workflow.py `
  --push-output-dir ".\outputs\<本次输出目录>" `
  --confirm-figure-crops `
  --publish
```

## 输出和隐私

以下内容默认不会提交到仓库：

- `*.pdf`：论文 PDF 通常受版权或授权限制。
- `outputs/`：运行产物、图片、草稿响应和中间文件。
- `.env.local`、`.env.*`：本机 API key 和私有配置。
- `.venv/`、`__pycache__/`：本地环境和缓存。

## 文件说明

- `wechat_article_workflow.py`：主 CLI 工作流。
- `config.example.yaml`：公开配置样例。
- `config.deepseek-v4-pro.yaml`：DeepSeek V4 Pro 配置样例。
- `Prompt_article_interpretation.md`：AI 论文解读提示词。
- `Prompt_Start_the_workflow.md`：面向 agent 的启动提示。
- `AGENTS.md`：项目主控说明和协作规则。
