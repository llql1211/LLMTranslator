"""preset 配置片段模板。

每个 preset 的可粘贴配置都放在这里，用名字索引。主程序不读取本文件，
它只是给用户复制/查看用的模板库。

用法：

    pixi run python presets/_template.py --list       # 列出可用模板
    pixi run python presets/_template.py deepseek_ocr # 打印指定模板

打印出的内容粘贴到 data/config.toml 即可。表格数组要放在所有顶层配置项之后。
"""

from __future__ import annotations

import argparse
import sys

DEEPSEEK_OCR = '''\
# ===== DeepSeek OCR preset =====
# 只在模型条目里加一行 preset，程序读配置时会自动加载 presets/deepseek_ocr.py，
# 把 OCR 请求转到 https://api.deepseek.com/v1/tools/ocr。
# 密钥照旧保存：pixi run config set-key deepseek sk-xxx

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

# 建议把超时调大：官方识别总时长上限 180 秒
# ocr_request_timeout_s = 200
'''

TEMPLATES: dict[str, str] = {
    "deepseek_ocr": DEEPSEEK_OCR,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="查看 preset 配置片段模板")
    parser.add_argument("name", nargs="?", help="模板名，如 deepseek_ocr")
    parser.add_argument("--list", action="store_true", help="列出所有模板名")
    args = parser.parse_args(argv)

    if args.list:
        for name in TEMPLATES:
            print(name)
        return 0

    if not args.name:
        print("错误：请给出模板名，或使用 --list", file=sys.stderr)
        return 1

    template = TEMPLATES.get(args.name)
    if template is None:
        print(f"错误：未知模板 {args.name!r}，可用：{', '.join(TEMPLATES)}", file=sys.stderr)
        return 1

    print(template, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
