# PDF 查看器 · 浏览器扩展版

接管浏览器里的 `.pdf`：自己画界面，**不需要服务器**。同一份 pdf.js、同一套配色，
但只保留"看"的部分。

## 装（开发者模式，30 秒）

1. Chrome 打开 `chrome://extensions`
2. 右上角打开「开发者模式」
3. 点「加载已解压的扩展程序」，选这个 `browser-ext/` 目录
4. 随便打开一个 `.pdf` 链接 —— 应该直接进到查看器

装好之后**点工具栏图标**，会弹出一个小窗（400×580），可以直接选文件看；
小窗里点右上角 `↗` 会把这个文件转到完整标签页里继续看（功能更全）。

## 两个入口

| 入口 | 适合 | 有什么 |
|---|---|---|
| **浮窗**（点图标） | 随手看一眼、对照资料 | 选文件 / 拖放、连续滚动、翻页、缩放（含 Ctrl+滚轮）、文本层可复制、注释只读、`↗` 转标签页 |
| **标签页**（点开 `.pdf` 自动进） | 正经读 | 上面全部 + 搜索高亮、缩略图、书签目录、旋转、反色、打印、下载、阅读位置记忆 |

两边共用 `lib/pdf.min.mjs` 与同一套配色；浮窗到标签页的交接走 IndexedDB
（PDF 字节不进 URL，也不受 `chrome.storage` 那 10MB 配额限制）。

## 留下什么

| 能力 | 状态 |
|---|---|
| 连续滚动、页码跳转、上一页/下一页 | ✅ 两边都有 |
| 缩放（−/＋/100%/适宽/整页）、旋转 | ✅ 旋转仅标签页 |
| **Ctrl + 滚轮缩放页面**（不是缩放整个浏览器） | ✅ 两边都有 |
| 文本层：选中、复制 | ✅ 两边都有 |
| Ctrl+F 搜索并高亮 | ✅ 标签页 |
| 缩略图侧栏（懒加载，只画看得见的） | ✅ 标签页 |
| 书签目录（点标题跳页） | ✅ 标签页 |
| PDF 自带的注释显示（高亮/下划线/链接/表单框） | ✅ 只读 |
| 注释便签的弹窗：点开看内容，点空白/`Esc`/× 关闭 | ✅ 两边都有 |
| **划词标注**：选中文字弹菜单（高亮 / 下划线 / 波浪线 / 删除线 / 笔记 / 复制 + 常用色），点标注可写笔记 / 换色 / 删除 | ✅ 标签页，按文档存 `chrome.storage.local` |
| 反色、打印、下载 | ✅ 标签页 |
| 阅读位置 / 缩放 / 反色记忆 | ✅ 存 `chrome.storage.local` |

## 去掉什么（以及为什么）

| 去掉的 | 原因 |
|---|---|
| 编辑 / 原位替换 / 段落回流 / 表格改行 | 这些是本机 Python 引擎（`pdfedit` + `pdfreflow`）算的，浏览器里没有等价实现 |
| 涂黑、表单新建、加密解密、数字签名 | 同上：需要真正的 PDF 写入与密码学栈 |
| Word ⇄ PDF | `docxpdf` / `pdfdocx` 是 Python |
| 扫描目录 / 文件列表 | 扩展没有"本地目录"这个概念；改成拖放 + 文件选择 |
| 自绘注释层 | 与 pdf.js 的注释层**重复渲染**，只留后者（划词标注是新的应用层，不重复） |
| 自绘编辑框 | 编辑功能没了，这一层自然也没有 |

## 这里刻意做的减法（"冗余渲染"清掉了什么）

1. **一页只有一个 canvas**：不再"自绘注释 canvas + 主画布"两套叠着画。
2. **只画看得见的页**：`IntersectionObserver` 按视口 ±1 屏渲染；百页文档也只画几张。
3. **缩放时只重画可见页**，并复用同一批 DOM 节点（不重建页面）。
4. **缩略图单独懒加载**（150px，`devicePixelRatio` 上限 2），不与正文共用画布。
5. **文本层按需生成**，搜索时复用已缓存的 `getTextContent()`，不重复解析。

