"""Quick smoke-test: verify each agent's API key + endpoint.

Uses OpenAI-compatible /chat/completions (DeepSeek and DashScope both support it).
Strips [1m]/[200k] annotations from model names automatically.
"""

import os
import json
import httpx
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), ".env"))

AGENTS = [
    ("CODE_PLANNER",   "CODE_PLANNER_API_KEY",   "CODE_PLANNER_BASE_URL",   "CODE_PLANNER_MODEL"),
    ("CODE_GENERATOR", "CODE_GENERATOR_API_KEY", "CODE_GENERATOR_BASE_URL", "CODE_GENERATOR_MODEL"),
    ("CODE_EVALUATOR", "CODE_EVALUATOR_API_KEY", "CODE_EVALUATOR_BASE_URL", "CODE_EVALUATOR_MODEL"),
]


def strip_annotation(model: str) -> str:
    return model[:model.index("[")].rstrip() if "[" in model else model


def check_agent(name: str, key_var: str, url_var: str, model_var: str) -> bool:
    api_key  = os.getenv(key_var, "")
    base_url = os.getenv(url_var, "").rstrip("/")
    model    = strip_annotation(os.getenv(model_var, ""))

    print(f"\n{'='*60}")
    print(f"Agent : {name}")
    print(f"Model : {model}")
    print(f"URL   : {base_url}")
    short = api_key[:12] + "..." + api_key[-6:] if len(api_key) > 18 else api_key
    print(f"Key   : {short}")

    if not api_key or not base_url or not model:
        print("SKIP  : missing env vars")
        return False

    url = f"{base_url}/chat/completions"
    body = {
        "model": model,
        "max_tokens": 16,
        "messages": [{"role": "user", "content": "Reply with the single word: OK"}],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        resp = httpx.post(url, json=body, headers=headers, timeout=30.0)
        if resp.status_code == 200:
            data = resp.json()
            text = (data["choices"][0]["message"]["content"] or "").strip()
            print(f"PASS  : HTTP 200 — response: {text!r}")
            return True
        else:
            print(f"FAIL  : HTTP {resp.status_code}")
            try:
                err = resp.json()
                print(f"        {json.dumps(err, ensure_ascii=False)[:400]}")
            except Exception:
                print(f"        {resp.text[:400]}")
            return False
    except httpx.TimeoutException:
        print("FAIL  : request timed out (30s)")
    except httpx.ConnectError as e:
        print(f"FAIL  : connection error — {e}")
    except Exception as e:
        print(f"FAIL  : {type(e).__name__}: {e}")
    return False


if __name__ == "__main__":
    results = []
    for args in AGENTS:
        results.append(check_agent(*args))
    passed = sum(results)
    total = len(results)
    print(f"\n{'='*60}")
    print(f"Result: {passed}/{total} agents passed")
    print()
