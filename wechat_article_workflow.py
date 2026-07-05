from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import fitz
import requests
import yaml


ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = ROOT / "config.example.yaml"
LOCAL_ENV = ROOT / ".env.local"
OPENAI_COMPATIBLE_PROVIDER_DEFAULTS = {
    "deepseek": {
        "api_key_env": "DEEPSEEK_API_KEY",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-v4-flash",
        "response_format_json": True,
    },
    "doubao": {
        "api_key_env": "ARK_API_KEY",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-seed-2-0-pro-260215",
        "response_format_json": False,
    },
}
HTML_FONT_FAMILY = "Helvetica, Arial, 'Microsoft YaHei', 'PingFang SC', sans-serif"
HTML_LINE_HEIGHT = "1.6"
FORBIDDEN_REPLACEMENTS = {
    "边界": "限制",
}

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


def load_local_env(path: Path = LOCAL_ENV) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_config(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def slugify(value: str, max_len: int = 70) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    value = re.sub(r"\s+", "_", value).strip("._ ")
    return value[:max_len] or "article"


def ensure_output_dir(pdf_path: Path) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = ROOT / "outputs" / f"{stamp}_{slugify(pdf_path.stem)}"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def extract_pdf(pdf_path: Path, out_dir: Path) -> dict[str, Any]:
    doc = fitz.open(pdf_path)
    text_parts: list[str] = []
    page_char_counts: list[int] = []
    for i, page in enumerate(doc):
        text = page.get_text("text") or ""
        page_char_counts.append(len(text.strip()))
        text_parts.append(f"\n\n===== Page {i + 1} =====\n{text.strip()}")

    full_text = "".join(text_parts).strip()
    (out_dir / "extracted_text.txt").write_text(full_text, encoding="utf-8")

    title_shot = out_dir / "title_shot.png"
    if doc.page_count:
        page = doc[0]
        rect = page.rect
        crop = fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rect.height * 0.38)
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=crop, alpha=False)
        pix.save(title_shot)

    figures = extract_body_figures(doc, out_dir, render_images=False)

    metadata = {
        "pdf_name": pdf_path.name,
        "page_count": doc.page_count,
        "metadata": {k: v for k, v in doc.metadata.items() if v},
        "text_chars": len(full_text),
        "page_char_counts": page_char_counts,
        "title_shot": title_shot.name if title_shot.exists() else "",
        "figures": figures,
        "text_quality": "ok" if len(full_text) >= 3000 else "low_or_image_pdf",
    }
    (out_dir / "pdf_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return metadata


def render_image_contact_sheet(
    items: list[tuple[str, Path]],
    out_path: Path,
    thumb_size: tuple[int, int] = (460, 320),
    columns: int = 2,
) -> str:
    if not items:
        return ""

    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError("生成图片裁剪核查图需要 Pillow：pip install pillow") from exc

    tile_width = thumb_size[0] + 40
    tile_height = thumb_size[1] + 62
    rows = math.ceil(len(items) / columns)
    sheet = Image.new("RGB", (tile_width * columns, tile_height * rows), "white")

    for idx, (label, path) in enumerate(items):
        tile = Image.new("RGB", (tile_width, tile_height), "white")
        draw = ImageDraw.Draw(tile)
        draw.text((10, 10), label, fill=(0, 0, 0))
        if path.exists():
            image = Image.open(path).convert("RGB")
            image.thumbnail(thumb_size)
            x = (tile_width - image.width) // 2
            y = 44 + (thumb_size[1] - image.height) // 2
            tile.paste(image, (x, y))
        else:
            draw.text((10, 48), f"缺少图片：{path.name}", fill=(180, 0, 0))
        sheet.paste(tile, ((idx % columns) * tile_width, (idx // columns) * tile_height))

    sheet.save(out_path)
    return out_path.name


def render_figure_pages_contact_sheet(
    pdf_path: Path | None,
    figures: list[dict[str, Any]],
    out_dir: Path,
) -> str:
    if pdf_path is None or not pdf_path.exists() or not figures:
        return ""

    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError("生成图片裁剪核查图需要 Pillow：pip install pillow") from exc

    page_numbers = sorted(
        {
            int(figure.get("page", 0))
            for figure in figures
            if str(figure.get("page", "")).isdigit()
        }
    )
    if not page_numbers:
        return ""

    doc = fitz.open(pdf_path)
    tile_width = 500
    tile_height = 720
    columns = 2
    rows = math.ceil(len(page_numbers) / columns)
    sheet = Image.new("RGB", (tile_width * columns, tile_height * rows), "white")

    for idx, page_number in enumerate(page_numbers):
        tile = Image.new("RGB", (tile_width, tile_height), "white")
        draw = ImageDraw.Draw(tile)
        draw.text((10, 10), f"PDF page {page_number}", fill=(0, 0, 0))
        if 1 <= page_number <= doc.page_count:
            page = doc[page_number - 1]
            pix = page.get_pixmap(matrix=fitz.Matrix(0.85, 0.85), alpha=False)
            image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            image.thumbnail((480, 670))
            tile.paste(image, ((tile_width - image.width) // 2, 40))
        else:
            draw.text((10, 48), "页码超出 PDF 范围", fill=(180, 0, 0))
        sheet.paste(tile, ((idx % columns) * tile_width, (idx // columns) * tile_height))

    out_path = out_dir / "figure_pages_contact.png"
    sheet.save(out_path)
    return out_path.name


def render_figure_page_overlays(
    pdf_path: Path | None,
    figures: list[dict[str, Any]],
    out_dir: Path,
) -> dict[int, str]:
    if pdf_path is None or not pdf_path.exists() or not figures:
        return {}

    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError("生成图片裁剪核查图需要 Pillow：pip install pillow") from exc

    figures_by_page: dict[int, list[dict[str, Any]]] = {}
    for figure in figures:
        page_raw = figure.get("page", "")
        if not str(page_raw).isdigit():
            continue
        bbox = figure.get("bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            continue
        figures_by_page.setdefault(int(page_raw), []).append(figure)

    if not figures_by_page:
        return {}

    review_dir = out_dir / "figure_review_pages"
    review_dir.mkdir(exist_ok=True)
    doc = fitz.open(pdf_path)
    scale = 1.4
    outputs: dict[int, str] = {}
    for page_number, page_figures in sorted(figures_by_page.items()):
        if not 1 <= page_number <= doc.page_count:
            continue
        page = doc[page_number - 1]
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        draw = ImageDraw.Draw(image)
        for figure in page_figures:
            bbox = [float(value) * scale for value in figure["bbox"]]
            draw.rectangle(bbox, outline=(220, 40, 40), width=5)
            label = str(figure.get("figure_id", "Figure"))
            text_pos = (bbox[0] + 6, max(0, bbox[1] - 24))
            draw.rectangle(
                (text_pos[0] - 3, text_pos[1] - 2, text_pos[0] + 120, text_pos[1] + 20),
                fill=(255, 255, 255),
            )
            draw.text(text_pos, label, fill=(180, 0, 0))
        rel_path = Path("figure_review_pages") / f"page_{page_number}_crop_boxes.png"
        image.save(out_dir / rel_path)
        outputs[page_number] = rel_path.as_posix()
    return outputs


def write_figure_crop_review_html(
    out_dir: Path,
    figures: list[dict[str, Any]],
    page_overlays: dict[int, str],
) -> str:
    if not figures:
        return ""

    rows: list[str] = []
    for figure in figures:
        image = str(figure.get("image", ""))
        page = int(figure.get("page", 0) or 0)
        bbox = figure.get("bbox", "")
        image_path = out_dir / image
        dimensions = ""
        if image_path.exists():
            try:
                from PIL import Image

                with Image.open(image_path) as im:
                    dimensions = f"{im.width} x {im.height}px"
            except ImportError:
                dimensions = ""
        page_overlay = page_overlays.get(page, "")
        caption = html_escape(str(figure.get("caption_en", ""))[:360])
        bbox_text = html_escape(json.dumps(bbox, ensure_ascii=False))
        source_cell = (
            f'<img src="{html_escape(page_overlay)}" style="max-width: 100%; height: auto;" />'
            if page_overlay
            else "无来源页框选图；请人工打开 PDF 对照。"
        )
        rows.append(
            "\n".join(
                [
                    "<tr>",
                    "<td>",
                    f"<h3>{html_escape(figure.get('figure_id', 'Figure'))}</h3>",
                    f"<p>PDF page: {page}<br />bbox: {bbox_text}<br />crop: {html_escape(image)}<br />size: {html_escape(dimensions)}</p>",
                    f"<p>{caption}</p>",
                    "</td>",
                    f'<td>{source_cell}</td>',
                    f'<td><img src="{html_escape(image)}" style="max-width: 100%; height: auto;" /></td>',
                    "</tr>",
                ]
            )
        )

    html = "\n".join(
        [
            "<!doctype html>",
            '<html lang="zh-CN">',
            "<head>",
            '<meta charset="utf-8" />',
            "<title>Figure 裁剪核查</title>",
            "<style>",
            "body{font-family:Arial,'Microsoft YaHei',sans-serif;margin:24px;color:#222;}",
            "table{border-collapse:collapse;width:100%;table-layout:fixed;}",
            "th,td{border:1px solid #ddd;padding:10px;vertical-align:top;}",
            "th{background:#f5f8fb;}",
            "td:nth-child(1){width:22%;}td:nth-child(2),td:nth-child(3){width:39%;}",
            "h1{font-size:22px;}h3{margin:0 0 8px;font-size:16px;}",
            "p{font-size:13px;line-height:1.5;}",
            "</style>",
            "</head>",
            "<body>",
            "<h1>Figure 裁剪核查</h1>",
            "<p>左列是元数据，中列是 PDF 原页红框位置，右列是最终写入公众号正文的 crop。请确认每张图完整、页码正确，且未误裁正文栏、英文图注或局部 panel。</p>",
            "<table>",
            "<thead><tr><th>Figure</th><th>PDF 原页裁剪框</th><th>最终 crop</th></tr></thead>",
            "<tbody>",
            "\n".join(rows),
            "</tbody>",
            "</table>",
            "</body>",
            "</html>",
        ]
    )
    out_path = out_dir / "figure_crop_review.html"
    out_path.write_text(html, encoding="utf-8")
    return out_path.name


def write_figure_review_checklist(
    out_dir: Path,
    figures: list[dict[str, Any]],
    figures_contact: str,
    pages_contact: str,
) -> str:
    checklist = out_dir / "figure_review_checklist.md"
    lines = [
        "# Figure 裁剪核查清单",
        "",
        "推送公众号草稿前必须核查正文 Figure 是否裁剪正确。正式工作流启动后，应尽早拉起单独的图片裁剪 subagent，与 main agent 撰写正文并行，避免正文栏、英文图注、局部 panel 或错误页面被上传。",
        "",
        "subagent 只负责图片裁剪与图片 QA，不负责改稿、不调用 AI 写作、不调用微信接口；main agent 必须复核 subagent 产出的图片后，才能添加 `--confirm-figure-crops`。",
        "",
        "## 需要查看的文件",
        "",
    ]
    if figures_contact:
        lines.append(f"- 当前正文图总览：`{figures_contact}`")
    if pages_contact:
        lines.append(f"- PDF 来源页对照：`{pages_contact}`")
    lines.append("- 逐图核查页面：`figure_crop_review.html`")
    lines += [
        "- 正文 Figure 原图目录：`figures/`",
        "",
        "## 核查项目",
        "",
        "1. 每张图是否来自正确的 Figure 编号和 PDF 页码。",
        "2. 是否包含完整图体和所有必要 panel，例如 a/b/c/d。",
        "3. 是否误裁入正文栏、页眉页脚、英文图注或参考文字。",
        "4. 是否只裁到局部 panel，漏掉同一 Figure 的其它部分。",
        "5. 图像分辨率是否足够，坐标轴、标签和关键标注是否可读。",
        "",
        "## 修正方式",
        "",
        "如发现错误，重新裁图后用同名文件覆盖 `figures/figure_N_page_M.png`，再重新生成 HTML 并推送已有输出目录：",
        "",
        "```powershell",
        "python .\\wechat_article_workflow.py --push-output-dir \"outputs\\本次输出目录\" --confirm-figure-crops --push-draft",
        "```",
        "",
        "如果是更新已有草稿：",
        "",
        "```powershell",
        "python .\\wechat_article_workflow.py --push-output-dir \"outputs\\本次输出目录\" --confirm-figure-crops --update-draft-media-id \"已有media_id\"",
        "```",
        "",
        "不推荐使用 `--skip-figure-review`；只有在确认没有正文 Figure 或明确接受图片风险时才使用。",
        "",
        "## 本次提取的 Figure",
        "",
    ]
    for figure in figures:
        lines.append(
            f"- {figure.get('figure_id', 'Figure')} | page {figure.get('page', '')} | `{figure.get('image', '')}`"
        )
    checklist.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return checklist.name


def generate_figure_review_assets(
    pdf_path: Path | None,
    out_dir: Path,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    figures = [figure for figure in metadata.get("figures", []) or [] if figure.get("image")]
    assets: dict[str, Any] = {
        "required_before_push": bool(figures),
        "figure_count": len(figures),
        "review_html": "",
        "figures_contact": "",
        "figure_pages_contact": "",
        "figure_page_overlays": {},
        "checklist": "",
    }
    if not figures:
        (out_dir / "figure_review_manifest.json").write_text(
            json.dumps(assets, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return assets

    figure_items = [
        (
            f"{figure.get('figure_id', 'Figure')} | page {figure.get('page', '')} | {figure.get('image', '')}",
            out_dir / str(figure.get("image", "")),
        )
        for figure in figures
    ]
    assets["figures_contact"] = render_image_contact_sheet(
        figure_items,
        out_dir / "figures_contact.png",
    )
    assets["figure_pages_contact"] = render_figure_pages_contact_sheet(pdf_path, figures, out_dir)
    page_overlays = render_figure_page_overlays(pdf_path, figures, out_dir)
    assets["figure_page_overlays"] = page_overlays
    assets["review_html"] = write_figure_crop_review_html(out_dir, figures, page_overlays)
    assets["checklist"] = write_figure_review_checklist(
        out_dir,
        figures,
        assets["figures_contact"],
        assets["figure_pages_contact"],
    )
    (out_dir / "figure_review_manifest.json").write_text(
        json.dumps(assets, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return assets


def clean_figure_caption(caption: str) -> str:
    caption = re.sub(r"\s+", " ", caption).strip()
    caption = re.split(r"\s+(?:Analytical Chemistry|https://doi\.org|Anal\. Chem\.)", caption)[0]
    return caption.strip()


def caption_rect_for_number(page: fitz.Page, number: str) -> fitz.Rect | None:
    candidates: list[fitz.Rect] = []
    for needle in (
        f"FIGURE {number}",
        f"Figure {number}",
        f"Fig. {number}",
        f"Fig {number}",
    ):
        candidates.extend(page.search_for(needle))
    if not candidates:
        return None

    page_rect = page.rect
    likely_captions = [
        rect
        for rect in candidates
        if rect.y0 > page_rect.y0 + page_rect.height * 0.35
        and rect.x0 < page_rect.x0 + page_rect.width * 0.35
    ]
    candidates = likely_captions or candidates
    return max(candidates, key=lambda rect: (rect.y0, -rect.x0))


def figure_clip_rect(page: fitz.Page, caption_rect: fitz.Rect) -> fitz.Rect | None:
    image_bboxes = [
        fitz.Rect(b["bbox"])
        for b in page.get_text("dict").get("blocks", [])
        if b.get("type") == 1
    ]
    image_bboxes = [
        bbox
        for bbox in image_bboxes
        if bbox.width >= 80 and bbox.height >= 80 and bbox.y0 < caption_rect.y0
    ]
    above_caption = [bbox for bbox in image_bboxes if bbox.y1 <= caption_rect.y0 + 12]
    if above_caption:
        return min(
            above_caption,
            key=lambda bbox: (abs(caption_rect.y0 - bbox.y1), -bbox.width * bbox.height),
        )
    if image_bboxes:
        return max(image_bboxes, key=lambda bbox: bbox.width * bbox.height)

    page_rect = page.rect
    top = page_rect.y0 + 36
    bottom = caption_rect.y0 - 8
    if bottom - top < 100:
        return None
    return fitz.Rect(page_rect.x0 + 38, top, page_rect.x1 - 38, bottom)


def extract_body_figures(
    doc: fitz.Document,
    out_dir: Path,
    render_images: bool = True,
) -> list[dict[str, Any]]:
    figures_dir = out_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    figures: list[dict[str, Any]] = []
    seen: set[str] = set()

    for page_index, page in enumerate(doc):
        # Page 1 often contains the journal TOC/graphical abstract; skip it by default.
        if page_index == 0:
            continue

        text = page.get_text("text") or ""
        caption_matches = list(
            re.finditer(r"(?m)^\s*(?:Figure|FIGURE|Fig\.?)\s+(\d+)\b", text)
        )
        if not caption_matches:
            continue

        for number in sorted({match.group(1) for match in caption_matches}, key=int):
            figure_id = f"Figure {number}"
            if figure_id in seen:
                continue
            caption_rect = caption_rect_for_number(page, number)
            if caption_rect is None:
                continue
            bbox = figure_clip_rect(page, caption_rect)
            if bbox is None:
                continue
            seen.add(figure_id)

            number_matches = [match for match in caption_matches if match.group(1) == number]
            match = number_matches[-1]
            next_caption_start = next(
                (
                    candidate.start()
                    for candidate in caption_matches
                    if candidate.start() > match.start()
                ),
                None,
            )
            next_match = re.search(r"\n[A-Z][A-Za-z ,;:()\\-]{6,}\n", text[match.end() :])
            end_candidates = [min(len(text), match.start() + 900)]
            if next_caption_start is not None:
                end_candidates.append(next_caption_start)
            if next_match:
                end_candidates.append(match.end() + next_match.start())
            end = min(end_candidates)
            caption_en = clean_figure_caption(text[match.start() : end])

            rel_path = Path("figures") / f"figure_{number}_page_{page_index + 1}.png"
            if render_images:
                pix = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), clip=bbox, alpha=False)
                pix.save(out_dir / rel_path)
            figures.append(
                {
                    "figure_id": figure_id,
                    "number": int(number),
                    "page": page_index + 1,
                    "image": rel_path.as_posix(),
                    "bbox": [
                        round(float(bbox.x0), 2),
                        round(float(bbox.y0), 2),
                        round(float(bbox.x1), 2),
                        round(float(bbox.y1), 2),
                    ],
                    "caption_en": caption_en,
                }
            )

    figures.sort(key=lambda item: item["number"])
    return figures


def render_body_figure_images(
    pdf_path: Path,
    out_dir: Path,
    figures: list[dict[str, Any]],
) -> None:
    if not figures:
        return

    (out_dir / "figures").mkdir(parents=True, exist_ok=True)
    doc = fitz.open(pdf_path)
    try:
        for figure in figures:
            image = str(figure.get("image", ""))
            bbox_raw = figure.get("bbox")
            page_number = int(figure.get("page", 0) or 0)
            if not image or not isinstance(bbox_raw, list) or len(bbox_raw) != 4:
                continue
            if not 1 <= page_number <= doc.page_count:
                continue
            bbox = fitz.Rect(*[float(value) for value in bbox_raw])
            page = doc[page_number - 1]
            pix = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), clip=bbox, alpha=False)
            image_path = out_dir / image
            image_path.parent.mkdir(parents=True, exist_ok=True)
            pix.save(image_path)
    finally:
        doc.close()


def render_figures_and_review_assets(
    pdf_path: Path,
    out_dir: Path,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    figures = [figure for figure in metadata.get("figures", []) or [] if figure.get("image")]
    render_body_figure_images(pdf_path, out_dir, figures)
    return generate_figure_review_assets(pdf_path, out_dir, metadata)


def read_prompt(config: dict[str, Any]) -> str:
    prompt_file = ROOT / config["ai"].get("prompt_file", "Prompt_article_interpretation.md")
    return prompt_file.read_text(encoding="utf-8")


def build_ai_instruction(
    config: dict[str, Any],
    pdf_path: Path,
    metadata: dict[str, Any],
    source_url: str,
    user_note: str,
) -> str:
    channel = config.get("channel", {})
    base_prompt = read_prompt(config)
    figure_lines = []
    for figure in metadata.get("figures", []):
        figure_lines.append(f"- {figure.get('figure_id')}: {figure.get('caption_en', '')}")

    return "\n\n".join(
        [
            base_prompt,
            "# 本次任务参数",
            f"- 公众号名称：{channel.get('name', '环境分析化学')}",
            f"- 作者署名：{channel.get('author', '')}",
            f"- PDF 文件名：{pdf_path.name}",
            f"- 页数：{metadata.get('page_count')}",
            f"- 文本抽取质量：{metadata.get('text_quality')}",
            f"- 用户提供的原文链接：{source_url or '未提供'}",
            f"- 用户个人评论或关注点：{user_note or '未提供'}",
            "- 已提取的正文 Figure（不含 TOC）：",
            "\n".join(figure_lines) if figure_lines else "未提取到正文 Figure",
            "",
            "请直接返回符合要求的 JSON 对象。",
        ]
    )


def call_openai_pdf(
    config: dict[str, Any],
    pdf_path: Path,
    instruction: str,
) -> dict[str, Any]:
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise RuntimeError("未安装 openai Python SDK。") from exc

    client = OpenAI()
    with pdf_path.open("rb") as f:
        uploaded = client.files.create(file=f, purpose="user_data")

    model = os.getenv("OPENAI_MODEL") or config.get("ai", {}).get("model", "gpt-5.5")
    response = client.responses.create(
        model=model,
        input=[
            {
                "role": "user",
                "content": [
                    {"type": "input_file", "file_id": uploaded.id},
                    {"type": "input_text", "text": instruction},
                ],
            }
        ],
    )
    text = getattr(response, "output_text", "") or ""
    return parse_json_object(text)


def call_openai_compatible_text(
    config: dict[str, Any],
    extracted_text: str,
    instruction: str,
    metadata: dict[str, Any],
    provider: str,
    extra_user_instructions: str = "",
    include_pdf_context: bool = True,
) -> dict[str, Any]:
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise RuntimeError("未安装 openai Python SDK。") from exc

    if include_pdf_context and len(extracted_text.strip()) < 1000:
        raise RuntimeError(
            f"{provider} 文本接口无法直接读取图片型 PDF；当前 PDF 文本层过少，"
            "请提供可复制文本的论文 PDF，或先做 OCR。"
        )

    provider_defaults = OPENAI_COMPATIBLE_PROVIDER_DEFAULTS.get(provider, {})
    ai_cfg = config.get("ai", {})
    config_provider = str(ai_cfg.get("provider", provider)).lower()
    provider_config_active = config_provider == provider
    api_key_env = (
        ai_cfg.get("api_key_env") if provider_config_active else None
    ) or provider_defaults.get("api_key_env", "")
    api_key = os.getenv(api_key_env) if api_key_env else ""
    if not api_key:
        raise RuntimeError(f"缺少 {api_key_env} 环境变量。")

    client = OpenAI(
        api_key=api_key,
        base_url=(
            ai_cfg.get("base_url") if provider_config_active else None
        ) or provider_defaults.get("base_url"),
    )
    user_content_parts = [instruction]
    if extra_user_instructions.strip():
        user_content_parts.extend(
            [
                "# 自动校验后的返工要求",
                extra_user_instructions.strip(),
            ]
        )
    if include_pdf_context:
        max_chars = int(ai_cfg.get("max_input_chars", 350000))
        trimmed_text = extracted_text[:max_chars]
        if len(extracted_text) > max_chars:
            trimmed_text += "\n\n[提示：论文文本因长度限制已截断，请优先基于已给文本输出，并在 citation 中标记需要核对。]"
        user_content_parts.extend(
            [
                "# PDF 抽取元数据",
                json.dumps(metadata, ensure_ascii=False, indent=2),
                "# 论文全文文本抽取",
                trimmed_text,
            ]
        )

    request_kwargs = {
        "model": (
            ai_cfg.get("model") if provider_config_active else None
        ) or provider_defaults.get("model"),
        "temperature": float(ai_cfg.get("temperature", 0.2)),
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是严谨的环境分析化学论文解读助手。必须返回合法 JSON，"
                    "不得编造论文中没有证据的信息。"
                ),
            },
            {
                "role": "user",
                "content": "\n\n".join(user_content_parts),
            },
        ],
    }
    response_format_json = (
        ai_cfg.get("response_format_json")
        if provider_config_active and "response_format_json" in ai_cfg
        else provider_defaults.get("response_format_json", True)
    )
    if response_format_json:
        request_kwargs["response_format"] = {"type": "json_object"}

    response = client.chat.completions.create(**request_kwargs)
    content = response.choices[0].message.content or ""
    return parse_json_object(content)


def call_deepseek_text(
    config: dict[str, Any],
    extracted_text: str,
    instruction: str,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    return call_openai_compatible_text(config, extracted_text, instruction, metadata, "deepseek")


def call_ai(
    config: dict[str, Any],
    pdf_path: Path,
    out_dir: Path,
    instruction: str,
    metadata: dict[str, Any],
    provider_override: str | None = None,
) -> dict[str, Any]:
    provider = (provider_override or config.get("ai", {}).get("provider", "deepseek")).lower()
    if provider == "openai":
        if not os.getenv("OPENAI_API_KEY"):
            raise RuntimeError("缺少 OPENAI_API_KEY 环境变量。")
        return call_openai_pdf(config, pdf_path, instruction)
    if provider in {"deepseek", "doubao"}:
        extracted_text = (out_dir / "extracted_text.txt").read_text(encoding="utf-8")
        return call_openai_compatible_text(config, extracted_text, instruction, metadata, provider)
    raise RuntimeError(f"不支持的 AI provider：{provider}")


def parse_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?", "", cleaned, flags=re.I).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.S)
        if match:
            return json.loads(match.group(0))
        raise


def placeholder_article(
    config: dict[str, Any],
    pdf_path: Path,
    source_url: str,
    user_note: str,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    journal_guess = pdf_path.stem.split("_", 1)[0] if "_" in pdf_path.stem else ""
    title = pdf_path.stem.split("_", 1)[-1]
    return {
        "title_cn": f"{journal_guess}|{title}" if journal_guess else title,
        "title_candidates": [
            f"{journal_guess} | {title}" if journal_guess else title,
        ],
        "journal": journal_guess,
        "paper_title": "待 AI 读取 PDF 后补全",
        "authors": "待核对",
        "year": "",
        "doi": "",
        "source_url": source_url,
        "citation": "完整引用格式待 AI 读取论文元数据后补全。",
        "digest": "这是一篇待 AI 解读的环境分析化学论文草稿。",
        "lead_paragraphs": [
            "这里将放置论文问题背景和研究对象的导入解读。",
            "这里将说明这项工作对环境分析化学、污染控制或界面过程研究的意义。",
        ],
        "sections": [
            {
                "heading": "这篇文章想解决什么问题？",
                "paragraphs": ["待 AI 根据全文补全研究问题、已有认知缺口和文章切入点。"],
            },
            {
                "heading": "作者如何设计实验？",
                "paragraphs": ["待 AI 根据方法、图表和补充信息补全实验设计。"],
            },
            {
            "heading": "文章得到了什么主要结论？",
            "paragraphs": ["待 AI 根据结果和讨论补全核心发现。"],
            },
        ],
        "comments": {
            "intro": user_note or "这里留给 Xiangyu 写自己的判断和评论。",
            "points": ["证据强弱、方法限制和后续验证实验待补充。"],
        },
        "figure_captions": [],
        "keywords": [],
        "_metadata": metadata,
    }


def sanitize_forbidden_terms(value: Any) -> Any:
    if isinstance(value, str):
        for old, new in FORBIDDEN_REPLACEMENTS.items():
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [sanitize_forbidden_terms(item) for item in value]
    if isinstance(value, dict):
        return {key: sanitize_forbidden_terms(val) for key, val in value.items()}
    return value


def normalize_article(article: dict[str, Any], config: dict[str, Any], source_url: str) -> dict[str, Any]:
    article = sanitize_forbidden_terms(article)
    article.setdefault("lead_paragraphs", [])
    article.setdefault("sections", [])
    if "comments" not in article:
        article["comments"] = article.get("note", {"intro": "", "points": []})
    article.setdefault("comments", {"intro": "", "points": []})
    article.setdefault("citation", "")
    if source_url and not article.get("source_url"):
        article["source_url"] = source_url
    else:
        article.setdefault("source_url", source_url or "")
    article.setdefault("figure_captions", [])
    for item in article.get("figure_captions", []) or []:
        figure_id = str(item.get("figure_id", "")).strip()
        caption = str(item.get("caption_cn", "")).strip()
        if figure_id and caption:
            item["caption_cn"] = normalize_figure_caption(caption, {"figure_id": figure_id})

    article_cfg = config.get("article", {})
    max_chars = int(article_cfg.get("max_wechat_title_chars", 64))
    max_title_bytes_raw = article_cfg.get("max_wechat_title_bytes")
    max_title_bytes = (
        int(max_title_bytes_raw)
        if max_title_bytes_raw not in (None, "", 0, "0")
        else None
    )
    article["title_candidates"] = normalize_title_candidates(article, max_chars, max_title_bytes)
    article["title_cn"] = article["title_candidates"][0]
    article["digest"] = article["title_cn"]
    return article


def config_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = str(value).strip().lower()
    if not normalized:
        return default
    return normalized not in {"0", "false", "no", "off", "否"}


def paragraph_length_settings(config: dict[str, Any]) -> tuple[bool, int, int, int]:
    article_cfg = config.get("article", {})
    enabled = config_bool(article_cfg.get("enforce_paragraph_length"), True)
    min_chars = int(article_cfg.get("paragraph_min_chars", 250))
    max_chars = int(article_cfg.get("paragraph_max_chars", 350))
    retries = int(article_cfg.get("paragraph_validation_retries", 2))
    if min_chars <= 0 or max_chars < min_chars:
        raise RuntimeError("段落字数配置无效：paragraph_min_chars / paragraph_max_chars。")
    return enabled, min_chars, max_chars, max(retries, 0)


def paragraph_repair_min_ratio(config: dict[str, Any]) -> float:
    raw = config.get("article", {}).get("paragraph_repair_min_ratio", 0.8)
    try:
        ratio = float(raw)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("段落返工阈值配置无效：paragraph_repair_min_ratio。") from exc
    if ratio <= 0 or ratio > 1:
        raise RuntimeError("段落返工阈值配置无效：paragraph_repair_min_ratio 必须在 0-1 之间。")
    return ratio


def visible_char_count(value: str) -> int:
    return len(re.sub(r"\s+", "", str(value)))


def iter_narrative_paragraphs(article: dict[str, Any]):
    for idx, para in enumerate(article.get("lead_paragraphs", []) or []):
        yield f"lead_paragraphs[{idx}]", "", para
    for section_idx, section in enumerate(article.get("sections", []) or []):
        if not isinstance(section, dict):
            continue
        heading = str(section.get("heading", "")).strip()
        for para_idx, para in enumerate(section.get("paragraphs", []) or []):
            path = f"sections[{section_idx}].paragraphs[{para_idx}]"
            yield path, heading, para


def validate_article_paragraph_lengths(
    article: dict[str, Any],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    enabled, min_chars, max_chars, _ = paragraph_length_settings(config)
    if not enabled:
        return []

    violations: list[dict[str, Any]] = []
    lower_repair_threshold = math.ceil(min_chars * paragraph_repair_min_ratio(config))
    for path, heading, para in iter_narrative_paragraphs(article):
        length = visible_char_count(str(para))
        if length < lower_repair_threshold or length > max_chars:
            violations.append(
                {
                    "path": path,
                    "heading": heading,
                    "length": length,
                    "min_chars": min_chars,
                    "max_chars": max_chars,
                    "lower_repair_threshold": lower_repair_threshold,
                    "preview": str(para).strip()[:120],
                }
            )
    return violations


def format_paragraph_length_violations(violations: list[dict[str, Any]]) -> str:
    lines = []
    for item in violations:
        heading = f"；小标题：{item['heading']}" if item.get("heading") else ""
        lower_note = (
            f"；低于 {item.get('lower_repair_threshold')} 字才强制返工"
            if item.get("lower_repair_threshold")
            else ""
        )
        lines.append(
            f"- {item['path']}{heading}；当前 {item['length']} 字，"
            f"目标 {item['min_chars']}-{item['max_chars']} 字{lower_note}；开头：{item['preview']}"
        )
    return "\n".join(lines)


def build_paragraph_length_repair_instruction(
    article: dict[str, Any],
    violations: list[dict[str, Any]],
    min_chars: int,
    max_chars: int,
) -> str:
    return "\n\n".join(
        [
            "你上一次返回的 JSON 未通过公众号正文段落字数校验。",
            (
                f"硬性要求：lead_paragraphs 中每个导入段，以及 sections[].paragraphs "
                f"中每个正文段落，按去除空白后的可见字符计数，必须在 {min_chars}-{max_chars} 个字符之间。"
            ),
            (
                "请返回完整 JSON 对象，不要输出 Markdown 代码块。保留题名、作者、DOI、citation、"
                "comments、figure_captions 和 keywords 等字段；只在必要时扩写或压缩导入段和正文段落。"
            ),
            (
                "扩写时必须基于论文已有证据，优先补充研究问题、实验设计、定量结果、机制逻辑、"
                "方法局限和环境分析意义；不要编造论文没有报告的数据或结论。"
            ),
            "# 未通过的段落",
            format_paragraph_length_violations(violations),
            "# 上一次返回的 JSON",
            json.dumps(article, ensure_ascii=False, indent=2),
        ]
    )


def build_paragraph_length_repair_context(
    metadata: dict[str, Any],
    source_url: str,
) -> str:
    figure_summaries = [
        {
            "figure_id": figure.get("figure_id", ""),
            "number": figure.get("number", ""),
            "page": figure.get("page", ""),
            "caption_en": figure.get("caption_en", ""),
        }
        for figure in metadata.get("figures", []) or []
    ]
    compact_metadata = {
        "pdf_name": metadata.get("pdf_name", ""),
        "page_count": metadata.get("page_count", ""),
        "text_quality": metadata.get("text_quality", ""),
        "source_url": source_url or metadata.get("source_url", ""),
        "metadata": metadata.get("metadata", {}),
        "figures": figure_summaries,
    }
    return "\n\n".join(
        [
            "# 段落长度返工任务",
            (
                "你是严谨的环境分析化学公众号稿件编辑。当前任务不是重新解读论文，"
                "而是在保留上次 JSON 事实、结构、标题、citation、comments 和图注的基础上，"
                "只修正未通过校验的导入段或正文段落长度。"
            ),
            (
                "不得新增论文没有证据的信息；需要补充表述时，只能基于上次 JSON 已经写出的研究问题、"
                "实验设计、定量结果、机制逻辑、方法局限和环境意义进行编辑。"
            ),
            "请直接返回完整合法 JSON 对象，不要输出 Markdown 代码块。",
            "# 必要元数据与 Figure caption",
            json.dumps(compact_metadata, ensure_ascii=False, indent=2),
        ]
    )


def ensure_article_paragraph_lengths(
    article: dict[str, Any],
    config: dict[str, Any],
    pdf_path: Path,
    out_dir: Path,
    instruction: str,
    metadata: dict[str, Any],
    provider_override: str | None,
    source_url: str,
) -> dict[str, Any]:
    article = normalize_article(article, config, source_url)
    enabled, min_chars, max_chars, retries = paragraph_length_settings(config)
    if not enabled:
        return article

    violations = validate_article_paragraph_lengths(article, config)
    if not violations:
        return article

    provider = (provider_override or config.get("ai", {}).get("provider", "deepseek")).lower()
    if provider not in {"deepseek", "doubao"}:
        raise RuntimeError(
            "段落字数校验失败，且当前 AI provider 不支持文本返工：\n"
            f"{format_paragraph_length_violations(violations)}"
        )

    repair_context = build_paragraph_length_repair_context(metadata, source_url)
    for attempt in range(1, retries + 1):
        print(
            f"段落字数校验未通过：{len(violations)} 个段落不合格，"
            f"正在第 {attempt}/{retries} 次返工。"
        )
        repair_instruction = build_paragraph_length_repair_instruction(
            article,
            violations,
            min_chars,
            max_chars,
        )
        article = call_openai_compatible_text(
            config,
            "",
            repair_context,
            metadata,
            provider,
            repair_instruction,
            include_pdf_context=False,
        )
        article = normalize_article(article, config, source_url)
        violations = validate_article_paragraph_lengths(article, config)
        if not violations:
            return article

    raise RuntimeError(
        "段落字数校验失败，已达到最大返工次数：\n"
        f"{format_paragraph_length_violations(violations)}"
    )


def normalize_title_candidates(article: dict[str, Any], max_chars: int, max_bytes: int | None) -> list[str]:
    raw_candidates: list[str] = []
    for value in article.get("title_candidates", []) or []:
        if isinstance(value, str):
            raw_candidates.append(value)
    if article.get("title_cn"):
        raw_candidates.append(str(article["title_cn"]))
    if not raw_candidates:
        raw_candidates.append("环境分析化学论文解读")

    candidates: list[str] = []
    for title in raw_candidates + derived_title_candidates(article):
        normalized = normalize_title(title, max_chars, max_bytes)
        if max_bytes is not None:
            normalized = trim_utf8_bytes(normalized, max_bytes)
        if normalized and normalized not in candidates:
            candidates.append(normalized)
        if len(candidates) >= 5:
            break

    if not candidates:
        candidates.append("环境分析化学论文解读")
    return candidates[:5]


def derived_title_candidates(article: dict[str, Any]) -> list[str]:
    journal = str(article.get("journal") or "").strip()
    if not journal and article.get("title_cn") and "|" in str(article["title_cn"]):
        journal = re.split(r"\s*\|\s*", str(article["title_cn"]), maxsplit=1)[0].strip()
    journal = normalize_journal_for_title(journal or "环境分析化学")

    subtitles: list[str] = []
    for section in article.get("sections", []) or []:
        heading = str(section.get("heading", "")).strip()
        heading = re.sub(r"^案例\s*\d+\s*[：:]\s*", "", heading)
        heading = heading.rstrip("？?。.")
        if heading:
            subtitles.append(heading)

    keywords = [str(item).strip() for item in article.get("keywords", []) or [] if str(item).strip()]
    if keywords:
        subtitles.append("、".join(keywords[:2]) + "论文解读")

    subtitles.extend(["研究方法与关键证据", "原位证据与机制限制", "论文题名与核心发现", "论文解读"])
    return [f"{journal} | {subtitle}" for subtitle in subtitles]


def normalize_journal_for_title(journal: str) -> str:
    normalized = re.sub(r"\s+", " ", str(journal).strip())
    no_periods = normalized.replace(".", "")
    if re.fullmatch(r"(?i)analytical chemistry", no_periods) or re.fullmatch(
        r"(?i)anal\s*chem", no_periods
    ):
        return "Anal. Chem."
    if re.fullmatch(
        r"(?i)environmental science\s*(?:&|and)\s*technology",
        no_periods,
    ) or re.fullmatch(r"(?i)environ\s*sci\s*technol", no_periods):
        return "ES&T"
    return normalized


def trim_utf8_bytes(value: str, max_bytes: int) -> str:
    value = value.strip()
    while value and len(value.encode("utf-8")) > max_bytes:
        value = value[:-1].rstrip()
    return value.rstrip("…...，、：:；;|- ").strip()


def normalize_title(title: str, max_chars: int, max_bytes: int | None = None) -> str:
    title = title.strip().rstrip("…...").strip()
    title = re.sub(r"\s*\|\s*", " | ", title)
    if "|" in title:
        journal, subtitle = re.split(r"\s*\|\s*", title, maxsplit=1)
        title = f"{normalize_journal_for_title(journal)} | {subtitle.strip()}"
    title = re.sub(r"\s+", " ", title)
    if len(title) <= max_chars and (max_bytes is None or len(title.encode("utf-8")) <= max_bytes):
        return title
    rewritten = rewrite_title(title, max_chars, max_bytes)
    if rewritten:
        return rewritten
    if "|" in title:
        journal, subtitle = re.split(r"\s*\|\s*", title, maxsplit=1)
        prefix = f"{journal.strip()} | "
        subtitle = subtitle.strip()
        while subtitle and (
            len(f"{prefix}{subtitle}") > max_chars
            or (max_bytes is not None and len(f"{prefix}{subtitle}".encode("utf-8")) > max_bytes)
        ):
            subtitle = subtitle[:-1].rstrip()
        subtitle = subtitle.rstrip("…...，、：:；;|- ").strip()
        if subtitle:
            return f"{prefix}{subtitle}"
    # As a last resort, keep a complete journal-prefixed generic title rather than
    # returning a semantically broken truncation.
    if "|" in title:
        journal, _subtitle = re.split(r"\s*\|\s*", title, maxsplit=1)
        fallback = f"{journal.strip()} | 论文解读"
        if len(fallback) <= max_chars and (
            max_bytes is None or len(fallback.encode("utf-8")) <= max_bytes
        ):
            return fallback
    return "环境分析化学论文解读"


def rewrite_title(title: str, max_chars: int, max_bytes: int | None = None) -> str:
    journal = ""
    if "|" in title:
        journal, subtitle = re.split(r"\s*\|\s*", title, maxsplit=1)
        journal = journal.strip()
    else:
        subtitle = title

    replacements = [
        ("5分钟单次进样多组学分析平台SMAD", "SMAD单针多组学"),
        ("单次进样多组学分析平台SMAD", "SMAD单针多组学"),
        ("单次进样多组学分析", "单针多组学"),
        ("直接进样质谱多组学", "直接进样多组学"),
        ("活体nd-SPME测定帕金森病鼠脑", "活体SPME测脑内大麻素"),
        ("活体nd-SPME", "活体SPME"),
        ("negligible depletion SPME", "nd-SPME"),
        ("帕金森病大鼠", "PD大鼠"),
        ("帕金森病鼠", "PD鼠"),
        ("内源性大麻素", "大麻素"),
        ("游离态和总态", "游离/总态"),
        ("游离态", "游离"),
        ("总态", "总"),
        ("浓度", ""),
        ("测定", "测"),
        ("定量", "测"),
    ]
    candidates: list[str] = []
    current = subtitle
    for old, new in replacements:
        if old in current:
            current = current.replace(old, new)
            candidates.append(current)

    for candidate in candidates:
        candidate = candidate.strip("，、：:；; -|")
        full = f"{journal} | {candidate}" if journal else candidate
        if len(full) <= max_chars and (
            max_bytes is None or len(full.encode("utf-8")) <= max_bytes
        ):
            return full
    return ""


def figure_caption_lookup(article: dict[str, Any]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for item in article.get("figure_captions", []) or []:
        figure_id = str(item.get("figure_id", "")).strip()
        caption = str(item.get("caption_cn", "")).strip()
        if not figure_id or not caption:
            continue
        lookup[figure_id] = caption
        match = re.search(r"(\d+)", figure_id)
        if match:
            lookup[f"Figure {match.group(1)}"] = caption
            lookup[match.group(1)] = caption
    return lookup


def normalize_figure_caption(caption: str, figure: dict[str, Any]) -> str:
    caption = re.sub(r"\s+", " ", str(caption)).strip()
    number = str(figure.get("number", "")).strip()
    if not number:
        match = re.search(r"(\d+)", str(figure.get("figure_id", "")))
        number = match.group(1) if match else ""
    if not number:
        return caption

    caption = re.sub(
        r"^\s*(?:图|Figure|FIGURE|Fig\.?)\s*\d+\s*[：:.\-、]?\s*",
        "",
        caption,
    ).strip()
    if not caption:
        caption = str(figure.get("caption_en", "")).strip()
    return f"图{number}：{caption}"


def caption_for_figure(article: dict[str, Any], figure: dict[str, Any]) -> str:
    lookup = figure_caption_lookup(article)
    figure_id = str(figure.get("figure_id", "")).strip()
    caption = lookup.get(figure_id) or lookup.get(str(figure.get("number", "")))
    if caption:
        return normalize_figure_caption(caption, figure)
    return normalize_figure_caption(str(figure.get("caption_en", "")), figure)


def render_markdown(
    article: dict[str, Any],
    out_dir: Path,
    title_shot_name: str,
    figures: list[dict[str, Any]] | None = None,
    config: dict[str, Any] | None = None,
) -> str:
    lines: list[str] = [f"# {article['title_cn']}", ""]
    if title_shot_name:
        lines += [f"![论文标题截图]({title_shot_name})", ""]

    for para in article.get("lead_paragraphs", []):
        lines += [str(para), ""]

    for section in article.get("sections", []):
        lines += ["---", "", f"## {section.get('heading', '')}", ""]
        for para in section.get("paragraphs", []):
            lines += [str(para), ""]

    comments = article.get("comments") or {}
    lines += ["---", "", "## Comments", ""]
    if comments.get("intro"):
        lines += [str(comments["intro"]), ""]
    for idx, point in enumerate(comments.get("points", []), 1):
        lines += [f"({idx}) {point}", ""]

    if figures:
        lines += ["---", "", "## Figures", ""]
        visible_figures = [figure for figure in figures if figure.get("image")]
        for idx, figure in enumerate(visible_figures):
            image = figure.get("image")
            lines += [f"![{figure.get('figure_id', 'Figure')}]({image})", ""]
            lines += [f"**{caption_for_figure(article, figure)}**"]
            if idx < len(visible_figures) - 1:
                lines += ["", ""]

    if article.get("citation"):
        if lines and lines[-1] != "":
            lines += [""]
        label = (config or {}).get("article", {}).get("reference_label", "原文索引")
        lines += ["---", "", f"## {label}", "", str(article["citation"]), ""]

    lines += [configured_disclaimer(config or {}), ""]

    markdown = "\n".join(lines)
    (out_dir / "article.md").write_text(markdown, encoding="utf-8")
    return markdown


def html_escape(value: Any) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def p_html(text: str) -> str:
    return (
        f'<p style="margin: 0 0 18px; font-size: 16px; line-height: {HTML_LINE_HEIGHT}; '
        f'color: #222; text-align: justify; font-family: {HTML_FONT_FAMILY};">'
        f"{html_escape(text)}</p>"
    )


def render_section_heading(text: str, color: str) -> str:
    return (
        '<hr style="border: 0; border-top: 1px solid #d7e8f7; margin: 30px 0 18px;" />'
        f'<h2 style="margin: 0 0 18px; text-align: center; font-size: 18px; '
        f'line-height: {HTML_LINE_HEIGHT}; font-weight: 500; color: {color}; '
        f'font-family: {HTML_FONT_FAMILY};">'
        f"{html_escape(text)}</h2>"
    )


def configured_disclaimer(config: dict[str, Any]) -> str:
    return str(
        config.get("article", {}).get(
            "disclaimer",
            "本推送仅用于学术交流。如有侵权或错误，请联系删除或修改。",
        )
    )


def render_wechat_html(
    article: dict[str, Any],
    out_dir: Path,
    title_shot_name: str,
    config: dict[str, Any],
    figures: list[dict[str, Any]] | None = None,
) -> str:
    color = config.get("article", {}).get("style_color", "#1f7ed0")
    parts: list[str] = [
        '<section style="max-width: 677px; margin: 0 auto; padding: 0 4px; '
        f'font-family: {HTML_FONT_FAMILY};">'
    ]
    if title_shot_name:
        parts.append(
            '<p style="margin: 18px 0 24px; text-align: center;">'
            f'<img src="{html_escape(title_shot_name)}" alt="论文标题截图" '
            'style="max-width: 100%; height: auto; display: block; margin: 0 auto;" />'
            "</p>"
        )

    for para in article.get("lead_paragraphs", []):
        parts.append(p_html(str(para)))

    for section in article.get("sections", []):
        parts.append(render_section_heading(str(section.get("heading", "")), color))
        for para in section.get("paragraphs", []):
            parts.append(p_html(str(para)))

    comments = article.get("comments") or {}
    parts.append(render_section_heading("Comments", color))
    if comments.get("intro"):
        parts.append(p_html(str(comments["intro"])))
    for idx, point in enumerate(comments.get("points", []), 1):
        parts.append(p_html(f"({idx}) {point}"))

    if figures:
        parts.append(render_section_heading("Figures", color))
        visible_figures = [figure for figure in figures if figure.get("image")]
        for idx, figure in enumerate(visible_figures):
            image = figure.get("image")
            parts.append(
                '<p style="margin: 18px 0 10px; text-align: center;">'
                f'<img src="{html_escape(image)}" alt="{html_escape(figure.get("figure_id", "Figure"))}" '
                'style="max-width: 100%; height: auto; display: block; margin: 0 auto;" />'
                "</p>"
            )
            caption_margin_bottom = "36px" if idx < len(visible_figures) - 1 else "0"
            parts.append(
                f'<p style="margin: 0 0 {caption_margin_bottom}; font-size: 16px; line-height: {HTML_LINE_HEIGHT}; '
                f'font-weight: 600; color: #222; text-align: justify; font-family: {HTML_FONT_FAMILY};">'
                f"{html_escape(caption_for_figure(article, figure))}</p>"
            )

    if article.get("citation"):
        label = config.get("article", {}).get("reference_label", "原文索引")
        parts.append(render_section_heading(str(label), color))
        parts.append(
            f'<p style="margin: 0 0 18px; font-size: 15px; line-height: {HTML_LINE_HEIGHT}; color: #555;">'
            f"{html_escape(article['citation'])}</p>"
        )

    parts.append(p_html(configured_disclaimer(config)))

    parts.append("</section>")

    html = "\n".join(parts)
    (out_dir / "article_wechat.html").write_text(html, encoding="utf-8")
    return html


def get_wechat_token(appid: str, appsecret: str) -> str:
    url = "https://api.weixin.qq.com/cgi-bin/token"
    resp = requests.get(
        url,
        params={"grant_type": "client_credential", "appid": appid, "secret": appsecret},
        timeout=30,
    )
    data = resp.json()
    if "access_token" not in data:
        raise RuntimeError(f"获取 access_token 失败：{data}")
    return data["access_token"]


def upload_cover(access_token: str, cover_path: Path) -> str:
    url = "https://api.weixin.qq.com/cgi-bin/material/add_material"
    with cover_path.open("rb") as f:
        resp = requests.post(
            url,
            params={"access_token": access_token, "type": "image"},
            files={"media": (cover_path.name, f, "image/png")},
            timeout=60,
        )
    data = resp.json()
    if "media_id" not in data:
        raise RuntimeError(f"上传封面失败：{data}")
    return data["media_id"]


def upload_inline_image(access_token: str, image_path: Path) -> str:
    url = "https://api.weixin.qq.com/cgi-bin/media/uploadimg"
    with image_path.open("rb") as f:
        resp = requests.post(
            url,
            params={"access_token": access_token},
            files={"media": (image_path.name, f, "image/png")},
            timeout=60,
        )
    data = resp.json()
    if "url" not in data:
        raise RuntimeError(f"上传正文图片失败：{data}")
    return data["url"]


def post_wechat_json(
    endpoint: str,
    access_token: str,
    payload: dict[str, Any],
    timeout: int = 60,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    resp = requests.post(
        endpoint,
        params={"access_token": access_token},
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        timeout=timeout,
    )
    try:
        return json.loads(resp.content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return resp.json()


def require_confirmed_figure_crops(
    args: argparse.Namespace,
    config: dict[str, Any],
    out_dir: Path,
) -> None:
    if getattr(args, "skip_figure_review", False):
        print("警告：已跳过 Figure 裁剪核查门槛。")
        return

    article_cfg = config.get("article", {})
    if not config_bool(article_cfg.get("figure_review_required"), True):
        return
    if getattr(args, "confirm_figure_crops", False):
        return

    metadata_path = out_dir / "pdf_metadata.json"
    figures: list[dict[str, Any]] = []
    if metadata_path.exists():
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            figures = [figure for figure in metadata.get("figures", []) or [] if figure.get("image")]
        except json.JSONDecodeError:
            figures = []
    if not figures:
        return

    review_html = out_dir / "figure_crop_review.html"
    figures_contact = out_dir / "figures_contact.png"
    pages_contact = out_dir / "figure_pages_contact.png"
    checklist = out_dir / "figure_review_checklist.md"
    raise RuntimeError(
        "\n".join(
            [
                "推送到公众号草稿箱前必须确认 Figure 裁剪正确。",
                f"- 逐图核查页面：{review_html}",
                f"- 当前正文图总览：{figures_contact}",
                f"- PDF 来源页对照：{pages_contact}",
                f"- 核查清单：{checklist}",
                "正式工作流应调用图片裁剪 subagent 核对 Figure 编号、页码、完整性、多 panel、坐标轴/标签，以及是否误裁正文栏或英文图注。",
                "main agent 需要复核 subagent 产出的裁图和总览图，确认通过后再添加 --confirm-figure-crops。",
                "核查并修正 figures/ 后，重跑命令并添加 --confirm-figure-crops；如需推送已审核输出目录，使用 --push-output-dir。",
                "仅在明确接受图片风险时才使用 --skip-figure-review。",
            ]
        )
    )


def replace_local_images_for_wechat(html: str, out_dir: Path, access_token: str) -> str:
    def repl(match: re.Match[str]) -> str:
        src = match.group(1)
        if src.startswith(("http://", "https://")):
            return match.group(0)
        image_path = (out_dir / src).resolve()
        if not image_path.exists():
            raise FileNotFoundError(f"正文图片不存在：{image_path}")
        uploaded_url = upload_inline_image(access_token, image_path)
        return match.group(0).replace(src, uploaded_url)

    return re.sub(r'src="([^"]+)"', repl, html)


def assert_no_text_corruption(paths: list[Path]) -> None:
    pattern = re.compile(r"\?{2,}|\ufffd")
    hits: list[str] = []
    for path in paths:
        if not path.exists():
            continue
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                hits.append(f"{path.name}:{line_number}")
                break
    if hits:
        raise RuntimeError(
            "推送前乱码检查失败，以下文件疑似包含连续问号或替换字符："
            + ", ".join(hits)
        )


def build_wechat_article_payload(
    article: dict[str, Any],
    html: str,
    thumb_media_id: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    channel = config.get("channel", {})
    article_cfg = config.get("article", {})
    return {
        "title": article["title_cn"],
        "author": channel.get("author", ""),
        "digest": article["title_cn"],
        "content": html,
        "content_source_url": article.get("source_url", ""),
        "thumb_media_id": thumb_media_id,
        "need_open_comment": int(article_cfg.get("need_open_comment", 1)),
        "only_fans_can_comment": int(article_cfg.get("only_fans_can_comment", 0)),
    }


def create_wechat_draft(
    access_token: str,
    article: dict[str, Any],
    html: str,
    thumb_media_id: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    payload = {
        "articles": [
            build_wechat_article_payload(article, html, thumb_media_id, config)
        ]
    }
    data = post_wechat_json(
        "https://api.weixin.qq.com/cgi-bin/draft/add",
        access_token,
        payload,
    )
    if "media_id" not in data:
        raise RuntimeError(f"创建草稿失败：{data}")
    return data


def update_wechat_draft(
    access_token: str,
    media_id: str,
    article: dict[str, Any],
    html: str,
    thumb_media_id: str,
    config: dict[str, Any],
    index: int = 0,
) -> dict[str, Any]:
    payload = {
        "media_id": media_id,
        "index": index,
        "articles": build_wechat_article_payload(article, html, thumb_media_id, config),
    }
    data = post_wechat_json(
        "https://api.weixin.qq.com/cgi-bin/draft/update",
        access_token,
        payload,
    )
    if data.get("errcode") not in (0, None):
        raise RuntimeError(f"更新草稿失败：{data}")
    return data


def publish_wechat_draft(access_token: str, media_id: str) -> dict[str, Any]:
    data = post_wechat_json(
        "https://api.weixin.qq.com/cgi-bin/freepublish/submit",
        access_token,
        {"media_id": media_id},
    )
    if data.get("errcode") not in (0, None):
        raise RuntimeError(f"提交发布失败：{data}")
    return data


def maybe_push_to_wechat(
    args: argparse.Namespace,
    config: dict[str, Any],
    article: dict[str, Any],
    html: str,
    out_dir: Path,
) -> None:
    if not args.push_draft and not args.publish and not args.update_draft_media_id:
        return
    require_confirmed_figure_crops(args, config, out_dir)
    cover_path = Path(args.cover).resolve() if args.cover else (out_dir / "title_shot.png")
    if not cover_path.exists():
        raise RuntimeError("推送到公众号草稿箱需要 --cover 指定封面图，或确保输出目录存在 title_shot.png。")

    appid = os.getenv(config.get("wechat", {}).get("appid_env", "WECHAT_APPID"))
    appsecret = os.getenv(config.get("wechat", {}).get("appsecret_env", "WECHAT_APPSECRET"))
    if not appid or not appsecret:
        raise RuntimeError("缺少 WECHAT_APPID / WECHAT_APPSECRET 环境变量。")

    token = get_wechat_token(appid, appsecret)
    cover_media_id = upload_cover(token, cover_path)
    wechat_html = replace_local_images_for_wechat(html, out_dir, token)
    (out_dir / "article_wechat_uploaded.html").write_text(wechat_html, encoding="utf-8")
    assert_no_text_corruption(
        [
            out_dir / "article.json",
            out_dir / "article.md",
            out_dir / "article_wechat.html",
            out_dir / "article_wechat_uploaded.html",
        ]
    )
    if args.update_draft_media_id:
        draft = update_wechat_draft(
            token,
            args.update_draft_media_id,
            article,
            wechat_html,
            cover_media_id,
            config,
            args.draft_index,
        )
        (out_dir / "wechat_draft_update_response.json").write_text(
            json.dumps(draft, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        draft_media_id = args.update_draft_media_id
        print(f"已更新公众号草稿 media_id={draft_media_id}")
    else:
        draft = create_wechat_draft(token, article, wechat_html, cover_media_id, config)
        (out_dir / "wechat_draft_response.json").write_text(
            json.dumps(draft, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        draft_media_id = draft["media_id"]
        print(f"已创建公众号草稿 media_id={draft_media_id}")

    if args.publish:
        publish_result = publish_wechat_draft(token, draft_media_id)
        (out_dir / "wechat_publish_response.json").write_text(
            json.dumps(publish_result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"已提交发布任务：{publish_result}")


def write_prompt_package(out_dir: Path, instruction: str) -> None:
    (out_dir / "ai_prompt.txt").write_text(instruction, encoding="utf-8")


def write_title_candidates(out_dir: Path, article: dict[str, Any]) -> None:
    candidates = article.get("title_candidates", []) or []
    if not candidates:
        return
    lines = [f"{idx}. {title}" for idx, title in enumerate(candidates, 1)]
    (out_dir / "title_candidates.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    load_local_env()
    parser = argparse.ArgumentParser(description="环境分析化学公众号论文解读自动化工作流")
    parser.add_argument("pdf", nargs="?", help="论文 PDF 路径；使用 --push-output-dir 时可省略")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="配置文件路径")
    parser.add_argument("--source-url", default="", help="原文链接/DOI URL，用于阅读原文")
    parser.add_argument("--note", default="", help="Xiangyu 想加入 Comments 的个人关注点")
    parser.add_argument("--provider", choices=["deepseek", "doubao", "openai"], default="", help="覆盖配置中的 AI provider")
    parser.add_argument("--article-json", default="", help="使用已有 article.json 生成和推送，不重新调用 AI")
    parser.add_argument("--push-output-dir", default="", help="使用已有输出目录重新渲染和推送；不会重新抽取 PDF 或调用 AI")
    parser.add_argument("--no-ai", action="store_true", help="不调用 AI，只生成占位草稿和提示词包")
    parser.add_argument("--push-draft", action="store_true", help="创建微信公众号草稿")
    parser.add_argument("--update-draft-media-id", default="", help="更新已有微信公众号草稿 media_id")
    parser.add_argument("--draft-index", type=int, default=0, help="更新多图文草稿中的文章序号，默认 0")
    parser.add_argument("--publish", action="store_true", help="创建草稿后提交发布任务，需账号具备权限")
    parser.add_argument("--cover", default="", help="公众号封面图路径；未指定时默认使用输出目录的 title_shot.png")
    parser.add_argument(
        "--confirm-figure-crops",
        "--figures-reviewed",
        dest="confirm_figure_crops",
        action="store_true",
        help="确认已人工或 subagent 核查 Figure 裁剪，允许推送草稿",
    )
    parser.add_argument(
        "--skip-figure-review",
        action="store_true",
        help="跳过 Figure 裁剪核查门槛；不推荐，仅用于明确接受图片风险的情况",
    )
    args = parser.parse_args(argv)

    config = load_config(Path(args.config).resolve())
    if args.push_output_dir:
        out_dir = Path(args.push_output_dir).resolve()
        if not out_dir.exists():
            raise FileNotFoundError(out_dir)
        metadata_path = out_dir / "pdf_metadata.json"
        article_json_path = Path(args.article_json).resolve() if args.article_json else out_dir / "article.json"
        if not metadata_path.exists():
            raise FileNotFoundError(metadata_path)
        if not article_json_path.exists():
            raise FileNotFoundError(article_json_path)

        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        article = normalize_article(
            json.loads(article_json_path.read_text(encoding="utf-8")),
            config,
            str(metadata.get("source_url", "")),
        )
        article_json_path.write_text(json.dumps(article, ensure_ascii=False, indent=2), encoding="utf-8")

        pdf_for_review: Path | None = None
        if args.pdf:
            candidate_pdf = Path(args.pdf).resolve()
            if candidate_pdf.exists():
                pdf_for_review = candidate_pdf
        if pdf_for_review is None and metadata.get("pdf_name"):
            candidate_pdf = ROOT / str(metadata["pdf_name"])
            if candidate_pdf.exists():
                pdf_for_review = candidate_pdf
        metadata["figure_review"] = generate_figure_review_assets(pdf_for_review, out_dir, metadata)
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

        title_shot_name = metadata.get("title_shot", "")
        figures = metadata.get("figures", [])
        render_markdown(article, out_dir, title_shot_name, figures, config)
        html = render_wechat_html(article, out_dir, title_shot_name, config, figures)
        maybe_push_to_wechat(args, config, article, html, out_dir)

        print(f"输出目录：{out_dir}")
        print(f"- {out_dir / 'article.md'}")
        print(f"- {out_dir / 'article_wechat.html'}")
        print(f"- {out_dir / 'article.json'}")
        print(f"- {out_dir / 'figure_crop_review.html'}")
        return 0

    if not args.pdf:
        parser.error("除 --push-output-dir 模式外，必须提供论文 PDF 路径。")

    pdf_path = Path(args.pdf).resolve()
    if not pdf_path.exists():
        raise FileNotFoundError(pdf_path)

    out_dir = ensure_output_dir(pdf_path)
    metadata = extract_pdf(pdf_path, out_dir)
    instruction = build_ai_instruction(config, pdf_path, metadata, args.source_url, args.note)
    write_prompt_package(out_dir, instruction)

    article_path = out_dir / "article.json"
    ai_generated = False
    with ThreadPoolExecutor(max_workers=1) as figure_executor:
        figure_review_future = figure_executor.submit(
            render_figures_and_review_assets,
            pdf_path,
            out_dir,
            metadata,
        )
        if args.article_json:
            article_json_path = Path(args.article_json).resolve()
            if not article_json_path.exists():
                raise FileNotFoundError(article_json_path)
            article = json.loads(article_json_path.read_text(encoding="utf-8"))
        elif args.no_ai:
            article = placeholder_article(config, pdf_path, args.source_url, args.note, metadata)
        else:
            try:
                article = call_ai(config, pdf_path, out_dir, instruction, metadata, args.provider or None)
                ai_generated = True
            except RuntimeError as exc:
                if args.push_draft or args.publish:
                    raise
                print(f"AI 调用未完成：{exc}")
                print("已生成占位草稿和 ai_prompt.txt，方便补齐配置或 OCR 后重跑。")
                article = placeholder_article(config, pdf_path, args.source_url, args.note, metadata)

        if ai_generated:
            article = ensure_article_paragraph_lengths(
                article,
                config,
                pdf_path,
                out_dir,
                instruction,
                metadata,
                args.provider or None,
                args.source_url,
            )
        else:
            article = normalize_article(article, config, args.source_url)

        metadata["figure_review"] = figure_review_future.result()
    (out_dir / "pdf_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    article_path.write_text(json.dumps(article, ensure_ascii=False, indent=2), encoding="utf-8")
    write_title_candidates(out_dir, article)

    title_shot_name = metadata.get("title_shot", "")
    figures = metadata.get("figures", [])
    render_markdown(article, out_dir, title_shot_name, figures, config)
    html = render_wechat_html(article, out_dir, title_shot_name, config, figures)
    maybe_push_to_wechat(args, config, article, html, out_dir)

    print(f"输出目录：{out_dir}")
    print(f"- {out_dir / 'article.md'}")
    print(f"- {out_dir / 'article_wechat.html'}")
    print(f"- {out_dir / 'article.json'}")
    if (out_dir / "title_candidates.txt").exists():
        print(f"- {out_dir / 'title_candidates.txt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
