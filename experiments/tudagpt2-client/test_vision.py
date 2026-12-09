import requests
import base64
import mimetypes
import time
from pathlib import Path

API_KEY = "YOUR_API_KEY"
BASE_URL = "https://tudagpt2.hrz.tu-darmstadt.de"

'''
Recommended order

MODELS = [
    "hessian.ai/Qwen3.8-27B",
    "gwdg/qwen3.8-27b",
    "gwdg/qwen3.5-397b-a17b",
    "gwdg/qwen3.6-35b-a3b",
    "gwdg/deepseek-v4.1-flash-1017",
    "gwdg/gemma-4-31b-it",
    "hessian.ai/gemma-4-31B-it",
    "gwdg/mistral-large-4-1t-a52b",
    "hessian.ai/Mistral-Medium-3.5-128B",
    "hessian.ai/qwen3-vl-30b-a3b-instruct-awq",
    "gwdg/qwen3-omni-30b-a3b-instruct",
    "hessian.ai/Ministral-3-14B-Instruct-2512",
]
'''

MODELS = [
    "hessian.ai/Qwen3.8-27B",
    "gwdg/qwen3.8-27b",
    "gwdg/qwen3.5-397b-a17b",
    "gwdg/qwen3.6-35b-a3b",
    "gwdg/deepseek-v4.1-flash-1017",
    "gwdg/gemma-4-31b-it",
    "hessian.ai/gemma-4-31B-it",
    "gwdg/mistral-large-4-1t-a52b",
    "hessian.ai/Mistral-Medium-3.5-128B",
    "hessian.ai/qwen3-vl-30b-a3b-instruct-awq",
    "gwdg/qwen3-omni-30b-a3b-instruct",
    "hessian.ai/Ministral-3-14B-Instruct-2512",
]

IMAGE_PATH = Path("test_image.jpg")

PROMPT = """
What can you see in the image? Please give a short 2 sentence description.
"""

# Encode image as Base64
mime_type = mimetypes.guess_type(IMAGE_PATH)[0] or "image/jpeg"
encoded_image = base64.b64encode(
    IMAGE_PATH.read_bytes()
).decode("utf-8")

image_url = f"data:{mime_type};base64,{encoded_image}"

# Test both DeepSeek models
for model in MODELS:
    print(f"\nTesting model: {model}")
    start = time.perf_counter()

    try:
        response = requests.post(
            f"{BASE_URL}/api/chat/completions",
            headers={
                "Authorization": f"Bearer {API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": PROMPT,
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": image_url
                                },
                            },
                        ],
                    }
                ],
                "max_tokens": 4096,
                "stream": False,
            },
            timeout=180,
        )

        elapsed = time.perf_counter() - start

        print(f"Status code: {response.status_code}")
        print(f"Response time: {elapsed:.2f}s")

        if response.ok:
            data = response.json()

            print("\nImage analysis:")
            print(data["choices"][0]["message"]["content"])

            print("\nToken usage:")
            print(data.get("usage", "Not available"))
        else:
            print(response.text)

    except requests.RequestException as error:
        print(f"Request failed: {error}")


