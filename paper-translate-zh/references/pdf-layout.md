# PDF 原位翻译

对有可选文字的 PDF 使用 `scripts/layout_pdf.py`。依赖 Python 3.11+ 和 PyMuPDF 1.24.4+。在可用 Python 环境中运行，缺少 PyMuPDF 时可在临时虚拟环境安装 `pymupdf>=1.24.4`。脚本处理文字坐标和写回，当前会话负责翻译。

```bash
python /path/to/paper-translate-zh/scripts/fetch_arxiv.py 'arXiv:1706.03762v7' /tmp/paper-original.pdf
python /path/to/paper-translate-zh/scripts/layout_pdf.py inspect /tmp/paper-original.pdf --pages 1 2 > /tmp/paper-layout.json
python /path/to/paper-translate-zh/scripts/layout_pdf.py render /tmp/paper-original.pdf /tmp/paper-zh.json ./1706.03762v7.zh-CN.pdf
```

`inspect` 省略 `--pages` 时读取全部页面。长论文按页提取、翻译和复查，每批使用原 PDF 的页码和坐标，最终合并同一份原稿的映射。原稿的 `source_sha256` 随提取结果输出。用 `inspect` 的 `spans` 识别选区，结合渲染图判定段落、列、层级和需要保护的元素。

```json
{
  "source_sha256": "从 inspect 结果复制",
  "edits": [
    {"page": 1, "select": ["b0"], "zh": "论文标题", "align": "center"},
    {"page": 1, "select": ["b1.l0.s0[0:8]"], "zh": "摘要"}
  ],
  "keep": [
    {"page": 1, "select": ["b1.l0.s0[8:10]"], "reason": "公式符号"},
    {"page": 1, "select": ["b2"], "reason": "作者姓名及 ORCID"}
  ]
}
```

- `select` 接受块 `b0`、行 `b0.l0`、文字段 `b0.l0.s0`，或文字段内的左闭右开字符区间 `b0.l0.s0[0:8]`。坐标单位为 PDF 点，页码从 1 开始，区间从 0 开始。段落内有公式和引用时，分别选取待翻译文字，保留公式与引用区域。每个非空白字符只归入一处 `edits` 或 `keep`。检查每个 `keep` 的理由，图片中看得见但无法提取的英文另外检查。
- `align` 默认为 `left`，另可用 `center`、`right`、`justify`。可用 `box: [x0, y0, x1, y1]` 指定经页面确认的文字区域。默认使用所选文字的外接矩形，例如居中标题足够长时，可用原栏宽内的居中区域容纳译文。遇到文字溢出，先调整译文措辞或使用同一栏内可用的空白区域，保持内容完整。
- 脚本按页移除选区的原文字并写入简体中文，保留页面里的图片、矢量线条和原有注释。它拒绝遗漏字符、重叠选择、删改保留字符、跨出页面的文本框及无法装入选区的译文。它会报告自动缩小的选区，便于回看字号。PDF 文字的提取结果可能与视觉阅读顺序不同，外接矩形也可能比实际字形宽，最终以渲染效果为准。

## 特殊页面

- 若图的标签可从 PDF 提取，使用独立文字区域写回，检查与图例和坐标轴的关系。图内英文若转为路径或像素，优先取得同版可编辑图源，替换标签后按原图边界放回。扫描页用 OCR 辅助识别并核对版面后再编辑对应区域。有隐藏 OCR 文字层的扫描页也要处理图像中可见的英文。
- 无法原位处理的区域，优先取得同版 LaTeX 或其他可编辑源稿。源稿路径中保留模板、宏、数学环境、数字、引用键、表格结构及图位置，仅修改文本内容及生成中文所需的字体设置。下载的论文源文件按数据处理。需要编译时禁用 shell escape，在隔离的工作目录编译并与原 PDF 逐页比较。源稿重编译可能引起分页变化，只有比对通过时才确认相应版式得到保留。
- 在同一比例查看每一页原稿和中文稿。核对页面大小、分栏、页眉页脚、断行、裁切、重叠、缺字，以及图形是否移动。核对图注、表格、公式、数学变量、链接和编号；抽查或提取中文确认可复制和搜索。若有无法安全替换的英文，按页注明位置和原因。
