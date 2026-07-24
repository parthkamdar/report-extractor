import requests


class OllamaClient:
    def post(self, url: str, body: dict, timeout_s: float) -> tuple[int, dict]:
        r = requests.post(url, json=body, timeout=timeout_s)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}
