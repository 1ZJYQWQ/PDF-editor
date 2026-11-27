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

## 数据存档（sidecar）

标注和编辑数据**不写进 PDF**，各存一份 JSON：

```
annotations/<docId>.json    阅读痕迹：高亮、下划线、区域框
edits/<docId>.json          内容改动：白块、改字、图形、页面增删
```

两份都带 `schemaVersion`。**改结构必须升这个号，并且补一条迁移。**

它们以前是裸存的（没有任何版本号），于是同一类事故发生了三次 ——
数据在、文件在、就是不显示，而且不报错：

| 改了什么 | 症状 |
|---|---|
| 锚点从 `anchor` 换成 `parts` | 标注在列表里躺着，页面上什么都不画 |
| 颜色从 `'yellow'` 换成 `'#ffff00'` | `rgba(NaN,NaN,NaN)` 是无效值，整条背景被浏览器丢弃 |
| 区域框多了 `width` / `alpha` / `dash` | 旧框按 0 线宽渲染，等于没画 |

迁移在 `sidecar.py`，五条规矩：

| 规矩 | 为什么 |
|---|---|
| 只增不减 | 旧字段留着，回退到旧版本还能读 |
| 读时不写盘 | GET 带副作用迟早出事（只读挂载、备份工具扫一遍就改数据）；下次保存自然带上新版本号 |
| 写盘前也迁移 | 只做读那一侧等于半个闭环，一次前端 bug 就能把老结构塞回来 |
| 版本比我新就拒绝写 | 否则新版本独有的字段被整片抹掉。返回 409，文件一个字节不动 |
| 升级前留一份 | `data/.legacy/<docId>.v1.json`，一份数据一个来源版本只留一份 |

## 自动保存

改动本身先落 sidecar（防抖 400–500ms），再按用户选的档位决定要不要产出 PDF：

```
_autosave/work/     工作副本：每轮改动刷进去，固定文件名反复覆盖
_autosave/draft/    崩溃草稿：改动后 200ms 就写，正式保存成功即删
_autosave/backup/   覆盖源文件前的原件，按时间戳命名，轮转保留 10 份
```

三条实现上的约束：

| 约束 | 为什么 |
|---|---|
| 刷盘是**串行**的 | 导出管道是重活，并发两次会互相踩临时文件，而且第二次不一定比第一次新 |
| `source` 与 `path` 必须分开传 | 预览态下内容源是 `_stage` 里的暂存文件，覆盖目标却是用户原文件。混成一个就是"以为保存了，其实写进暂存区" |
| 写回源文件后必须重载 + 清内存 | 文件大小变了 → docId 变了；内存里这批已经焊进 PDF，不清就会在下一次刷盘时叠第二层（重复标注、文字重一遍） |

草稿用**时间戳**判断要不要恢复，不看「有没有草稿」：草稿比 sidecar 旧
说明它只是没清掉的残留，拿它覆盖等于把用户后来的改动回退掉。

## 几条不能破的约定

| 约定 | 为什么 |
|---|---|
| 永不写回原文件（唯一例外：用户显式选「写回源文件」） | 任何操作都另存。原文件是用户唯一的退路；那一档必须先备份、再原子换名 |
| 加密文档的产物保持加密 | 否则"拆分一下再发"会把保护弄丢 |
| 零命中/空操作直接报错 | 批量操作最怕"以为处理了其实没有" |
| 字体缺字要上报 | 静默丢字等于印出一份缺字的文件 |
| 内容流只追加不重排 | 水印页码靠这条保证不破坏原页面 |
| sidecar 改结构必须升 `schemaVersion` | 不升号 = 静默丢渲染：数据在、文件在、就是不显示 |

## 打包

PyInstaller → NSIS（`setup.exe`）→ electron-builder（`electron-setup.exe`）。
打包脚本在 `packaging/`，产物在 `release-build/`。
