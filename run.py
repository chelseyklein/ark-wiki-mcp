import importlib.util
import os
import subprocess
import sys

REQUIRED = ["requests", "bs4", "mcp"]

if any(importlib.util.find_spec(pkg) is None for pkg in REQUIRED):
    requirements = os.path.join(os.path.dirname(os.path.abspath(__file__)), "requirements.txt")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", requirements], check=True)

import server

server.mcp.run()
