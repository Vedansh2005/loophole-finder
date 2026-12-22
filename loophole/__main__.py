"""python -m loophole [port]: start the app and open it in the browser."""
import sys
import threading
import webbrowser

import uvicorn

port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
if "--no-browser" not in sys.argv:
    threading.Timer(1.5, webbrowser.open, [f"http://127.0.0.1:{port}"]).start()
print(f"Loophole Finder is at http://127.0.0.1:{port}  (Ctrl+C to stop)")
uvicorn.run("loophole.server:app", host="127.0.0.1", port=port, log_level="warning")
