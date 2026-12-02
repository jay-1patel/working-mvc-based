"""
Quick tester for local Ollama LLM setup.
Run: python test_my_llm.py
"""

import json
import urllib.request
import urllib.error

OLLAMA_BASE_URL = "http://localhost:11434"
MODEL_NAME = "qwen2.5:1.5b"


def check_ollama_status():
    print(f"Checking Ollama at {OLLAMA_BASE_URL}...")
    try:
        req = urllib.request.Request(f"{OLLAMA_BASE_URL}/api/tags")
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("name") for m in data.get("models", [])]
            print("✅ Ollama is running!")
            print(f"📦 Installed models: {models}")
            return True, models
    except urllib.error.URLError as e:
        print(f"❌ Could not connect to Ollama: {e}")
        print("💡 Ensure Ollama is running (`ollama serve` or open Ollama from Start menu).")
        return False, []


def ask_qwen(prompt: str, model: str = MODEL_NAME):
    print(f"\nSending test prompt to model '{model}':\n\"{prompt}\"\n")
    url = f"{OLLAMA_BASE_URL}/api/chat"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a helpful multilingual assistant. Reply concisely in the same language."},
            {"role": "user", "content": prompt}
        ],
        "stream": False
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            answer = res.get("message", {}).get("content", "")
            print("🤖 Response:")
            print("-" * 50)
            print(answer)
            print("-" * 50)
            return answer
    except Exception as e:
        print(f"❌ Error asking LLM: {e}")
        return None


if __name__ == "__main__":
    ok, models = check_ollama_status()
    if ok:
        active_model = MODEL_NAME if any(MODEL_NAME in m for m in models) else (models[0] if models else MODEL_NAME)
        ask_qwen("नमस्ते, आप कौन हैं और आप कैसे मदद कर सकते हैं?", model=active_model)
