"""可选的大模型适配层（OpenAI 兼容 /chat/completions）。

课程环境无外网、无模型密钥，因此默认关闭：enabled 为 False 时任何方法都立即返回 None，
不会发起网络请求。适配层保留的原因：
1. 演示“模型只负责措辞，不负责事实判定”的边界；
2. 单元测试用本地 stub HTTP 服务验证请求格式与失败回退，证明代码路径真实可跑。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from . import config


class LLMClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout: float | None = None):
        self.base_url = (base_url if base_url is not None else config.LLM_BASE_URL).rstrip("/")
        self.api_key = api_key if api_key is not None else config.LLM_API_KEY
        self.model = model if model is not None else config.LLM_MODEL
        self.timeout = timeout if timeout is not None else config.LLM_TIMEOUT_SECONDS

    @property
    def enabled(self) -> bool:
        return bool(config.LLM_ENABLED and self.base_url and self.model)

    def status(self) -> dict:
        return {"enabled": self.enabled, "base_url": self.base_url or "",
                "model": self.model or "", "reason": "" if self.enabled else
                ("未配置 MINDTRACE_LLM_* 或显式关闭，使用确定性策略" )}

    def complete(self, messages: list[dict], max_tokens: int | None = None) -> str | None:
        """调用模型；任何异常都返回 None，由上层回退到确定性策略。"""
        if not self.enabled:
            return None
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": max_tokens or config.LLM_MAX_TOKENS,
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"].strip()
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError, OSError):
            return None

    def polish_probe(self, concept_name: str, question: str) -> str | None:
        """只允许模型改写追问的措辞，不得改变判据与结论。"""
        if not self.enabled:
            return None
        text = self.complete([
            {"role": "system", "content": "你只负责把给定的追问改写得更口语化，不得改变其判据。"},
            {"role": "user", "content": f"概念：{concept_name}\n追问：{question}"},
        ])
        return text or None
