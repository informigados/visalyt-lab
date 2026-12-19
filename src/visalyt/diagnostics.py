import faulthandler
from contextlib import contextmanager


@contextmanager
def fault_log(data_dir):
    """Keep a bounded local stack trace for native crashes without recording media."""
    try:
        path = data_dir / "python-fault.log"
        if path.is_file() and path.stat().st_size >= 256 * 1024:
            path.replace(data_dir / "python-fault.previous.log")
        stream = path.open("ab", buffering=0)
    except OSError:
        yield
        return
    with stream:
        faulthandler.enable(stream, all_threads=True)
        try:
            yield
        finally:
            faulthandler.disable()
