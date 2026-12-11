<!--
维护规则：
- 本文件遵循 Keep a Changelog 1.1.0 与 Semantic Versioning 2.0.0。
- [未发布] 在最上面；已发布版本按新到旧排列，必须带日期（YYYY-MM-DD）。
- 只记录用户可见的改动，分组为 Added / Changed / Deprecated / Removed / Fixed / Security，只显示非空分组。
- 发布时：把 [未发布] 改为“[X.Y.Z] - 日期”，再在最上面新建空的 [未发布]，并补版本对比链接。
- 因严重 bug 撤下的版本标 [YANKED]，不要删掉条目。
- 版本号不带 v，git tag 带 v；compare 链接里的版本号与实际 tag 名逐字一致。
- fork 仓库（可选）：用 +fork.N 时，N 是构建元数据，不参与优先级比较；换上游基线时 N 重置为 1。
- fork 仓库（可选）：改动被上游收录后，原条目加删除线并注明收录版本、日期、PR 号；可加「上游收录情况」小节汇总。
-->

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/lang/zh-CN/).

本文件从 0.2.0 开始记录，此前版本不做逐条追溯。

## [未发布]

## [0.4.0] - 2026-12-11

### Added

- 新增截图 OCR 翻译热键：框选屏幕区域后由视觉模型识别原文，再复用现有翻译链路输出译文；截图全程内存处理，不落盘
- 新增按模型配置动态加载 presets 的机制，内置 DeepSeek OCR preset
- 译文公式本地符号化：`$...$` 内的 LaTeX 转为 ε、a/b、√x 等可读文本，由 `formula_style` 配置切换（`unicode` 默认 / `latex` 保留原样），流式仅在公式未闭合时缓冲，不影响普通文本逐块显示
- 截图 OCR 框选时整屏压暗、选区内恢复原亮度，并显示操作提示与选区尺寸；框选期间右上角状态栏保持在遮罩之上可见
- 译文弹窗右侧外面新增圆形大头针按钮（顶边与弹窗平齐，弹窗移动时跟随；图标为直立图钉轮廓：平顶、窄颈、外扩下摆、短针尖），点击后转为独立固定窗：顶部显示「译文已固定」与 × 关闭按钮，拖动顶部可移动，固定窗不再随新翻译任务被复用或改写

### Changed

- 配置键更名：`active_model` → `active_translate_model`、`ocr_model` → `active_ocr_model`，OCR 键 `ocr_prompt`/`ocr_show_source`/`ocr_timeout_s`/`ocr_region_timeout_s` → `ocr_recognition_prompt`/`ocr_show_recognized_text`/`ocr_request_timeout_s`/`ocr_selection_timeout_s`；旧键不再兼容，启动时提示迁移
- 移除提示词末尾的公式说明，避免模型把它当正文复述
- 右上角状态栏新增独立的「框选」配色态（琥珀色强调条）；OCR 识别完成后明确切换为「翻译中...」

### Fixed

- OCR 截图失败时状态栏不再停留在「框选区域，Esc 取消」
- 点击已固定的译文窗不再被误判为「点击译文窗外部」而关掉当前译文弹窗
- 固定译文窗拖动改为位移阈值触发，消除按下后先僵住 300ms 再突然跳动的起步卡顿（点标题仍不会误挪窗口）

## [0.3.1] - 2026-11-30

### Added

- 启动时在控制台打印当前生效的平台与模型配置，右上角状态栏同步显示模型简称
- 新增 `hint_error_duration_ms` 配置，控制状态栏错误文案的保持时长（默认 3000 毫秒，`0` 表示不保持）

### Changed

- 译文弹窗默认尺寸调大到 36 字符 × 12 行，减少长译文触发滚动的频率
- 翻译失败时状态栏显示带原因的简略报错并保持 3 秒，下一次热键立即打断切回「翻译中」；控制台保留完整异常信息
- 流式翻译收到部分内容后失败时按失败处理，不再把半截译文当作成功结果

### Fixed

- 翻译失败时右上角状态栏不进入「出错」状态、错误提示一闪而过的问题
- 错误提示复用流式译文窗时窗口缩小、位置跳动的问题，现在保持原尺寸与位置
- 流式失败后迟到分块覆盖「翻译失败」、以及错误文本被写进下一轮译文窗的问题
- 鼠标靠近屏幕边缘时译文弹窗被裁切的问题：按右下→左下→右上→左上依次选位，都放不下时夹进屏幕；跨屏使用虚拟桌面范围，流式译文按最大高度预留位置
- 流式译文每增加一行时已显示文字跳动的问题：调整弹窗高度后立即刷新几何，避免 `see(END)` 按旧视口滚动
- 标点到达时已显示的中日韩文字被整段重排到下一行的问题：弹窗改为按字符折行
- 流式追加几个字（未新增行）时整屏文字轻微上跳后弹回的问题：去掉每帧多余的布局刷新，内容放得下时不再调用 `see(END)`
- 英文单词被从中间拆到下一行的问题：改为按字体宽度自行折行，中文按字断行、英文单词整体换行，已显示的行冻结不再重排
- 流式刷新改为增量追加，不再整段删光重插；仅在视口原本停在底部时自动跟随，用户滚上去读旧内容时不会被拽回
- 修复偶发的「Tcl_AsyncDelete: async handler deleted by the wrong thread」报错闪退：所有 Tkinter 窗口改由同一个常驻线程创建与销毁，其它线程通过队列投递 UI 操作
- 修复热键有时要连按两次才触发的问题：去抖槽原先按 pynput 按键对象的 `char` 比较，Shift+字母按下/松开时 `char` 不同（`E`/`e`）导致槽位清不掉、后续热键被吞，现在按虚拟键码（VK）比较

## [0.3.0] - 2026-11-26

### Added

- API 密钥改为独立存储在用户数据目录，不再写入 `data/config.toml`；新增 `pixi run config set-key` 写入密钥，配置查看、命令行读取与日志只显示脱敏状态
- 译文弹窗字体与字号可通过 `tooltip_font_family` / `tooltip_font_size` 配置，未配置时沿用原内置字体

### Changed

- 配置参考与 README 补充密钥存储说明，配置模板移除 `api_key` 字段

### Fixed

- 弹窗高度改为按控件实际折行数伸展，修复字号变化后估算偏小导致末行被裁的问题

## [0.2.0] - 2026-11-25

### Added

- 命令行查看与修改配置（`pixi run config show / get / set`），保留原注释与排版，写入前后自动校验
- 统一终端日志格式，每轮翻译结束输出耗时与 token 统计
- 深浅主题切换：浅色为便签黄弹窗 + 白底提示框，深色为深灰配色
- 右上角提示框按等待、翻译中、出错、退出四种状态改变强调条颜色
- 弹窗加大字号与留白，边框和选中高亮从主题色推导；译文排版去掉多余空白

### Changed

- README 精简并拆分文档到 `docs/`，补充运行截图
- 采用 MIT 许可证，版本号升至 0.2.0

### Fixed

- 显式设置 `theme` 后，旧颜色字段仍覆盖浅色模式配色的问题

[未发布]: <https://github.com/llql1211/LLMTranslator/compare/v0.4.0...HEAD>
[0.4.0]: <https://github.com/llql1211/LLMTranslator/compare/v0.3.1...v0.4.0>
[0.3.1]: <https://github.com/llql1211/LLMTranslator/compare/v0.3.0...v0.3.1>
[0.3.0]: <https://github.com/llql1211/LLMTranslator/compare/v0.2.0...v0.3.0>
