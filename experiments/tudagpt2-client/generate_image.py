
import requests
import json

API_KEY = "YOUR_API_KEY"
BASE_URL = "https://tudagpt2.hrz.tu-darmstadt.de"

response = requests.post(
    f"{BASE_URL}/api/v1/images/generations",
    headers={
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    },
    json={
        "model": "gpt-image-2",
        "prompt": "A photorealistic wooden chair on a plain white background",
        "size": "1024x1024",
        "n": 1,
    },
    timeout=300,
)

print("Status code:", response.status_code)

try:
    print(json.dumps(response.json(), indent=2))
except ValueError:
    print(response.text)
