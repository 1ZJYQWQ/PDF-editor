# 架构与开发

## 跑起来

需要 Python 3.9+，**不需要装任何第三方包**。

```
python server.py            # 启动本地服务，默认 http://127.0.0.1:8000/
python server.py --browser  # 同时打开浏览器
```

常用参数：

| 参数 | 作用 |
|---|---|
| `--port 8700` | 换端口 |
| `--dir "D:\docs"` | 指定扫描目录（可以给多个） |
| `--export-dir` / `--edits-dir` / `--annot-dir` | 分别重定向产物与暂存目录 |
| `--no-browser` | 不起浏览器 |
| `--no-check` | 跳过启动自检 |

开发和测试时**一定要把 `--export-dir`、`--edits-dir`、`--annot-dir` 指到临时目录**，
否则会写进你的真实数据目录。

## 代码地图

后端（Python 标准库）：

| 文件 | 职责 |
|---|---|
| `server.py` | HTTP 服务、路由、请求校验（Host / Origin / Content-Type / 自定义头四道闸） |
| `pdfcrypt.py` | 加密算法：RC4 40/128、AES-128、AES-256 R5/R6 |
| `pdfedit.py` | 内容流编辑、字体资源挂载、水印与页码 |
| `pdfbatch.py` | 打开文档（含口令）、拆分、合并、范围导出 |
| `pdfredact.py` | 涂黑：从内容流删字形 |
| `pdfreflow.py` | 段落模型、重新折行、避头尾 |
| `pdfpara.py` | 段落切分（按基线、行距、缩进推断） |
| `pdffont.py` | TTF 子集化 |
| `pdfimage.py` | PNG / JPEG 解码与嵌入 |
| `pdfannot.py` | 注释对象 |
| `pdfnew.py` | 从零生成空白 PDF |

前端（原生 ES 模块，无构建步骤）：

| 文件 | 职责 |
|---|---|
| `static/app.js` | 主控：渲染、工具栏、模式切换、事件分发 |
| `static/core.js` | 文档状态与页面渲染（pdf.js） |
| `static/edit.js` | 编辑对象、选中、多选、对齐分布 |
| `static/textedit.js` | 双击原地改字的那一层 |
| `static/batch.js` | 批量：拆分合并、查找替换、关键词涂黑、水印页码 |
| `static/annot.js` | 标注 |
| `static/tabs.js` | 多标签 |
| `static/geom.js` | 几何换算（PDF 坐标 ↔ 屏幕坐标） |
| `static/input.js` | 浮层与焦点管理、Esc 分层 |
| `static/lang/*.js` | 界面词条 |

更细的进程模型、数据模型、五个核心概念见仓库里的
[`docs/ARCHITECTURE.md`](https://github.com/1ZJYQWQ/PDF-editor/blob/main/docs/ARCHITECTURE.md)。

## 测试

```
python run_tests.py      # 全部套件
python check.py          # 前端静态自检（语法 + 未定义标识符 + DOM id）
python i18ncheck.py      # 词条完整性（中英对照）
```

`run_tests.py` 跑的是独立脚本，每个套件自己造样例、自己断言，不依赖外部文件。
新增模块**必须同时**做两件事：

1. 加进 `run_tests.py` 的套件表
2. 前端模块加进 `check.py` 的 `FILES` 清单

漏掉第 2 条的话，那个文件改坏了自检照样"全过"——这个坑踩过。

## 几条不能破的约定

| 约定 | 为什么 |
|---|---|
| 永不写回原文件 | 任何操作都是另存。原文件是用户唯一的退路 |
| 加密文档的产物保持加密 | 否则"拆分一下再发"会把保护弄丢 |
| 零命中/空操作直接报错 | 批量操作最怕"以为处理了其实没有" |
| 字体缺字要上报 | 静默丢字等于印出一份缺字的文件 |
| 内容流只追加不重排 | 水印页码靠这条保证不破坏原页面 |

## 打包

PyInstaller → NSIS（`setup.exe`）→ electron-builder（`electron-setup.exe`）。
打包脚本在 `packaging/`，产物在 `release-build/`。
