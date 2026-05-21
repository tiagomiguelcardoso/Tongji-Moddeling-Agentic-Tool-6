import logging
from functools import wraps
from pprint import pformat


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)


logger = logging.getLogger("student_helper")


class FaviconAccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "/favicon.ico" not in record.getMessage()


logging.getLogger("uvicorn.access").addFilter(FaviconAccessLogFilter())


def log_call(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        logger.info("START %s.%s", func.__module__, func.__qualname__)
        try:
            result = func(*args, **kwargs)
            logger.info("END %s.%s", func.__module__, func.__qualname__)
            return result
        except Exception:
            logger.exception("ERROR %s.%s", func.__module__, func.__qualname__)
            raise

    return wrapper


def pretty_log(title: str, value) -> None:
    logger.info("%s:\n%s", title, pformat(value, width=100, sort_dicts=False))
