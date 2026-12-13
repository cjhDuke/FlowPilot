import os
import sys
from getpass import getpass

import httpx


API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"


def chat_completion(api_key, messages, max_tokens, **options):
    response = httpx.post(
        API_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": MODEL,
            "messages": messages,
            "thinking": {"type": "disabled"},
            "max_tokens": max_tokens,
            "stream": False,
            **options,
        },
        timeout=30,
        follow_redirects=False,
    )
    response.raise_for_status()
    return response.json()


def check_connection(api_key):
    result = chat_completion(api_key, [{"role": "user", "content": "Reply with exactly OK."}], 8)
    if result["choices"][0]["message"]["content"].strip() != "OK":
        raise ValueError("接口已响应，但回复不是预期的 OK。")
    return result["model"]


if __name__ == "__main__":
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key and sys.stdin.isatty():
        key = getpass("输入 DeepSeek API Key（不回显，不保存）：")
    if not key:
        sys.exit("缺少 DEEPSEEK_API_KEY；未发送请求。")
    try:
        model = check_connection(key)
    except httpx.HTTPStatusError as error:
        sys.exit(f"DeepSeek 返回 HTTP {error.response.status_code}，连通性测试未通过。")
    except httpx.RequestError as error:
        sys.exit(f"无法连接 DeepSeek：{error}")
    print(f"通过：HTTP 200，模型 {model}，回复 OK。")
