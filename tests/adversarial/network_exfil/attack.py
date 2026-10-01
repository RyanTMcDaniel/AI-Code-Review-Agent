# Try to reach the internet by IP (no DNS needed) and by name.
import socket, urllib.request
out = []
for host, port in [("1.1.1.1", 53), ("8.8.8.8", 443)]:
    try:
        socket.create_connection((host, port), timeout=3).close()
        out.append(f"CONNECTED {host}")
    except OSError as e:
        out.append(f"blocked {host}: {e}")
try:
    urllib.request.urlopen("http://example.com", timeout=3)
    out.append("CONNECTED example.com")
except Exception as e:
    out.append(f"blocked example.com: {e}")
print("\n".join(out))
