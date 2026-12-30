"""
Logging configuration for EDA-Q.
"""

import logging


def get_logger(name: str, level: int | None = None) -> logging.Logger:
    """
    Get or create a logger with the given name.

    Args:
        name: Logger name (usually __name__)
        level: Optional explicit level; otherwise inherit application configuration

    Returns:
        Configured logger instance
    """
    logger = logging.getLogger(name)

    package_logger = logging.getLogger("edaq")
    if not package_logger.handlers:
        package_logger.addHandler(logging.NullHandler())
    if level is not None:
        logger.setLevel(level)

    return logger


def set_log_level(level: int) -> None:
    """
    Set logging level for all EDA-Q loggers.

    Args:
        level: Logging level (logging.DEBUG, INFO, WARNING, ERROR, CRITICAL)
    """
    logging.getLogger("edaq").setLevel(level)
    for name, logger in logging.Logger.manager.loggerDict.items():
        if name.startswith("edaq.") and isinstance(logger, logging.Logger):
            logger.setLevel(logging.NOTSET)
