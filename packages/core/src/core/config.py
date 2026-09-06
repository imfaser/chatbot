"""运行时配置装载(AppConfig)。

来源按优先级:初始化关键字 > 环境变量(CHATBOT_ 前缀) > 配置文件。各来源按段深层
合并——config.jsonc 缺的段/键可由环境变量补上,合并齐全即可;配置文件用 json5
解析(支持 JSONC 注释)。
"""

from __future__ import annotations

import os
from typing import Any

import json5
from pydantic_settings import (
    BaseSettings,
    InitSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from core.schema import Harness, Logging, Mcp, Provider


def load_config_file(path: str) -> dict[str, Any]:
    """解析一个 JSONC 配置文件,返回顶层段 dict。参数 path:文件路径。"""
    with open(path, encoding="utf-8") as f:
        return json5.loads(f.read())


class AppConfig(BaseSettings):
    """应用配置:字段即顶层段,类型直接复用 schema 生成的模型。"""

    model_config = SettingsConfigDict(env_prefix="CHATBOT_", extra="forbid")

    logging: Logging
    provider: Provider
    harness: Harness
    mcp: Mcp | None = None

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        path = os.getenv("CONFIG_FILE", "config.jsonc")
        try:
            file_data = load_config_file(path)
        except FileNotFoundError:
            file_data = {}
        return (
            init_settings,
            env_settings,
            InitSettingsSource(settings_cls, file_data),
        )
