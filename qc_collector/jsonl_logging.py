import json
import logging


class JsonLinesFormatter(logging.Formatter):
    """
    Format each log record as a single line of JSON.

    Log calls should pass a dict as the message, with at least an `event_type` key:

        logging.info({"event_type": "config_loaded", "config_file": path})

    Plain-string messages (eg. from third-party libraries or the `warnings` module)
    are wrapped so that every line is still valid JSON. If the record carries
    exception info (eg. from `logging.exception(...)`), the formatted traceback is
    added to the message under the `exception` key.
    """
    def format(self, record: logging.LogRecord) -> str:
        if isinstance(record.msg, dict):
            message = dict(record.msg)
        else:
            message = {"event_type": "log_message", "text": record.getMessage()}

        if record.exc_info:
            message["exception"] = self.formatException(record.exc_info)

        entry = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S") + f".{int(record.msecs):03d}",
            "level": record.levelname,
            "module": record.module,
            "function_name": record.funcName,
            "line_num": record.lineno,
            "message": message,
        }

        # `default=str` lets us log values like Path, set or datetime without
        # converting them at every call site.
        return json.dumps(entry, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """
    Send JSON Lines-formatted logs to stderr.

    :param level: Minimum log level to emit.
    :type level: int
    :return: None
    :rtype: None
    """
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLinesFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    logging.captureWarnings(True)
