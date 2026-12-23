"""Bounded Docker CLI waits, including inherited stdout/stderr pipe lifetimes."""
import os
import selectors
import signal
import subprocess
import time

class TransportFailure(RuntimeError):
    def __init__(self, cause, stdout, stderr, truncated, pid=None):
        super().__init__(str(cause))
        self.cause, self.stdout, self.stderr, self.truncated = cause, stdout, stderr, truncated
        self.pid = pid
        self.pending_terminations = []

def process_identity(pid):
    try:
        with open('/proc/'+str(pid)+'/stat') as stream:
            fields = stream.read().rsplit(')',1)[1].split()
        return {'pid':pid,'start_ticks':fields[19]}
    except FileNotFoundError:
        return None
    except OSError:
        return {'pid':pid,'start_ticks':None}

def still_running(identity):
    if not identity:
        return False
    try:
        with open('/proc/'+str(identity['pid'])+'/stat') as stream:
            fields = stream.read().rsplit(')',1)[1].split()
        return (identity['start_ticks'] is None or fields[19] == identity['start_ticks']) and fields[0] not in ('Z','X')
    except FileNotFoundError:
        return False
    except OSError:
        return True

def request_termination(p):
    # kill(2) itself can stall in the guest kernel. It must not run on the
    # supervisor's deadline thread. The fork child never accesses journal state.
    target = process_identity(p.pid)
    worker = os.fork()
    if worker == 0:
        try:
            null = os.open(os.devnull,os.O_RDWR)
            for fd in (0,1,2):
                os.dup2(null,fd)
            for name in os.listdir('/proc/self/fd'):
                fd = int(name)
                if fd > 2:
                    try: os.close(fd)
                    except OSError: pass
            try: os.killpg(p.pid,signal.SIGKILL)
            except OSError: pass
        finally:
            os._exit(0)
    reaper = process_identity(worker)
    end = time.monotonic()+.2
    worker_done = False
    while time.monotonic()<end:
        p.poll()  # WNOHANG; no Popen.wait/context-manager fallback.
        if not worker_done:
            try: worker_done = os.waitpid(worker,os.WNOHANG)[0] == worker
            except ChildProcessError: worker_done = True
        if p.returncode is not None and worker_done:
            break
        time.sleep(.005)
    return [item for item in (target,reaper) if item and still_running(item)]

def capture(argv, timeout, caps=(4*1024*1024, 4*1024*1024), remaining=None, on_chunk=None):
    end = time.monotonic()+timeout
    def left():
        value = min(end-time.monotonic(), remaining() if remaining else float('inf'))
        if value <= 0:
            raise TimeoutError('Docker subprocess/pipe deadline exceeded')
        return value
    left()
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, start_new_session=True, close_fds=True)
    selector = selectors.DefaultSelector()
    buffers, totals = [bytearray(), bytearray()], [0, 0]
    failure = None
    try:
        for i, stream in enumerate((p.stdout, p.stderr)):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, i)
        while selector.get_map() or p.poll() is None:
            wait = min(.02, left())
            if not selector.get_map():
                time.sleep(wait)
                continue
            for key, _ in selector.select(wait):
                try:
                    chunk = os.read(key.fileobj.fileno(), 8192)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                i = key.data
                totals[i] += len(chunk)
                buffers[i].extend(chunk[:max(0, caps[i]-len(buffers[i]))])
                if on_chunk:
                    on_chunk(i, bytes(buffers[i]), time.monotonic())
        left()
    except Exception as exc:
        failure = exc
        # Never invoke a potentially blocking kill syscall on this thread.
        try:
            pending = request_termination(p)
        except OSError:
            identity = process_identity(p.pid)
            pending = [identity] if identity and still_running(identity) else []
    finally:
        selector.close()
        p.stdout.close()
        p.stderr.close()
    out, err = (bytes(b).decode(errors='replace') for b in buffers)
    truncated = [n > cap for n, cap in zip(totals, caps)]
    if failure:
        exc = TransportFailure(failure, out, err, truncated, pid=p.pid)
        exc.pending_terminations = pending
        if pending:
            exc.args = (str(failure)+'; termination pending for '+str(pending),)
        raise exc from failure
    return p.returncode, out, err, truncated
