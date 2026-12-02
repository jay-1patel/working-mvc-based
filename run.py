import os
import sys
import time
import threading
import webbrowser
import subprocess

# Set base directories
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VENV_PYTHON = os.path.join(BASE_DIR, ".venv", "Scripts", "python.exe")
MAIN_PY = os.path.join(BASE_DIR, "backend", "main.py")

# Ensure fast offline startup without HuggingFace network retries
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

def open_frontend_browser():
    """Wait for Uvicorn server to bind and automatically open the frontend in browser."""
    time.sleep(3)
    frontend_url = "http://localhost:9000/admin"
    print(f"\n[OK] Opening Login Page in your default browser: {frontend_url}\n")
    try:
        webbrowser.open(frontend_url)
    except Exception:
        pass

if __name__ == "__main__":
    print("=" * 65)
    print("  Starting WhatsApp Chatbot Backend & Frontend System")
    print("  Server:   http://localhost:9000")
    print("  Frontend: http://localhost:9000/admin")
    print("  Docs:     http://localhost:9000/docs")
    print("=" * 65)

    # Launch browser thread
    threading.Thread(target=open_frontend_browser, daemon=True).start()

    # Prefer the project's virtual environment python if available
    python_bin = VENV_PYTHON if os.path.isfile(VENV_PYTHON) else sys.executable

    # Run the main backend
    try:
        subprocess.run([python_bin, MAIN_PY], cwd=BASE_DIR)
    except KeyboardInterrupt:
        print("\nServer stopped.")
