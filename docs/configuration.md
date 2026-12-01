# 配置参考

普通配置集中在 `data/config.toml`；**API 密钥不放在该文件里**，而是单独存到用户数据目录的密钥文件中（见下文）。首次使用请复制模板：

```bash
copy data\config.example.toml data\config.toml   # Windows
cp data/config.example.toml data/config.toml     # Linux/macOS
```

模板中每一项都有简要注释。平台与模型分开配置，模型通过 `platform` 引用平台。也可以用命令行修改，见 [README 的命令行配置](../README.md#命令行配置)。

## 密钥存储

密钥保存在仓库之外的独立文件，默认路径：

- Windows：`%APPDATA%\LLMTranslator\credentials.toml`
- macOS：`~/Library/Application Support/LLMTranslator/credentials.toml`
- Linux：`~/.config/llmtranslator/credentials.toml`

可用环境变量 `LLMTRANSLATOR_CREDENTIALS` 指定其他位置。文件是普通 TOML，形状如下（值为明文，请不要提交或分享）：

```toml
[platforms]
paratera = "sk-xxx"
```

用命令行写入，密钥不会出现在配置文件里，也不会回显到终端：

```bash
pixi run config set-key paratera sk-xxx
pixi run config set-key paratera          # 省略值时从标准输入读取，避免留在命令历史
```

`pixi run config show` 只显示密钥文件位置与「已隐藏 / 未设置」状态。程序启动时才把密钥与配置在内存里合并；只有拿到了密钥的平台才会走 OpenAI 兼容格式，没拿到密钥的走 Ollama 原生格式。

兼容旧配置：如果 `config.toml` 的平台里仍写着 `api_key`，程序会在密钥文件没有登记该平台时沿用旧值。建议执行 `set-key` 后把配置里的 `api_key` 行删掉。

## 完整字段

| 字段 | 说明 | 模板默认值 |
| :--- | :--- | :--- |
| `platforms` | **必填**。平台列表，每项含 `name`、`base_url`；密钥另存密钥文件 | 见模板 |
| `models` | **必填**。模型列表，每项含 `name`、`platform`、`model_name`，可选 `prompt_template`、`extra_body` | 见模板 |
| `active_translate_model` | 用于「选中文本翻译」的模型名，留空则用第一个模型 | `example-cloud` |
| `target_lang` | 目标语言 | `Chinese` |
| `prompt_template` | 默认提示词，模型未单独写时用它兜底 | 见模板 |
| `formula_style` | 译文公式排版：`unicode` 把译文里的 LaTeX 转成 ε、a/b、√ 等可读文本；`latex` 保留原样 | `unicode` |
| `theme` | `light` / `dark` | `light` |
| `stream` | 是否边翻译边显示 | `true` |
| `stream_include_usage` | OpenAI 流式请求是否请求末帧返回 token 统计；服务端不支持 `stream_options` 时设为 `false` | `true` |
| `hotkey_translate` | 翻译热键 | `<ctrl>+<shift>+e` |
| `hotkey_ocr` | OCR 热键，不能与翻译/退出热键相同 | `<ctrl>+<shift>+r` |
| `active_ocr_model` | 用于图片识别的模型名，留空表示复用 `active_translate_model`（该模型必须支持看图） | 空 |
| `ocr_recognition_prompt` | 识别提示词，要求模型只输出图中文字、不做翻译 | 见模板 |
| `ocr_show_recognized_text` | 翻译前是否用定时弹窗先显示识别出的原文 | `false` |
| `ocr_max_image_side` | 送入模型前图片最长边缩放上限（像素） | `2048` |
| `ocr_image_quality` | JPEG 编码质量 1~100 | `85` |
| `ocr_request_timeout_s` | 图片识别请求超时（秒） | `120` |
| `ocr_selection_timeout_s` | 框选等待超时（秒），超时按取消处理 | `30` |
| `ocr_temperature` | OCR 请求温度；`-1` 表示不发送该字段 | `0.0` |
| `hotkey_quit` | 退出热键 | `<ctrl>+<shift>+q` |
| `tooltip_background_color` | 旧字段：仅未设置 `theme` 时生效 | `#FFFFE0` |
| `tooltip_text_color` | 旧字段：仅未设置 `theme` 时生效 | `#000000` |
| `tooltip_background_color_light` | 主题模式下浅色弹窗背景 | `#FFFFE0` |
| `tooltip_text_color_light` | 主题模式下浅色弹窗文字 | `#000000` |
| `tooltip_background_color_dark` | 深色弹窗背景 | `#2B2B2B` |
| `tooltip_text_color_dark` | 深色弹窗文字 | `#EAEAEA` |
| `tooltip_offset_x` / `tooltip_offset_y` | 弹窗与鼠标的间距（像素）；屏幕放不下时会自动换到鼠标另一侧 | `20` / `20` |
| `tooltip_result_max_width` | 结果弹窗宽度（字符数） | `36` |
| `tooltip_result_max_height` | 结果弹窗高度（行数），超出后内部滚动 | `12` |
| `tooltip_duration_ms` | 错误提示弹窗自动关闭时间（毫秒） | `1500` |
| `hint_error_duration_ms` | 状态栏保持「翻译失败」等错误文案的时长（毫秒），下一次热键会立即打断；`0` 表示不保持 | `3000` |
| `tooltip_font_family` | 译文弹窗字体名（本机已安装的字体） | `Microsoft YaHei` |
| `tooltip_font_size` | 译文弹窗字号（磅），须为 6~72 的整数 | `11` |
| `restore_clipboard` | 是否恢复翻译前的剪贴板内容 | `false` |

## 译文字体与字号

- `tooltip_font_family` 填字体名，例如 `"Microsoft YaHei"`、`"Consolas"`、`"Noto Sans CJK SC"`；本机没有该字体时由 Tk 回退，换字体需重启程序。
- `tooltip_font_size` 填整数磅值，允许 6~72，默认 11；同样需重启后生效。
- 只对译文弹窗生效，右上角状态提示框的字体不受影响。旧配置没写这两项时沿用内置默认值。

## 公式排版

- `formula_style = "unicode"`（默认）：译文返回后由本地代码把 LaTeX 转成可读文本，例如希腊字母写 ε、α、ω，分式写成 1/2，根号写成 √x，上下标写成 x_i，并去掉 `$`、`$$` 定界符。同时会删掉模型偶尔复述进译文的「格式要求」段落。
- 转换只替换认识的 LaTeX 命令，未知命令原样保留，尽量不误伤代码、路径或原文里的反斜杠。提示词里不追加任何公式格式说明，避免模型把说明当正文翻译。
- `formula_style = "latex"`：不做转换，模型输出什么就显示什么。适合把译文贴进支持 LaTeX 的文档（论文、Obsidian 等）。
- 流式输出下，公式会缓冲到 `$...$` / `$$...$$` 闭合后再转换输出，不会把半截公式显示出来。
- 嵌套分式、矩阵等复杂公式转出的纯文本可能不够美观；这类场景建议保留 `latex`。改完需重启程序。

## 深浅模式

- `theme = "light"`：译文弹窗便签黄底深字，右上角提示框白底深字；提示框左侧强调条用绿（等待）、蓝（翻译中）、红（出错）、灰（退出）区分状态。
- `theme = "dark"`：两者都换成深色配色。
- **显式写了 `theme` 后**，弹窗颜色由 `*_light` / `*_dark` 两组字段决定，旧的 `tooltip_background_color` / `tooltip_text_color` 不再生效（仅为未设置 `theme` 的旧配置保留）。
- 切换主题需重启程序。

## 平台与模型

平台负责「怎么连」，模型负责「用哪个、怎么问」。同一个平台下可以挂多个模型；切换模型需改配置后重启。

平台字段（`[[platforms]]`）：

- `name`：平台名，供模型引用，不可重复；也是密钥文件里的索引键
- `base_url`：API 地址。没有密钥时填 Ollama 的 `/api/generate` 地址；有密钥时填服务根地址即可，程序自动补全 `/v1/chat/completions`。建议用 `https`，避免 http→https 重定向导致 405
- `api_key`：**不再写入配置**。用 `pixi run config set-key <平台名> <密钥>` 保存到密钥文件；未保存密钥则走 Ollama 原生格式

模型字段（`[[models]]`）：

- `name`：模型配置名，供 `active_translate_model` / `active_ocr_model` 引用，不可重复
- `platform`：依赖的平台名，必须是上面已有的平台
- `model_name`：实际传给 API 的模型名称
- `prompt_template`（可选）：该模型专用提示词，不写则用顶层默认提示词
- `extra_body`（可选）：原样合并进 OpenAI 兼容请求体，例如 `extra_body = { thinking = { type = "disabled" } }` 可关闭思考；Ollama 原生格式忽略此项，且核心字段不会被覆盖

```toml
active_translate_model = "cloud"

[[platforms]]
name = "paratera"
base_url = "https://api.example.com"

[[platforms]]
name = "ollama"
base_url = "http://localhost:11434/api/generate"

[[models]]
name = "cloud"
platform = "paratera"
model_name = "my-model"
extra_body = { thinking = { type = "disabled" } }

[[models]]
name = "local"
platform = "ollama"
model_name = "hy-mt"
prompt_template = "专用提示词：{input_text}"
```

上例还要执行 `pixi run config set-key paratera sk-xxx` 保存密钥，该平台才会走 OpenAI 兼容格式。

> `[[platforms]]` 与 `[[models]]` 是 TOML 表格数组，必须写在所有顶层配置项之后。**两者可以交织**：例如在一个平台后面紧跟属于它的若干模型，再写下一个平台；程序按 `name` 查找，不受书写顺序影响。注意「放在某个平台下面」只是视觉分组，每个模型仍须显式写 `platform = "..."`。若把顶层键写到表格数组之后，它会被归入最后一个表格，导致校验失败。

## 生成参数

| 字段 | 说明 | 默认值 |
| :--- | :--- | :--- |
| `temperature` | 采样温度，越高越随机 | `0.7` |
| `top_p` | 核采样阈值 | `0.6` |
| `top_k` | 采样时仅保留概率最高的 K 个词 | `20` |
| `repetition_penalty` | 重复惩罚，大于 1 可抑制重复 | `1.05` |
| `max_tokens` | 单次生成的最大 token 数 | `4096` |

这组参数采用「写了才发送」策略：注释掉某一行，该参数就不会出现在请求里；全部注释掉即完全使用服务端默认值。

- `top_k`、`repetition_penalty` 属于 Ollama 扩展参数，改用严格校验的云端 API 时建议注释掉，以免返回 400。
- 字段名由程序自动转换：Ollama 原生格式下 `max_tokens` → `num_predict`、`repetition_penalty` → `repeat_penalty`，统一放入 `options`；OpenAI 兼容格式下平铺在请求体顶层。

## OCR 截图翻译

按 `hotkey_ocr` 后屏幕会显示一张快照，拖拽框选要识别的区域，松开即识别并翻译；`Esc` 取消。识别出的原文交给现有翻译流程，流式输出、token 统计、取消与重入逻辑都和翻译热键一致。两条热键共用同一个「后来者覆盖」状态机：在翻译过程中按 OCR 热键会取消当前翻译，反之亦然。

- **模型要求**：`active_ocr_model` 必须指向支持图像输入的多模态模型。留空时复用 `active_translate_model`，如果当前模型不支持看图，识别会失败——建议单独配置一个视觉模型，例如云端视觉模型或本地 Ollama 的 `qwen3-vl` / `qwen2.5vl`。
- **两种请求格式**：平台有密钥（或密钥文件里有登记）时走 OpenAI 兼容格式，图片以 `data:image/jpeg;base64,...` 放在 `image_url`；没有密钥时走 Ollama `/api/generate`，图片以纯 base64 放在 `images` 字段。**不要把 `data:` 前缀写进 Ollama 请求。**
- **成本与隐私**：图片会发送给云端 API，截图可能含敏感信息；框选时尽量只圈目标区域。本地 Ollama 视觉模型不联网，但 CPU 推理可能几十秒，需要相应调大 `ocr_request_timeout_s`。
- **图片处理**：最长边缩放到 `ocr_max_image_side` 后以 JPEG 编码，全程在内存中完成，不写临时文件。小字场景「框得紧」比放大更有效。
- **温度**：OCR 默认 `temperature = 0.0` 以尽量忠实转录；部分推理模型不接受该字段，设为 `-1` 即不发送。

### DeepSeek OCR preset（不改主流程）

DeepSeek 的 OCR 是独立接口 `/v1/tools/ocr`，用 multipart 上传、按页返回结果，现有的「OpenAI 兼容 / Ollama」两种请求格式都表达不了它。`presets/` 下提供了 preset 机制：只要在模型条目里写 `preset = "deepseek_ocr"`，程序读取配置时会自动加载 `presets/deepseek_ocr.py`，由它接管「图片 → 文本」这一步；翻译流程、弹窗、取消逻辑都不变。

配置片段可以用 `pixi run python presets/_template.py deepseek_ocr` 打印，形如：

```toml
active_ocr_model = "deepseek-ocr"

[[platforms]]
name = "deepseek"
base_url = "https://api.deepseek.com"

[[models]]
name = "deepseek-ocr"
platform = "deepseek"
model_name = "deepseek-ocr"      # preset 会忽略它，填上只为配置完整
preset = "deepseek_ocr"
purpose = "text_recognition"     # 可选：text_recognition | rich_layout_recognition
```

密钥仍用 `pixi run config set-key deepseek sk-xxx` 保存，不写进配置文件。preset 会把平台地址补全成 `https://api.deepseek.com/v1/tools/ocr`，把 `pages[].text` 清洗掉 `<｜ref｜>` / `<｜box｜>` 标记后交给翻译流程。

- **超时**：官方识别总时长上限 180 秒，建议把 `ocr_request_timeout_s` 调到 `200`。
- **截断**：某页 `finish_reason` 为 `length` 时会在日志中警告，但不阻断翻译。
- **计费**：按成功识别的页数计费（1.5 元 / 1000 页）；客户端断开不会取消服务端已开始的识别。
- **模型名字段**：`preset` 非空时允许 `model_name` 留空，因为这类接口没有模型名概念。

## 其他注意事项

- 本次配置键做过一次重命名且**不再兼容旧键**：`active_model` → `active_translate_model`、`ocr_model` → `active_ocr_model`、`ocr_prompt` → `ocr_recognition_prompt`、`ocr_show_source` → `ocr_show_recognized_text`、`ocr_timeout_s` → `ocr_request_timeout_s`、`ocr_region_timeout_s` → `ocr_selection_timeout_s`。启动或命令行操作时会列出需要改动的键，按提示修改即可。
- 热键解析只支持**标准修饰键（`ctrl`、`shift`、`alt`、`cmd`）+ 单个可打印字符**，不支持功能键、方向键或多键组合；详见 `parse_hotkey()` 与 `_matches_key()`。
- 热键请勿与其他软件冲突，例如 VSCode 默认用 `Ctrl+Shift+C` 打开终端。
- 若当前模型引用的平台在密钥文件里有非空密钥（或旧配置里仍写着非空 `api_key`），请求会自动切换为 OpenAI 兼容格式。
- 结果弹窗点击外部或按 `Esc` 关闭。若翻译未结束就关闭，会中断请求，已翻出的部分不再保留。

提示词模板的写法与模型配套选择见 [模型与提示词](models.md)。