## 已知限制

- **打印**用的是屏幕上已经画好的 canvas，所以清晰度等于当前缩放；要高清打印先按 200% 再打。
- 服务器直接吐 `Content-Type: application/pdf` 但 URL 不以 `.pdf` 结尾的链接，DNR 拦不到
  （DNR 的条件里没有 content-type）。这类只能下载后拖进来。
- `?file=` 取字节走 `fetch(credentials: include)`，目标站点需要允许跨域/带登录态；
  取不到时会提示改用「打开文件」。
- 文档很大（>200MB）时 `getDocument({data})` 会把整份读进内存。
- **划词标注只存在扩展里**（`chrome.storage.local`，键 `annot:<docKey>`）：
  不写进 PDF 字节，点「下载」拿到的仍是原文件；换浏览器/清扩展数据会丢。
  浮窗目前只读预览，划词标注在标签页里做和显示。

## 外观与交互上踩过的坑（改之前先读）

1. **注释弹窗不能只搬 js**：pdf.js 的 `AnnotationLayer` 只负责"点注释切换显示"，
   卡片样式在 `annotation_layer_builder.css` 里。只引 js 的结果是弹窗变成一坨
   没有定位的纯文本，点开后关不掉（只能再点注释）。→ 补了 `annot.css` + `annot.js`。
2. **关闭要"派发 click"**：pdf.js 内部有个私有的"钉住"开关，直接 `hidden = true`
   只藏视觉，开关还在真 → 下次点同一个注释会先"取消钉住"而不显示
   （表现为第一次点没反应）。走它自己的 toggle 才能连状态一起归位。
   但也别无条件派发：hover 打开时派发一次反而会钉住，所以"派发后看结果，还可见再派发"。
3. **`html, body` 要有定位上下文**：`#stage` 是 absolute，body 没有 `position`
   时会相对视口定位，窗口比 400px 宽时页面被撑大一倍（自测里一眼可见）。
4. **pdf.js 会 detach 传进去的 ArrayBuffer**：它把缓冲区 transfer 给 worker，
   之后 `byteLength` 是 0 —— 拿去 `new Blob()` 就是"下载一个 0 字节 PDF"。
   给 pdf.js 的必须是副本。
5. **`Ctrl+wheel` 必须 `passive:false`**：浏览器默认拿它缩放整页，CSS 拦不住，
   只有 `preventDefault()` 有效；监听写成 passive 的话浏览器会忽略它。
6. **缩放要先取消在途渲染（`invalidateRender`）**：`setScale` 把 `rendering` 清零后
   立刻启动新一轮 `render()`，而上一轮的 `page.render()` 还没结束 → pdf.js 抛
   `Cannot use the same canvas during multiple render() operations.`
   （Ctrl+滚轮连滚几格必现）。现在每页有 `gen` 代次 + `rec.task`（RenderTask），
   作废时先 `task.cancel()`（它同步释放 canvas）再重画；代次不匹配的旧轮次自己退出。
7. **Link 注释要 `linkService`，而且得给 `render()` 而不是构造函数**：pdf.js 4.x 的
   `AnnotationLayer` 构造函数压根不收 `linkService`，`render({ annotations, linkService })`
   才会把它分发给每个元素。不给就 `TypeError: Cannot read properties of undefined
   (reading 'addLinkAttributes')` —— 整页注释（连高亮/批注一起）都被 catch 成"渲染失败"，
   只剩兜底的"只画链接"。`annot.js` 的 `createLinkService` 实现注释层会用的 6 个方法，
   URI 只放行 http(s)/mailto/tel（防 `javascript:`），链接一律新标签打开。

8. **`.annotationLayer` 容器要 `pointer-events:none`**：它和页面一样大，又盖在
   文本层（`z-index:2`）上面；不设穿透的话，点在文字上的事件全被这个空 div 吃掉，
   **选不了字、拖动不跟手**（用户报"鼠标无法滑动"就是它）。只有真正的注释元素
   （`section` / `a` / 弹窗）恢复 `pointer-events:auto`。