''' OUTPUT recorded as of 09-12-26:
Testing model: gwdg/qwen3.8-27b
Status code: 200
Response time: 126.97s

Image analysis:


Rain droplets of varying sizes cling to a window pane, softening everything behind the glass into a blur. A perforated amber light glows in the upper left, while a warm orange haze spreads along the bottom against a dark, muted backdrop.

Token usage:
{'completion_tokens': 236, 'prompt_tokens': 16242, 'total_tokens': 16478, 'completion_tokens_details': {'reasoning_tokens': 183}}

Testing model: hessian.ai/Qwen3.8-27B
Status code: 200
Response time: 0.17s

Image analysis:


A close-up of raindrops beading on a windowpane, shot with a shallow depth of field so the central droplets stand in sharp focus. Behind the wet glass, the background blurs into dark teal tones, broken by a soft orange streetlight in the upper left and a warm peach glow along the bottom.

Token usage:
{'completion_tokens': 317, 'prompt_tokens': 16242, 'total_tokens': 16559, 'completion_tokens_details': {'reasoning_tokens': 250}, 'prompt_tokens_details': {'cached_tokens': 0, 'cache_write_tokens': 0, 'cache_creation_tokens': 0}}

Testing model: gwdg/qwen3.5-397b-a17b
Status code: 200
Response time: 0.13s

Image analysis:


Raindrops cling to a dark glass surface, creating a textured foreground against a blurred, moody background. A soft, circular orange light glows in the upper left corner, resembling a streetlamp or moon viewed through the storm.

Token usage:
{'completion_tokens': 467, 'prompt_tokens': 16200, 'total_tokens': 16667, 'completion_tokens_details': {'reasoning_tokens': 418}}

Testing model: gwdg/qwen3.6-35b-a3b
Status code: 200
Response time: 0.13s

Image analysis:


The image captures a close-up view of water droplets clinging to a glass surface, likely a window. Through the wet glass, a soft, out-of-focus orb of warm light glows in the upper left against a dark, cool-toned atmosphere.

Token usage:
{'completion_tokens': 852, 'prompt_tokens': 16200, 'total_tokens': 17052, 'completion_tokens_details': {'reasoning_tokens': 798}}

Testing model: gwdg/deepseek-v4.1-flash-1017
Status code: 503
Response time: 5.62s
{"error":{"message":"litellm.ServiceUnavailableError: ServiceUnavailableError: OpenAIException - No instance available for service 'deepseek-v4.1-flash-1017'. Try again later.. Received Model Group=gwdg/deepseek-v4.1-flash-1017\nAvailable Model Group Fallbacks=None","type":"internal_server_error","param":null,"code":"503"}}

Testing model: gwdg/gemma-4-31b-it
Status code: 200
Response time: 0.12s

Image analysis:
Raindrops are scattered across a glass surface, creating a blurred and moody atmosphere. In the background, a single, soft bokeh light glows through the dark, rainy scene.

Token usage:
{'completion_tokens': 35, 'prompt_tokens': 298, 'total_tokens': 333, 'completion_tokens_details': {'reasoning_tokens': 0}}

Testing model: hessian.ai/gemma-4-31B-it
Status code: 200
Response time: 0.13s

Image analysis:
Raindrops are scattered across a glass surface, creating a blurred and moody effect. In the background, a soft, out-of-focus golden light glows through the dark tones.

Token usage:
{'completion_tokens': 37, 'prompt_tokens': 300, 'total_tokens': 337}

Testing model: gwdg/mistral-large-4-1t-a52b
Status code: 503
Response time: 5.61s
{"error":{"message":"litellm.ServiceUnavailableError: ServiceUnavailableError: OpenAIException - No instance available for service 'mistral-large-4-1t-a52b'. Try again later.. Received Model Group=gwdg/mistral-large-4-1t-a52b\nAvailable Model Group Fallbacks=None","type":"internal_server_error","param":null,"code":"503"}}

Testing model: hessian.ai/Mistral-Medium-3.5-128B
Status code: 200
Response time: 0.12s

Image analysis:
The image shows rain droplets on a window, creating a textured, blurred view of the outside. In the background, there is a large, indistinct orange circle, possibly a streetlight or the moon.

Token usage:
{'completion_tokens': 43, 'prompt_tokens': 2398, 'total_tokens': 2441}

Testing model: hessian.ai/qwen3-vl-30b-a3b-instruct-awq
Status code: 200
Response time: 8.01s

Image analysis:
The image shows a close-up of a glass surface, likely a window, covered in numerous water droplets of varying sizes. In the upper left, a circular, warm light source is visible through the droplets, creating a soft, out-of-focus glow against the dark, rainy background.

Token usage:
{'completion_tokens': 59, 'prompt_tokens': 16197, 'total_tokens': 16256}

Testing model: gwdg/qwen3-omni-30b-a3b-instruct
Status code: 200
Response time: 0.11s

Image analysis:
The image shows a circular, cratered body, likely the moon, seen through a dark, rain-splattered windowpane. The scene depicts a rainy dusk, with water droplets blurring the view of the faint, off-white celestial object and the backdrop.

Token usage:
{'completion_tokens': 54, 'prompt_tokens': 12411, 'total_tokens': 12465}

Testing model: hessian.ai/Ministral-3-14B-Instruct-2512
Status code: 200
Response time: 0.11s

Image analysis:
The image features a close-up view of water droplets on a transparent surface. Through the droplets, an out-of-focus colored object, which looks like a misshapen mask, is visible.

Token usage:
{'completion_tokens': 39, 'prompt_tokens': 2386, 'total_tokens': 2425}
'''