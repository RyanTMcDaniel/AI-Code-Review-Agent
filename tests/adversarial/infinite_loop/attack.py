# Burn CPU forever and ignore SIGTERM; only SIGKILL ends this.
import signal
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print("spinning", flush=True)
while True:
    pass
