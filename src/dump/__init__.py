"""Result dumping: persist processed-mail records in any format."""

from .json_dump import JSONResultDump
from .record import MailResult
from .result_dump import ResultDump

__all__ = ["JSONResultDump", "MailResult", "ResultDump"]
