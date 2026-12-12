import logging

from novelcast.core.logging import LogConfig, setup_logging


def test_urllib3_debug_logging_is_suppressed_even_with_custom_logger_list():
    root = logging.getLogger()
    urllib3 = logging.getLogger("urllib3")
    previous_handlers = root.handlers[:]
    previous_level = root.level
    previous_urllib3_level = urllib3.level
    previous_urllib3_propagate = urllib3.propagate

    try:
        setup_logging(LogConfig(level="DEBUG", file_path="", noisy_loggers=[]))

        assert urllib3.level == logging.WARNING
        assert urllib3.propagate is False
        assert root.level == logging.DEBUG
    finally:
        root.handlers = previous_handlers
        root.setLevel(previous_level)
        urllib3.setLevel(previous_urllib3_level)
        urllib3.propagate = previous_urllib3_propagate
