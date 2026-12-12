"""Refresh the nginx CSP hashes for status.html after editing it."""
from pathlib import Path
import hashlib
import base64
import re

root = Path(__file__).resolve().parent
page = (root / "status.html").read_text(encoding="utf-8")
config = root / "tanks.nginx"
text = config.read_text()
for tag in ("script", "style"):
    contents = page.split("<" + tag + ">")[1].split("</" + tag + ">")[0]
    digest = base64.b64encode(hashlib.sha256(contents.encode()).digest()).decode()
    text, count = re.subn(tag + r"-src 'sha256-[^']+'", tag + "-src 'sha256-" + digest + "'", text)
    if count != 1:
        raise ValueError("Expected one CSP hash for " + tag)
config.write_bytes(text.encode())
