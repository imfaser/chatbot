"""配置应用日志:设置 root 输出并治理第三方库日志(标准库实现,不输出 JSON)。"""

from __future__ import annotations

import logging
import time
from typing import ClassVar

from core.schema import Logging


class LoggingConfigurator:
    """日志配置器:用模板方法固定"配置日志"的完整流程。

    单步实现是可覆写的槽位(_setup_root_logger / _govern_third_party),调用方通过
    模块级 configure_logging() 使用本类,不直接感知该类。
    """

    _configured: ClassVar[bool] = False

    def __init__(self, cfg: Logging) -> None:
        self._cfg = cfg

    def configure(self) -> None:
        """执行配置流程(模板方法):装 root → 治理第三方 → 标记已配置。

        整个进程只生效一次:首次调用后再次调用直接返回,避免重复接管 root。
        """
        if type(self)._configured:
            return
        self._setup_root_logger()
        self._govern_third_party()
        type(self)._configured = True

    # ---- 模板槽位 ----
    def _setup_root_logger(self) -> None:
        """装 root handler:清旧 handler、加 UTC 时间戳的 StreamHandler、设级别。"""
        root = logging.getLogger()
        for handler in list(root.handlers):
            root.removeHandler(handler)
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)8s %(name)s: %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%SZ",
        )
        formatter.converter = time.gmtime
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        root.addHandler(handler)
        root.setLevel(logging.getLevelName(self._cfg.level.value))

    def _govern_third_party(self) -> None:
        """治理第三方库:disabled → 静音,redirect → 重定向;冲突时打一条警告。"""
        third_party = self._cfg.third_party
        for name in third_party.disabled:
            self._silence(name)
        for name in third_party.redirect:
            self._reroute(name)
        logger = logging.getLogger(__name__)
        for name in sorted(set(third_party.redirect) & set(third_party.disabled)):
            logger.warning(
                "第三方日志库 %s 同时出现在 redirect 与 disabled,按 disabled 静音处理", name
            )

    @staticmethod
    def _matches(name: str, target: str) -> bool:
        """判断 name 是否为 target 本身或其子孙 logger。"""
        return name == target or name.startswith(target + ".")

    def _silence(self, target: str) -> None:
        """静音 target 及其已存在的子孙 logger,使其不再产生任何日志输出。"""
        level = logging.CRITICAL + 1
        for logger_name in self._affected_loggers(target):
            lg = logging.getLogger(logger_name)
            lg.setLevel(level)
            lg.disabled = True
            lg.propagate = False
            lg.addFilter(lambda _: False)

    def _reroute(self, target: str) -> None:
        """重定向 target 及其已存在子孙:清自带 handler、改 propagate,让其流向 root。"""
        for logger_name in self._affected_loggers(target):
            log = logging.getLogger(logger_name)
            log.handlers = []
            log.propagate = True

    def _affected_loggers(self, target: str) -> list[str]:
        """返回 target 及所有已实例化子孙 logger 的名字列表。"""
        return [target, *(n for n in logging.Logger.manager.loggerDict if self._matches(n, target))]


def configure_logging(cfg: Logging) -> None:
    """配置应用日志的唯一公开入口,内部收敛到 LoggingConfigurator 模板流程。

    Args:
        cfg (Logging): logging 配置段,含 level 与 third_party 的 redirect / disabled 字段。
    """
    LoggingConfigurator(cfg).configure()
