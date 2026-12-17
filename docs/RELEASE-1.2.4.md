# V1.2.4

## 简体中文

- **页面加工**：水印、页码（8 个模板变量）、裁剪（只改 CropBox）、导出图片（72–300 DPI）；支持页码范围与多选对齐
- **数字签名**：X.509 证书签名（B-B / B-T 时间戳），导入 PKCS#12；可核对任意 PDF 的签名
- **Word 双向**：PDF → 可编辑 `.docx`（标题 / 表格 / 页眉页脚等）；`.docx` → PDF（按文档声明的版式与分页排）
- **图形对象**：图片与矢量路径可选中、拖动、删除、换图
- **浏览器扩展 0.3.0**：接管 `.pdf` 链接；浮窗选文件浏览；标签页查看器；选中文字可高亮 / 下划线 / 波浪线 / 删除线 / 笔记（本地保存，不写回 PDF）
- **应用内打印**：桌面版点「打印」直接弹打印对话框，不再交给系统默认阅读器
- **修复**：选区蓝底过高、原位替换叠字、CropBox 偏移、重排后段落被拆碎、Word 表头跨页重复等
- **安全**：本机服务加入 Host / Origin / 请求头校验，只收 PDF，解压有上限

四个安装包内容相同：Electron / 浏览器 × 安装 / 免安装。覆盖安装即可，数据在 `%APPDATA%\PDFViewer` 不动。
浏览器扩展单独在 `PDFViewer-extension-0.3.0.zip`：解压后在 `chrome://extensions` 开启开发者模式 →「加载已解压的扩展程序」；已装旧版的重载即可。

## English

- **Page tools**: watermark, page numbers (8 template variables), crop (CropBox only), image export (72–300 DPI), page ranges, multi-select alignment
- **Signatures**: X.509 signing (B-B / B-T timestamp), PKCS#12 import, verify signatures in any PDF
- **Word round-trip**: PDF → editable `.docx`; `.docx` → PDF using the document's declared layout and pagination
- **Graphics**: images and vector paths can be selected, moved, deleted, replaced
- **Browser extension 0.3.0**: takes over `.pdf` links; popup viewer; tab viewer; highlight / underline / wavy / strike / note on selected text (stored locally, never written back)
- **In-app printing**: in the desktop app, Print opens the print dialog directly instead of handing off to the system PDF reader
- **Fixes**: selection highlight height, overlapping text after replacement, CropBox offset, paragraphs split after reflow, repeating Word table headers, and more
- **Security**: Host / Origin / header checks on the local server; PDF only; decompression limits

Same build in all four installers: Electron / browser, installer / portable. Install over the old version; data in `%APPDATA%\PDFViewer` is untouched.
The browser extension ships separately as `PDFViewer-extension-0.3.0.zip`: unzip it, then in `chrome://extensions` enable Developer mode → "Load unpacked"; reload if you already had an older version.
