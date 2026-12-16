# V1.2.4

页面加工、数字签名、Word 双向、可编辑的图形对象，外加一个接管浏览器的 PDF 扩展。

Page tools, digital signatures, Word round-trip, editable graphics — plus a browser extension.

> 安装包随后补挂。

---

## 简体中文

### 🧾 页面加工：水印 / 页码 / 裁剪 / 导出图片

- **水印**：斜排文字，整页平铺或只放正中；字号、颜色、透明度、角度可调
- **页码**：模板 8 个变量（`{n}` `{total}` `{roman}` `{ROMAN}` `{cn}` `{roman_total}` `{ROMAN_total}` `{cn_total}`），6 个位置，可设起始页、跳过首页；写错的变量直接报错
- **裁剪**：拖框或填毫米，只改可见区域（`/CropBox`）——被裁掉的文字仍在文件里、仍可搜索复制，和「涂黑」不是一回事；带 `/Rotate` 的页跳过并上报
- 都能限定页码范围（`1-3,5`）；产物另存，原文件不动；加密文档的产物保持同一套加密参数
- **导出图片**：按 72 / 150 / 200 / 300 DPI 重新渲染成 PNG / JPEG，当前页或全部页
- **多选与对齐**：框选 / `Shift` 加选，左中右、上中下对齐，水平/垂直等距，整组拖动，一步撤销

### ✍️ 数字签名与签名核对

- 用自己的 X.509 证书签名（RSA PKCS#1 v1.5 + SHA-256），支持 B-B，可选 TSA 的 B-T 时间戳
- 导入 PKCS#12（`.pfx` / `.p12`）证书；证书与私钥只留在本机
- 签出来的普通批准签名，Acrobat 与开源工具都能验
- **核对任意 PDF 的签名**：重算文件摘要、验签名值、解时间戳、读 DocMDP 的 P 值、查证书有效期；别人签的也能读
- 范围：只做 B-B / B-T；不做 LT / LTA，不做证书链验证（自签证书显示「完整性通过」只代表文件没被改）

### 🔁 Word 双向

- **PDF → Word**：标题层级按结构树（无标签时按书签）还原，补全字符样式继承，表格、页眉页脚（`PAGE` 域）、下划线/删除线/底纹/上下标、Word 水平线都在；导出的 `.docx` 能直接改
- **Word → PDF**：读 `.docx` 声明算布局——页面/边距/字号/缩进、`docGrid` 行距、断行（词原子 + 中文禁则 + 标点压缩/悬挂 + 两端对齐）、表格（列宽/跨列/表头重复/单元格折行）、分栏、编号列表、页眉页脚 `PAGE` 域
- 分页优先采用 Word 记下的 `lastRenderedPageBreak`，页数与 Word 对齐；某页多出一两行时只收紧该页行距 1~2%，不裁字
- 行内图片支持 PNG / JPEG；浮动图（`wp:anchor`）支持四周型 / 上下型（tight / through 按四周型近似，只对下方行生效）

### 🖼️ 图形对象

- PDF 里的图片与矢量路径（`re / m / l / c / S / f / Do`）可点选、拖动、删除、换图
- 平移与换图只追加独立的 `q … cm … Q` 块或改 XObject 引用，原有内容流一个字节不动

### 🧩 浏览器扩展 0.3.0（`browser-ext/`）

- 接管浏览器里的 `.pdf` 链接，用同一份 pdf.js 自己画界面，不需要服务器
- **浮窗**（点工具栏图标）：选文件 / 拖放、连续滚动、翻页、缩放、Ctrl+滚轮、文本层可复制、注释只读、`↗` 转标签页
- **标签页查看器**：搜索高亮、缩略图、书签目录、旋转、反色、打印、下载、阅读位置记忆
- **划词标注**：选中文字弹菜单——高亮 / 下划线 / 波浪线 / 删除线 / 笔记 / 复制 + 常用色；点标注可写笔记、换色、删除；存 `chrome.storage.local`，不写回 PDF
- 限制：只拦 URL 以 `.pdf` 结尾的导航；不写回 PDF 字节；浮窗只读不划词

### 🐛 修复与打磨

- **选区蓝底压行 / 偏移**：文本层换用带度量覆盖的本地字体（`ascent-override 85% / descent-override 20%`），蓝底从 1.45em 降到 1.05em，贴合字形（本地版 + 扩展）
- **原位替换叠字**：被删字形用 TJ 数值补回宽度、基线落回原字形位置；新字优先复用原字体
- **页面归一化按 CropBox 原点**：之前裁剪框偏移的文件字会画歪
- **Word 表格表头跨页重复**（`w:tblHeader`）现在真的生效
- **扩展**：链接注释补 `linkService`；`.annotationLayer` 容器穿透不再吃鼠标；连续缩放不再撞同一 canvas；选区蓝底不再叠行
- 1.2.1 的修复一并包含：文字层度量/空格偏移、双击标题被折成两行、加密文件合并噪点、窄窗口搜索框被挤出、合并复选框点不动、对象操作条跑出页面等
- **安全**：本机服务加 Host 白名单、Origin / Sec-Fetch-Site 校验、Content-Type 校验、自定义请求头；只收 PDF，解压有上限

