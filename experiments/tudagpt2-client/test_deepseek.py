import requests
import time
import os

API_KEY = os.getenv("TUDAGPT_API_KEY", "sk-c658ce379758481190811f4901ca8ed3")
BASE_URL = "https://tudagpt2.hrz.tu-darmstadt.de"

''' 
Recommended order

MODELS = [
    "gwdg/deepseek-v4.1-flash-1017",
    "gwdg/glm-5.3",
    "gwdg/mistral-large-4-1t-a52b",
    "gwdg/deepseek-v4-flash-0731",
    "gwdg/glm-5.3-flash",
    "hessian.ai/GLM-5.2-AWQ-INT4",
    "gwdg/qwen3.8-27b",
    "hessian.ai/Qwen3.8-27B",
    "hessian.ai/Mistral-Medium-3.5-128B",
    "gwdg/qwen3.6-35b-a3b",
    "gwdg/qwen3-coder-next",
    "gwdg/qwen3.5-397b-a17b",
    "gwdg/gemma-4-31b-it",
    "hessian.ai/gemma-4-31B-it",
]
'''

MODELS = [
    "gwdg/deepseek-v4-flash-0731",
    "gwdg/deepseek-v4.1-flash-1017",
    "gwdg/glm-5.3",
    "gwdg/mistral-large-4-1t-a52b",
    "gwdg/glm-5.3-flash",
    "hessian.ai/GLM-5.2-AWQ-INT4",
    "gwdg/qwen3.8-27b",
    "hessian.ai/Qwen3.8-27B",
    "hessian.ai/Mistral-Medium-3.5-128B",
    "gwdg/qwen3.6-35b-a3b",
    "gwdg/qwen3-coder-next",
    "gwdg/qwen3.5-397b-a17b",
    "gwdg/gemma-4-31b-it",
    "hessian.ai/gemma-4-31B-it",
]


MAX_RATE_LIMIT_RETRIES = 3

PROMPT = "Explain general relativity in 3 sentences"



def generate(messages):
    for model in MODELS:
        print(f"\nTrying model: {model}")

        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            start = time.perf_counter()

            response = requests.post(
                f"{BASE_URL}/api/chat/completions",
                headers={
                    "Authorization": f"Bearer {API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "messages": messages,
                    "max_tokens": 4096,
                    "stream": False,
                },
                timeout=120,
            )

            elapsed = time.perf_counter() - start

            print(
                f"HTTP {response.status_code} "
                f"({elapsed:.2f}s)"
            )

            # Successful generation
            if response.ok:
                return model, response.json()

            print(response.text)

            # Model unavailable: immediately switch
            if (
                response.status_code == 503
                or "litellm.ServiceUnavailableError"
                in response.text
            ):
                print("Model unavailable. Switching model...")
                break

            # Rate limit: retry the same model
            if response.status_code == 429:
                if attempt == MAX_RATE_LIMIT_RETRIES:
                    raise RuntimeError(
                        "Rate limit persists after retries."
                    )

                delay = 10 * (2 ** attempt)

                retry_after = response.headers.get("Retry-After")

                if retry_after and retry_after.isdigit():
                    delay = max(delay, int(retry_after))

                print(f"Rate limited. Retrying in {delay}s...")
                time.sleep(delay)
                continue

            # Unexpected errors: stop
            response.raise_for_status()

    raise RuntimeError("All fallback models are unavailable.")


if __name__ == "__main__":
    start = time.perf_counter()

    model, data = generate([
        {"role": "user", "content": PROMPT}
    ])

    elapsed = time.perf_counter() - start

    print("\n" + "=" * 60)
    print(f"Successful model: {model}")
    print(f"Total response time: {elapsed:.2f}s")
    print("=" * 60)

    print("\nGenerated text:")
    print(data["choices"][0]["message"]["content"])

    print("\nToken usage:")
    print(data.get("usage", "Not available"))
