"""How server errors are written to the hosting platform's log."""

import logging
import traceback


class ErrorLogFormatter(logging.Formatter):
    """Show where an error happened without the private values it may carry.

    PostgreSQL names the problem on the first line of its message and can quote the whole row,
    such as an email or a password hash, on the lines after it. Only first lines are written.
    """

    def formatException(self, exc_info) -> str:
        written_errors = []
        already_seen = []
        exception = exc_info[1]
        # An error can name itself as its cause, which would otherwise never end.
        while exception is not None and not any(exception is seen for seen in already_seen):
            already_seen.append(exception)
            first_line = next(iter(str(exception).splitlines()), "")
            place = "".join(traceback.format_tb(exception.__traceback__))
            written_errors.append(f"{place}{type(exception).__name__}: {first_line}")
            hidden_context = exception.__suppress_context__
            exception = exception.__cause__ or (None if hidden_context else exception.__context__)
        return "\nCaused by:\n".join(written_errors)