### 📦 升级

- 覆盖安装即可，数据在 `%APPDATA%\PDFViewer` 不动
- 浏览器扩展需在 `chrome://extensions` 重新加载

---

## English

### 🧾 Page tools: watermark / page numbers / crop / image export

- **Watermark**: rotated text, tiled or centered; size, color, opacity and angle adjustable
- **Page numbers**: 8 template variables (`{n}` `{total}` `{roman}` `{ROMAN}` `{cn}` `{roman_total}` `{ROMAN_total}` `{cn_total}`), 6 positions, start page, skip first page; unknown variables are rejected
- **Crop**: drag a box or type millimeters; changes only `/CropBox` — cropped text stays searchable and copyable (not redaction); rotated pages are skipped and reported
- Page ranges (`1-3,5`) for all of them; output saved separately, original untouched; encrypted inputs keep the same encryption
- **Image export**: 72 / 150 / 200 / 300 DPI to PNG / JPEG, current page or all pages
- **Multi-select & align**: box select / Shift+click, six-way alignment, horizontal/vertical distribute, group drag, single undo step

### ✍️ Digital signatures & verification

- Sign with your own X.509 certificate (RSA PKCS#1 v1.5 + SHA-256); B-B, optional B-T timestamp via TSA
- Import PKCS#12 (`.pfx` / `.p12`) certificates; keys never leave the machine
- Verification reads `/Sig` in any PDF: recomputes the digest, checks the signature, parses timestamps, reports DocMDP P and certificate validity
- Scope: B-B / B-T only; no LT / LTA, no certificate-chain validation

### 🔁 Word round-trip

- **PDF → Word**: heading levels from the structure tree (or bookmarks), character-style inheritance, tables, headers/footers (`PAGE` fields), underline/strike/shading/super/subscript, horizontal rules; the `.docx` is editable
- **Word → PDF**: layout computed from the `.docx` declarations — page/margins/font size/indents, `docGrid` line spacing, line breaking (word atoms + CJK kinsoku + punctuation compression, justified), tables (column widths, spans, repeating headers, cell wrapping), columns, numbered lists, `PAGE` fields
- Pagination follows Word's `lastRenderedPageBreak`; when a page overflows by a line or two, only that page's line spacing tightens 1–2% — no clipped text
- Inline images (PNG / JPEG); floating images (`wp:anchor`) square / top-bottom wrapping (tight / through approximated as square, affects text below only)

### 🖼️ Editable graphics

- Images and vector paths (`re / m / l / c / S / f / Do`) can be selected, moved, deleted, replaced
- Moves append an isolated `q … cm … Q` block; replacement swaps the XObject reference; original content streams are untouched

### 🧩 Browser extension 0.3.0 (`browser-ext/`)

- Takes over `.pdf` navigations and renders with the same pdf.js, no server needed
- **Popup** (toolbar icon): file picker / drop, scroll, page nav, zoom, Ctrl+wheel, copyable text layer, read-only annotations, `↗` opens in a tab
- **Tab viewer**: search highlighting, thumbnails, outline, rotate, invert, print, download, reading position memory
- **Markup**: select text → highlight / underline / wavy / strike / note / copy with palette; click a mark to add a note, recolor, delete; stored in `chrome.storage.local`, never written back to the PDF
- Limits: only URLs ending in `.pdf`; no write-back; popup is read-only

### 🐛 Fixes & polish

- **Selection highlight too tall / offset**: text layer now uses local fonts with `ascent-override 85%` and `descent-override 20%` — 1.05em instead of 1.45em (app + extension)
- **Overlapping text after in-place replacement**: removed glyphs are width-compensated via TJ numbers, baseline restored; original font reused when possible
- **Page normalization now uses the CropBox origin** (cropped files had glyphs drawn off-position)
- **Word repeating table headers** (`w:tblHeader`) now actually repeat
- **Extension**: link annotations get a `linkService`; the annotation layer no longer swallows mouse events; rapid zoom no longer reuses a canvas mid-render
- Includes the 1.2.1 fixes: text-layer metrics / space offset, wrapped title on double-click, garbled encrypted merge output, search box pushed off narrow windows, merge checkbox, off-page object bar, etc.
- **Security**: the local server now enforces a Host allowlist, Origin / Sec-Fetch-Site and Content-Type checks, plus a custom request header; PDF only; decompression limits

### 📦 Upgrading

- Install over the old version; data in `%APPDATA%\PDFViewer` is untouched
- Reload the browser extension in `chrome://extensions`
