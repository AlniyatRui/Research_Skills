# PDF 原位翻译

`scripts/layout_pdf.py` 处理可选文字的坐标、写回和验收，依赖 Python 3.11+ 与 PyMuPDF 1.24.4+。翻译由当前会话完成。缺少 PyMuPDF 时可用临时环境安装。

## 试排与交付

```bash
python /path/to/paper-translate-zh/scripts/layout_pdf.py inspect paper.pdf --pages 1 4 9 > sample-layout.json
python /path/to/paper-translate-zh/scripts/layout_pdf.py preview paper.pdf sample-zh.json sample-preview.pdf --pages 1 4 9
python /path/to/paper-translate-zh/scripts/layout_pdf.py audit paper.pdf sample-zh.json sample-preview.pdf --preview-pages 1 4 9 --text > sample-copy.txt

python /path/to/paper-translate-zh/scripts/layout_pdf.py render paper.pdf paper-zh.json paper.zh-CN.pdf
python /path/to/paper-translate-zh/scripts/layout_pdf.py audit paper.pdf paper-zh.json paper.zh-CN.pdf --text > paper-copy.txt
```

选能代表首页、密集正文和复杂图表的页面。试排 PDF 按 `--pages` 给定的顺序只包含这些页，映射沿用原稿页码和坐标。试排核对所选页的文字覆盖，正式 `render` 核对全文覆盖。写回时发现译文缺失、被截断或重复，脚本会报出所在页，此时检查文字框、断行和字号再重试。长论文可分批翻译和试排，最后合并同一 `source_sha256` 的映射。省略 `inspect --pages` 时提取全文。

## 写回映射

以下示例中的 `b2.l0.s0[16:21]` 对应原句 `Given a value   x = 2   the score improves.` 的 `x = 2`。按实际 `inspect` 结果替换选区、页码和坐标，并补全各页的覆盖。

```json
{
  "source_sha256": "从 inspect 结果复制",
  "edits": [
    {"page": 1, "select": ["b0"], "zh": "论文标题", "align": "center"},
    {"page": 1, "select": ["b1"], "zh": "摘要", "align": "center"},
    {
      "page": 1, "select": ["b2"], "role": "body", "box": [70, 180, 540, 250],
      "zh": "当 {{eq}} 时，分数提高。",
      "inline": {"eq": ["b2.l0.s0[16:21]"]}
    }
  ],
  "keep": [{"page": 1, "select": ["b3"], "reason": "独立陈列公式"}],
  "reading_order": [
    {
      "page": 1,
      "anchors": ["论文标题", "摘要", "当 x = 2 时"],
      "absent": ["Given a value   x = 2   the score improves."]
    }
  ]
}
```

- `select` 接受块 `b0`、行 `b0.l0`、文字段 `b0.l0.s0`，或段内左闭右开的字符区间 `b0.l0.s0[0:8]`。PDF 坐标单位为点，页码从 1 起算，字符区间从 0 起算。每个非空白源字符归入一个 `edits` 或 `keep`。结合页面渲染判断选区、栏边界和图片中无法提取的文字。
- `box` 可以指定确认安全的原文字区域，默认使用所选文字的外接框。给多行正文或图注使用对应栏的可用宽度，以便两端对齐。溢出时先调整断行、措辞或同栏内的可用区域，保持内容完整。
- `inline` 的每个值是该编辑选区内的一组源选择器。写回时按译文中的 `{{eq}}` 等占位符插入对应字面内容。名称以英文字母开头，后续可用英文字母、数字、下划线和连字符。每个名称使用一次，各选区互不重叠。适用于单基线的简单公式、数值、编号和引用。将整段纳入 `edits`，由 `inline` 指出其中要保护的片段。
- 对分式、单独定位的上下标和复杂公式，优先用同版 LaTeX 或其他可编辑源稿，沿用数学环境和引用键。保留固定公式后重新划分文字区域也是可选路径。移动公式时只复用隔离出来的公式对象，检查对象中可提取的文字与公式一致。裁剪显示区域仍可能让阅读器读到整页原文。

## 排版约定

- 原位写回采用原稿栏数。双栏稿按实际阅读顺序组织两栏与跨栏元素，各栏沿用各自的宽度。宽表、长公式、通栏图和题注按自身区域排版。需要重排时按模板和内容选择栏数。
- 对多行正文和图注设置 `role: "body"` 或 `role: "caption"`。这两类默认使用 `justify`、字号的 1.3 倍行距和 0.95 倍字号缩小下限。其他选区沿用默认 `left`、1 倍行距和 0.8 倍缩小下限。按需要设置 `align` 为 `left`、`center`、`right` 或 `justify`。检查实际中文行的右缘、字间距和行距，并让段末短行自然收尾。
- `typography` 可设在映射顶层或单个编辑项。单项优先，略去的选项沿用该角色的默认值。支持 `font_size`（PDF 点）、`line_height`（字号倍数）、`min_scale`（大于 0 且至多为 1）及 `font_family`（`serif`、`sans-serif` 或 `monospace`）。`font_file` 可指向可信的本地 OTF 或 TTF，支持绝对路径和相对于映射的路径。用 `null` 清除继承的字体文件。脚本报告发生缩小的选区。
- PyMuPDF 的 `justify` 主要通过词间空白调整行宽，纯中文行的右缘仍需目视检查。遇到右缘参差、长英文名被拆分或字距明显拉宽时，优先在同栏内调整文字框宽度、断行和字号，再检查正常阅读比例下的渲染。标题、窄表格、代码和图内短标签按内容选自然对齐方式。

## 核验视觉与复制

1. 同比例逐页比较。核对页码、页面尺寸、图表位置、轴刻度、题注、表格、公式和链接。在正常阅读比例下检查行距、裁切、重叠及缺字。
2. `audit` 核对页数、页面尺寸、旋转，并检查复制结果中的缺失和重复译文。`reading_order` 可为每页标注按顺序出现的锚点，例如标题、摘要、左栏开头、右栏开头和图注。`absent` 可标出应从复制结果消失的旧正文片段。检查 `--text` 的实际输出，并在阅读器中复制代表页，核对原文残留、公式归属和图表标签顺序。遇到裁剪对象或复杂公式时，使用第二种提取方式复核，例如 `audit --reader pypdf`。
3. 如果保留文字打乱了复制顺序，按阅读顺序重新写回可排版的文字，保留原有措辞。含复杂公式或固定对象的页面可改用同版可编辑源稿重排。调整后重新核验视觉版面和复制内容。
4. 用术语表复核标题、正文、图例、附录和参考文献中的拼写与大小写。对照原文核对百分比、单位、变量和引用标记。缩进或断行变化可以接受，内容应连续可读。

## 特殊页面

- PDF 中可提取的图内标签用独立区域写回。转曲或栅格化标签优先用同版可编辑图源，替换后沿用图的边界。只有图像可用时，在安全的标签区域局部替换并核对数据点、曲线和刻度。扫描页可用 OCR 辅助识别，图像中的可见原文与 OCR 层都应检查。
- 同版源稿重编译时沿用模板、宏、数字、引用键和表格结构。在隔离的工作目录编译并禁用 shell escape。先逐页比较，再说明确认保留的版式和实质排版变化。无法安全处理的英文叙述按页标明位置。