9. **划词标注的页号要读 `rec.el.dataset.page`，扩展的 rec 没有 `num` 字段**
    （本地版有）：一开始照搬 `items.filter(a => a.page === rec.num)`，`rec.num` 是
    `undefined`，标注全被过滤掉 —— 数据存进去了、菜单也弹了，页面上却一个矩形没有，
    还不报错。另：选区锚点用 `Range.getClientRects()` 按字符区间取矩形，再按行合并；
    `annotationLayer` 之上另起 `.markupLayer`（`z-index:4`），只有 `.mk` 接收点击。

10. **选区蓝底高度 = 字体字面框（ascent+descent），不是 `line-height`**：pdf.js
   文本层的 span 用通用名 `serif` / `sans-serif`，中文 Windows 的 Chrome 把它解析到
   系统默认字体，字面框高达 **1.445em** → 选区蓝底比字高一截、压到上下行（参考文献
   几行叠成一片）。改成 CSS `@font-face` + `src:local(...)` 钉到具体字体，并用
   `ascent-override:85% / descent-override:20%` 把字面框压到 1.05em；`textfont.js`
   在 `getTextContent()` 后把 `styles[*].fontFamily` 换成这些自定义族名
   （pdf.js 用 canvas 量 ascent 比例摆 span，canvas 也认覆盖度量，基线自动对齐）。
   ★ `line-height` 改不动选区框高度，只能改字体度量。

## 自测

```bash
python test/selftest.py
```

用例，判据都是硬的（任一不满足退出码 1）：

| 用例 | 检查 |
|---|---|
| A 完整查看器 | 页数、canvas 尺寸、文本层 span、**字节副本没被 detach**、Ctrl+滚轮被接管且缩放变大 |
| B 浮窗 + 注释弹窗 | 浮窗能画页面；点注释出卡片（有尺寸/圆角/阴影/关闭按钮/不越出页面）；点空白关、`Esc` 关、关了还能再开 |
| C 浮窗→标签页交接 | IndexedDB 存取的字节与原文件等长、名字对、**只能取一次**、取回的字节能被查看器直接打开 |
| D 连续缩放不冲突 | 同步连调 6 次 `setScale` 不撞 canvas（无 `same canvas` 告警、最终页画完） |
| E 标签页注释层 | 链接注释（`section.linkAnnotation a`）href/target 正确、方形批注在、弹窗能开；空白处点击穿透、注释处仍命中 |
| F 选区蓝底贴字 | 紧行距三行 Times：span 用 `PDFText*`、选区框 ≈1.05em、相邻两行蓝底不重叠 |
| G 划词注释 | 选中→菜单出现（高亮…复制）→点高亮点出 `.mk-highlight` 并写进存储→点标注弹气泡写笔记保存（`has-note`）→再点删除（存储变 `[]`） |

`test/annot.pdf`、`test/dense.pdf` 由脚本现场生成，不依赖主程序的 Python 引擎。
`test/cdp.mjs` 是最小 CDP 客户端（不依赖 puppeteer），以后验界面也能用。

## 目录

```
manifest.json      MV3 清单（action.default_popup 指向浮窗）
background.js      装动态 DNR 规则：把 .pdf 主导航重定向到 viewer.html?file=
popup.html/css/js  浮窗（点图标弹出，400×580）
viewer.html/css/js 标签页里的完整查看器
annot.js/css       注释弹窗：外部点击关闭 / Esc / 位置夹进页面 / 卡片样式
markup.js/css      划词标注：菜单 / 页面覆盖层 / 笔记气泡 / chrome.storage.local 按文档保存
textfont.js        文本层字体族映射（配合 CSS 的度量覆盖，压紧选区蓝底）
store.js           浮窗 → 标签页的字节交接（IndexedDB，一次性）
lib/               pdf.min.mjs + pdf.worker.min.mjs（与主程序同一份）
icons/             gen_icons.py 生成，零依赖
test/              自测（打包发布前可以删掉整个目录）
```
