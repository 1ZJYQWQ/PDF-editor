# V1.2.1-pre

水印页码、多选对齐，以及一批"看得见"的修复。

Watermark & page numbers, multi-select, and a batch of visible fixes.

---

## 简体中文

### 🧾 页面加工：水印 / 页码

工具栏「导出」组里新增的按钮。一张表单同时管两件事，哪一项留空就跳过哪一项。

- **水印**：斜排文字，可平铺整页或只放正中；字号、颜色、透明度、角度都能调
- **页码**：模板自由写，6 个位置，可设起始页、可跳过首页
- 两者都能限定页码范围（`1-3,5`）
- 产物另存到导出目录，原文件不动；加密文档的产物保持同一套加密参数

页码模板认 8 个变量：

| 变量 | 含义 | 第 3 页 / 共 12 页 |
|---|---|---|
| `{n}` | 当前页号 | `3` |
| `{total}` | 末页页号 | `12` |
| `{roman}` / `{ROMAN}` | 小写 / 大写罗马 | `iii` / `III` |
| `{cn}` | 中文数字 | `三` |
| `{roman_total}` / `{ROMAN_total}` | 末页的罗马数字 | `xii` / `XII` |
| `{cn_total}` | 末页的中文数字 | `十二` |

`{{` `}}` 表示字面花括号。写错的变量（`{page}`）会直接报错并列出可用名字，
不会印到页脚上。

实现上是**只追加、不重排**：在原页 `/Contents` 后面接一段新内容流，原有绘制指令
一个字节不动。所以字体、图片、链接、注释都不受影响 —— 唯一的代价是原页脚已有
页码时会和新的叠在一起，换个位置即可。

### 🖱️ 多选与对齐

- 空白处拖拽框选，`Shift` 点击加选
- 选中多个对象后，上方出现操作条：左/中/右、上/中/下对齐，水平/垂直等距
- 拖动任意一个，整组跟着移动；撤销是一步退回整组

### 🔑 加密文档的操作入口

加密文件不再只有"能打开"：合并、拆分、涂黑、加水印、按范围导出，遇到加密文档
都会弹一次口令框，解锁后照常处理，**产物保持同一套加密参数**。

### 📖 在线文档

新增 GitHub Wiki：页码变量、水印参数、快捷键、涂黑语义、加密档位、报错对照。
应用里的说明文字相应收短，需要细节时点弹窗右上角的 `?`。

### 🐛 修复

- **搜索高亮、拖选、标注锚点偏左** —— 文字层的字体和 PDF 不一致，整行靠 `scaleX`
  压回去时中间字符跟着缩；另外 pdf.js 会把连续空格合并掉，少一个空格宽。
  现在字体映射到度量兼容的 Arial，空格差额补在空格上。200% 缩放下偏移从 6px 降到 0.02px
- **双击正文，标题被折成两行** —— 编辑层宽度只取了段落框，而编辑层字体比原字体宽 7%。
  改为按实测宽度兜底撑开（上限夹在页面右边界）
- **加密文件 + 普通文件合并，产物是噪点** —— JPEG 流不解码却被移除了 `/Filter`
  声明，阅读器把压缩数据当成裸像素画。现在只有真正解码过的流才删声明
- **窄窗口下搜索框被挤出可视区** —— 1280 宽时整个搜索块被推到屏幕外 170px。
  移到固定工具栏，宽度不足时收成图标
- **某些段落拒绝修改（字数对不上）** —— 标准 14 字体没有 `ToUnicode` 表，
  字符映射查不到就判为"原文不符"。现在回退到 `cp1252` 解码
- **合并时勾选"点了没反应"** —— Chrome 的"取消激活"语义会在 `preventDefault`
  之后回滚 `checked`，视觉上没变化
- **对象操作条跑到页面外** —— 坐标换算函数的第一个参数是页码，被当成了 x

### 🔒 安全

本机服务只监听 127.0.0.1，但仍然加了四道闸：

- **Host 白名单** —— 挡 DNS 重绑定（恶意网页把自己的域名解析到 127.0.0.1）
- **Origin / Sec-Fetch-Site 校验** —— 跨站 POST 直接拒
- **Content-Type 校验** —— `text/plain` 的跨站表单提交进不来
- **自定义请求头** —— 要求 `X-PDFViewer-Client: 1`，浏览器跨站请求带不上

另外：`/api/file` 与 `/api/open` 只接受 PDF；解压有上限（防解压炸弹）；
扫描目录有 8 秒预算。

### 📦 升级

覆盖安装即可。数据在 `%APPDATA%\PDFViewer`，不动。四个包共用同一份数据目录。

从 `V1.1.x` 升上来的话，这一版补齐了加密导入导出、水印页码、多选对齐，
以及上面那七项修复。

---

## English

### What's new

- **Watermark & page numbers** — one form, both jobs. Tiled or centred watermark
  (size, colour, opacity, angle); page numbers with a free-form template,
  6 positions, custom start, skip-first-page. Both can be limited to a page range.
- **Page-number template variables** — `{n}` `{total}` `{roman}` `{ROMAN}` `{cn}`
  `{roman_total}` `{ROMAN_total}` `{cn_total}`. `{{` `}}` for literal braces.
  Unknown variables are rejected instead of being printed on every page.
- **Multi-select** — drag a marquee, `Shift`-click to add. Align left/centre/right,
  top/middle/bottom; distribute horizontally/vertically. Dragging one moves the group.
- **Encrypted input everywhere** — merge, split, redact and stamp now ask for the
  password and keep the output encrypted with the same parameters.
- **Online docs** — a GitHub wiki covering the above. In-app explanations were
  shortened; the `?` in each dialog opens the relevant page.

### Fixes

- Search highlights, text selection and annotation anchors were shifted left at
  high zoom (font mismatch plus a dropped space; now 0.02 px at 200%)
- Double-clicking a heading wrapped it onto two lines (editor width now measured)
- Merging an encrypted file with a plain one produced noise (JPEG streams lost
  their `/Filter` declaration while still compressed)
- The search box was pushed off-screen in narrow windows
- Some paragraphs refused edits ("character count mismatch") on fonts without
  a `ToUnicode` table
- Merge checkboxes appeared unresponsive (Chrome reverts `checked` after
  `preventDefault`)
- The object toolbar could land outside the page (page number passed as x)

### Security

The local server now validates `Host` (DNS rebinding), `Origin` /
`Sec-Fetch-Site`, `Content-Type`, and a custom `X-PDFViewer-Client` header.
`/api/file` and `/api/open` only accept PDFs; decompression is capped.

### Upgrade

Install over the previous version. Data stays in `%APPDATA%\PDFViewer`.
All four packages share the same data directory.
