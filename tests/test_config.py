"""
配置加载与校验

注意：本文件一律通过 main.X 动态取属性，而不是 `from main import X`。
因为 make_app 夹具会 reload main，reload 会重建 ConfigError 等类对象，
模块导入时拿到的旧引用会与 reload 后抛出的异常类型不是同一个类，
导致 pytest.raises 匹配不上。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

import main

EXAMPLE_CONFIG_PATH = Path(main.__file__).resolve().parents[1] / "data" / "config.example.toml"


def write(path: Path, text: str) -> Path:
    """写出配置文件并返回路径"""
    path.write_text(text, encoding="utf-8")
    return path


# ===== 正常读取 =====


def test_load_config_returns_all_keys(tmp_path, build_config):
    """正常配置应完整读出"""
    config = main.load_config(write(tmp_path / "config.toml", build_config()))

    assert config["base_url"] == "http://localhost:11434/api/generate"
    assert config["model_name"] == "test-model"
    assert config["restore_clipboard"] is False
    assert config["tooltip_offset_x"] == 20


def test_load_config_keeps_generation_params(tmp_path, build_config):
    """生成参数应按原值读出，类型不被改写"""
    path = write(
        tmp_path / "config.toml",
        build_config(temperature=0.7, max_tokens=4096, top_k=20),
    )
    config = main.load_config(path)

    assert config["temperature"] == 0.7
    assert config["max_tokens"] == 4096
    assert config["top_k"] == 20


# ===== 错误处理 =====


def test_missing_file_raises_with_hint(tmp_path):
    """配置文件不存在时提示复制模板"""
    missing = tmp_path / "nope.toml"

    with pytest.raises(main.ConfigError) as exc:
        main.load_config(missing)

    message = str(exc.value)
    assert "未找到配置文件" in message
    assert "config.example.toml" in message
    assert str(missing) in message


def test_missing_required_key_raises(tmp_path, build_config, missing):
    """缺少必要项时指出具体是哪些键"""
    path = write(tmp_path / "config.toml", build_config(model_name=missing))

    with pytest.raises(main.ConfigError) as exc:
        main.load_config(path)

    assert "缺少必要项" in str(exc.value)
    assert "model_name" in str(exc.value)


def test_empty_required_key_raises(tmp_path, build_config):
    """base_url / model_name 留空时报错，这正是模板的初始状态"""
    path = write(tmp_path / "config.toml", build_config(base_url="", model_name=""))

    with pytest.raises(main.ConfigError) as exc:
        main.load_config(path)

    message = str(exc.value)
    assert "不能为空" in message
    assert "base_url" in message
    assert "model_name" in message


def test_invalid_theme_is_rejected(tmp_path, build_config):
    """theme 只接受 light / dark，拼错时给出明确提示"""
    path = write(tmp_path / "config.toml", build_config(theme="pink"))

    with pytest.raises(main.ConfigError) as exc:
        main.load_config(path)

    assert "theme" in str(exc.value)


def test_theme_is_optional(tmp_path, build_config):
    """旧配置没写 theme 时默认浅色，不报错"""
    config = main.load_config(write(tmp_path / "config.toml", build_config()))

    assert "theme" not in config


@pytest.mark.parametrize("value", ["mathml", "Unicode", 1, True])
def test_invalid_formula_style_is_rejected(tmp_path, build_config, value):
    """formula_style 只接受 unicode / latex"""
    path = write(tmp_path / "config.toml", build_config(formula_style=value))

    with pytest.raises(main.ConfigError) as exc:
        main.load_config(path)

    assert "formula_style" in str(exc.value)


def test_formula_style_is_optional(make_app, build_config, missing):
    """旧配置没写 formula_style 时默认用 Unicode 符号"""
    app = make_app(build_config(formula_style=missing))

    assert app.FORMULA_STYLE == "unicode"


@pytest.mark.parametrize(
    "family",
    ["", "   ", 123, True],
)
def test_invalid_font_family_is_rejected(tmp_path, build_config, family):
    """字体名必须是非空字符串"""
    path = write(tmp_path / "config.toml", build_config(tooltip_font_family=family))

    with pytest.raises(main.ConfigError) as exc:
        main.load_config(path)

    assert "tooltip_font_family" in str(exc.value)


@pytest.mark.parametrize(
    "size",
    ["large", 5, 100, 11.5, True],
)
def test_invalid_font_size_is_rejected(tmp_path, build_config, size):
    """字号必须是 6~72 的整数，布尔值也不算"""
    path = write(tmp_path / "config.toml", build_config(tooltip_font_size=size))

    with pytest.raises(main.ConfigError) as exc:
        main.load_config(path)

    assert "tooltip_font_size" in str(exc.value)


def test_font_settings_are_optional(make_app, build_config, missing):
    """旧配置没写字体/字号时沿用内置默认值，不报错"""
    app = make_app(
        build_config(
            tooltip_font_family=missing,
            tooltip_font_size=missing,
        )
    )

    assert app.TOOLTIP_FONT_FAMILY == "Microsoft YaHei"
    assert app.TOOLTIP_FONT_SIZE == 11


def test_hint_error_duration_is_optional(make_app, build_config, missing):
    """旧配置没写状态栏保持时长时用内置默认值 3 秒"""
    app = make_app(build_config(hint_error_duration_ms=missing))

    assert app.HINT_ERROR_DURATION == 3000


@pytest.mark.parametrize("value", ["3s", -1, 1.5, True])
def test_invalid_hint_error_duration_is_rejected(tmp_path, build_config, value):
    """状态栏保持时长必须是非负整数"""
    path = write(tmp_path / "config.toml", build_config(hint_error_duration_ms=value))

    with pytest.raises(main.ConfigError) as exc:
        main.load_config(path)

    assert "hint_error_duration_ms" in str(exc.value)


def test_syntax_error_raises(tmp_path):
    """TOML 语法错误应有明确提示，而不是抛裸的 TOMLDecodeError"""
    path = write(tmp_path / "config.toml", 'base_url = "unterminated\n')

    with pytest.raises(main.ConfigError) as exc:
        main.load_config(path)

    assert "解析失败" in str(exc.value)


# ===== 路径解析优先级 =====


def test_explicit_path_wins_over_env(tmp_path, monkeypatch, build_config):
    """显式传入的路径优先级最高"""
    monkeypatch.setenv(main.CONFIG_PATH_ENV_VAR, str(tmp_path / "from-env.toml"))
    explicit = write(tmp_path / "explicit.toml", build_config(model_name="explicit-model"))

    assert main.load_config(explicit)["model_name"] == "explicit-model"


def test_env_var_wins_over_default(tmp_path, monkeypatch, build_config):
    """环境变量可覆盖默认路径"""
    env_path = write(tmp_path / "from-env.toml", build_config(model_name="env-model"))
    monkeypatch.setenv(main.CONFIG_PATH_ENV_VAR, str(env_path))

    assert main.resolve_config_path() == str(env_path)
    assert main.load_config()["model_name"] == "env-model"


def test_falls_back_to_default_path(monkeypatch):
    """未指定参数与环境变量时回到 data/config.toml"""
    monkeypatch.delenv(main.CONFIG_PATH_ENV_VAR, raising=False)

    assert main.resolve_config_path() == main.DEFAULT_CONFIG_PATH


def test_empty_env_var_falls_back_to_default(monkeypatch):
    """环境变量为空串时不应被当成有效路径"""
    monkeypatch.setenv(main.CONFIG_PATH_ENV_VAR, "")

    assert main.resolve_config_path() == main.DEFAULT_CONFIG_PATH


# ===== 模板与代码的一致性 =====


def test_example_config_covers_code_requirements():
    """
    配置模板必须包含代码要求的全部配置项

    防止新增配置项后忘记同步 data/config.example.toml
    """
    with open(EXAMPLE_CONFIG_PATH, "rb") as f:
        example = tomllib.load(f)

    assert set(main.REQUIRED_KEYS) <= set(example)
    assert set(main.GEN_PARAM_MAP) <= set(example)


def test_example_config_declares_theme_and_dark_colors():
    """模板要同时给出主题开关与深色配色，方便用户直接改"""
    with open(EXAMPLE_CONFIG_PATH, "rb") as f:
        example = tomllib.load(f)

    assert example["theme"] == "light"
    for key in (
        "tooltip_background_color_light",
        "tooltip_text_color_light",
        "tooltip_background_color_dark",
        "tooltip_text_color_dark",
    ):
        assert key in example


def test_example_config_declares_ocr_fields():
    """模板里的 OCR 默认值要和代码一致，方便用户直接改"""
    with open(EXAMPLE_CONFIG_PATH, "rb") as f:
        example = tomllib.load(f)

    assert example["hotkey_ocr"] == main.DEFAULT_HOTKEY_OCR
    assert example["ocr_max_image_side"] == main.DEFAULT_OCR_MAX_IMAGE_SIDE
    assert example["ocr_image_quality"] == main.DEFAULT_OCR_IMAGE_QUALITY
    assert example["ocr_request_timeout_s"] == main.DEFAULT_OCR_REQUEST_TIMEOUT_S
    assert example["ocr_selection_timeout_s"] == main.DEFAULT_OCR_SELECTION_TIMEOUT_S
    assert example["ocr_temperature"] == main.DEFAULT_OCR_TEMPERATURE


def test_example_config_declares_formula_style():
    """模板给出公式排版开关，值与代码默认一致"""
    with open(EXAMPLE_CONFIG_PATH, "rb") as f:
        example = tomllib.load(f)

    assert example["formula_style"] == main.DEFAULT_FORMULA_STYLE


def test_example_config_declares_font_settings():
    """模板给出字体与字号，方便用户直接改"""
    with open(EXAMPLE_CONFIG_PATH, "rb") as f:
        example = tomllib.load(f)

    assert example["tooltip_font_family"] == "Microsoft YaHei"
    assert example["tooltip_font_size"] == 11


def test_example_config_keeps_required_fields_blank():
    """模板中第一个平台的地址与第一个模型的名称应留空，密钥不写入配置"""
    with open(EXAMPLE_CONFIG_PATH, "rb") as f:
        example = tomllib.load(f)

    assert example["platforms"][0]["base_url"] == ""
    assert "api_key" not in example["platforms"][0]
    assert example["models"][0]["model_name"] == ""


def test_example_config_is_loadable_once_filled(tmp_path, build_config):
    """模板填上必填项后应能正常加载"""
    text = build_config() + '''
active_translate_model = "demo"

[[platforms]]
name = "cloud"
base_url = "https://example.com"
api_key = "sk-test"

[[models]]
name = "demo"
platform = "cloud"
model_name = "demo-model"
'''
    path = write(tmp_path / "config.toml", text)

    config = main.load_config(path)
    assert main.resolve_active_model(config)["model_name"] == "demo-model"


# ===== OCR 可选配置 =====


def test_ocr_defaults_apply_when_fields_absent(tmp_path, build_config):
    """老配置不写 OCR 字段时仍能加载，并拿到内置默认值"""
    path = write(tmp_path / "config.toml", build_config())
    config = main.load_config(path)

    assert config.get("hotkey_ocr", main.DEFAULT_HOTKEY_OCR) == "<ctrl>+<shift>+r"
    assert config.get("ocr_max_image_side", main.DEFAULT_OCR_MAX_IMAGE_SIDE) == 2048
    assert config.get("ocr_temperature", main.DEFAULT_OCR_TEMPERATURE) == 0.0
    assert config.get("active_ocr_model", "") == ""


def test_obsolete_config_keys_are_rejected(tmp_path, build_config):
    """旧键不再兼容：启动时明确报出需要改名的键"""
    path = write(tmp_path / "config.toml", build_config(active_model="m1", ocr_model="vision"))

    with pytest.raises(main.ConfigError, match="配置项已改名") as exc:
        main.load_config(path)

    assert "active_model → active_translate_model" in str(exc.value)
    assert "ocr_model → active_ocr_model" in str(exc.value)


def test_ocr_hotkey_must_not_conflict(tmp_path, build_config):
    path = write(tmp_path / "config.toml", build_config(hotkey_ocr="<ctrl>+<shift>+e"))

    with pytest.raises(main.ConfigError, match="hotkey_ocr"):
        main.load_config(path)


def test_active_ocr_model_must_exist(tmp_path, build_config):
    text = build_config(hotkey_ocr="<ctrl>+<shift>+r", active_ocr_model="missing") + '''
active_translate_model = "demo"

[[platforms]]
name = "cloud"
base_url = "https://example.com"
api_key = "sk-test"

[[models]]
name = "demo"
platform = "cloud"
model_name = "demo-model"
'''
    path = write(tmp_path / "config.toml", text)

    with pytest.raises(main.ConfigError, match="模型不存在"):
        main.load_config(path)


def test_resolve_model_by_name(tmp_path, build_config):
    text = build_config() + '''
active_translate_model = "text-model"

[[platforms]]
name = "cloud"
base_url = "https://example.com"

[[platforms]]
name = "ollama"
base_url = "http://localhost:11434/api/generate"

[[models]]
name = "text-model"
platform = "cloud"
model_name = "gpt-test"

[[models]]
name = "vision-model"
platform = "ollama"
model_name = "qwen3-vl"
'''
    config = main.load_config(write(tmp_path / "config.toml", text))

    assert main.resolve_model(config, "vision-model")["model_name"] == "qwen3-vl"
    assert main.resolve_active_model(config)["model_name"] == "gpt-test"


# ===== 模型 preset =====


PRESET_CONFIG = '''
active_ocr_model = "ds-ocr"

[[platforms]]
name = "deepseek"
base_url = "https://api.deepseek.com"

[[models]]
name = "ds-ocr"
platform = "deepseek"
preset = "{preset}"
purpose = "rich_layout_recognition"
'''


def test_model_preset_allows_missing_model_name(tmp_path, build_config):
    """指定 preset 时 model_name 可以整行不写"""
    text = build_config() + PRESET_CONFIG.format(preset="deepseek_ocr")

    config = main.load_config(write(tmp_path / "config.toml", text))
    resolved = main.resolve_model(config, "ds-ocr")

    assert resolved["model_name"] == ""
    assert resolved["preset"] == "deepseek_ocr"
    assert resolved["preset_options"] == {"purpose": "rich_layout_recognition"}


def test_model_preset_allows_empty_model_name(tmp_path, build_config):
    """写成空串同样允许，额外键作为 preset 选项透传"""
    text = build_config() + PRESET_CONFIG.format(preset="deepseek_ocr").replace(
        'preset = "deepseek_ocr"', 'model_name = ""\npreset = "deepseek_ocr"'
    )

    config = main.load_config(write(tmp_path / "config.toml", text))
    resolved = main.resolve_model(config, "ds-ocr")

    assert resolved["model_name"] == ""
    assert resolved["preset"] == "deepseek_ocr"


def test_missing_model_name_still_required_without_preset(tmp_path, build_config):
    """没有 preset 时 model_name 仍必须写，保持原有校验"""
    text = build_config() + '''
active_translate_model = "plain"

[[platforms]]
name = "cloud"
base_url = "https://example.com"

[[models]]
name = "plain"
platform = "cloud"
'''
    with pytest.raises(main.ConfigError, match="model_name"):
        main.load_config(write(tmp_path / "config.toml", text))


def test_unknown_preset_is_rejected(tmp_path, build_config):
    """引用不存在的 preset 时给出可用列表"""
    text = build_config() + PRESET_CONFIG.format(preset="nope")

    with pytest.raises(main.ConfigError, match="不存在的 preset") as exc:
        main.load_config(write(tmp_path / "config.toml", text))

    assert "deepseek_ocr" in str(exc.value)


def test_model_without_preset_has_no_preset_key(tmp_path, build_config):
    """普通模型不会带上 preset 字段，保持原有行为"""
    text = build_config() + '''
active_translate_model = "plain"

[[platforms]]
name = "cloud"
base_url = "https://example.com"

[[models]]
name = "plain"
platform = "cloud"
model_name = "gpt-test"
'''
    config = main.load_config(write(tmp_path / "config.toml", text))

    assert "preset" not in main.resolve_model(config, "plain")

