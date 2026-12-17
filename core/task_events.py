"""Cross-process wakeups. The durable node metadata is always the source of truth."""
from contextlib import ExitStack, contextmanager, suppress
import os
import select
import time


def signal(canvas):
    # A single byte wakes all listeners, even if several transitions coalesce.
    # No listener yet? Its initial read will already see the commit.
    with suppress(OSError):
        fd = os.open(canvas / ".task-events", os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            os.write(fd, b"1")
        finally:
            os.close(fd)


@contextmanager
def subscribe(canvas, cancel=None):
    """Arm before checking state so a fast completion can't slip through."""
    with ExitStack() as stack:
        queue = None
        if hasattr(select, "kqueue"):
            try:
                fd = os.open(canvas / ".task-events", os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
                stack.callback(os.close, fd)
                kq = select.kqueue()
                stack.callback(kq.close)
                event = select.kevent(fd, filter=select.KQ_FILTER_VNODE,
                                      flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                      fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_DELETE)
                kq.control([event], 0, 0)
                queue = kq
            except OSError:
                pass

        def wait(seconds):
            if queue is None:  # Portable local fallback. Never calls a model.
                (cancel.wait if cancel else time.sleep)(min(seconds, .35))
                return
            end = time.monotonic() + seconds
            while seconds > 0 and not (cancel and cancel.is_set()):
                if queue.control(None, 1, min(seconds, 1) if cancel else seconds):
                    return
                seconds = end - time.monotonic()

        yield wait
