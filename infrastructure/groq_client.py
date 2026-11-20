"""Groq OpenAI-compatible client with model discovery, tool-calling loop, retries, and vision support."""

import asyncio
import base64
import json
import aiohttp
from openai import OpenAI
from config.settings import (
    ACTIVE_GROQ_MODELS,
    ACTIVE_GROQ_VISION_MODELS,
    AI_TIMEOUT_SECONDS,
    GROQ_API_KEY,
    GROQ_BASE_URL,
)
from infrastructure.shell_executor import HeavyCommandIntercept


class GroqAIClient:
    def __init__(self, system_instruction: str, tool_schemas: list[dict], tool_map: dict):
        self.client = OpenAI(api_key=GROQ_API_KEY, base_url=GROQ_BASE_URL)
        self.system_instruction = system_instruction
        self.tool_schemas = tool_schemas
        self.tool_map = tool_map

    def _get_candidate_models(self, preferred: list[str], vision_only: bool = False) -> list[str]:
        candidates = list(preferred)
        try:
            available = [
                m.id for m in self.client.models.list().data
                if "whisper" not in m.id.lower()
                and "tts" not in m.id.lower()
                and "orpheus" not in m.id.lower()
                and "guard" not in m.id.lower()
                and "safety" not in m.id.lower()
                and "allam" not in m.id.lower()
            ]
            if vision_only:
                available = [
                    m for m in available
                    if "vision" in m.id.lower() or "scout" in m.id.lower() or "qwen" in m.id.lower()
                ]
            available.sort(
                key=lambda x: (
                    0 if any(k in x.lower() for k in ("8b", "9b", "11b", "17b", "20b", "27b", "instant")) else 1,
                    x,
                )
            )
            for m_id in available:
                if m_id not in candidates:
                    candidates.append(m_id)
        except Exception:
            pass
        return candidates

    def _sync_generate(self, model_name: str, prompt: str, temp: float, history: list[dict] = None) -> str:
        messages = [{"role": "system", "content": self.system_instruction}]
        if history:
            messages.extend(history)
        messages.append({"role": "user", "content": prompt})

        for _ in range(8):
            completion = self.client.chat.completions.create(
                model=model_name,
                messages=messages,
                tools=self.tool_schemas,
                tool_choice="auto",
                temperature=temp,
                timeout=AI_TIMEOUT_SECONDS,
            )
            msg = completion.choices[0].message

            if not msg.tool_calls:
                return msg.content or ""

            messages.append(msg.model_dump(exclude_none=True))

            for tool_call in msg.tool_calls:
                fn_name = tool_call.function.name
                raw_args = tool_call.function.arguments or "{}"
                try:
                    parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except json.JSONDecodeError:
                    parsed_args = {}

                fn = self.tool_map.get(fn_name)
                if not fn:
                    tool_result = json.dumps({"error": f"Unknown tool: {fn_name}"})
                else:
                    try:
                        result = fn(**parsed_args)
                        tool_result = result if isinstance(result, str) else json.dumps(result)
                    except HeavyCommandIntercept:
                        raise
                    except Exception as tool_err:
                        tool_result = json.dumps({"error": str(tool_err)})

                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": tool_result,
                })

        return "Maximum tool execution steps reached."

    async def generate_text(self, prompt: str, temp: float = 0.2, history: list[dict] = None) -> str:
        primary_error = None
        for idx, model_name in enumerate(self._get_candidate_models(ACTIVE_GROQ_MODELS)):
            for _ in range(2):
                try:
                    return await asyncio.wait_for(
                        asyncio.to_thread(self._sync_generate, model_name, prompt, temp, history),
                        timeout=AI_TIMEOUT_SECONDS,
                    )
                except HeavyCommandIntercept:
                    raise
                except asyncio.TimeoutError:
                    err = TimeoutError(f"Model {model_name} timed out after {int(AI_TIMEOUT_SECONDS)}s")
                    if idx == 0 or primary_error is None:
                        primary_error = err
                    print(f"[WARN] {err}. Switching/retrying...", flush=True)
                    break
                except Exception as e:
                    err_str = str(e)
                    if idx == 0 or ("404" not in err_str and "model_not_found" not in err_str):
                        primary_error = e
                    if "503" in err_str or "429" in err_str or "rate_limit" in err_str.lower():
                        print(f"[WARN] Model {model_name} busy (503/429). Retrying in 2s...", flush=True)
                        await asyncio.sleep(2)
                    else:
                        break
        raise primary_error

    def _sync_generate_image(self, model_name: str, image_bytes: bytes, mime_type: str, prompt: str) -> str:
        b64_img = base64.b64encode(image_bytes).decode("utf-8")
        data_url = f"data:{mime_type};base64,{b64_img}"
        user_prompt = prompt if prompt else "Describe this image in detail."

        completion = self.client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": self.system_instruction},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_prompt},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ],
            temperature=0.2,
            timeout=AI_TIMEOUT_SECONDS,
        )
        return completion.choices[0].message.content or ""

    async def analyze_image_url(self, image_url: str, mime_type: str, prompt: str) -> str:
        async with aiohttp.ClientSession() as session:
            async with session.get(image_url) as resp:
                if resp.status != 200:
                    return "Failed to download the attached image."
                image_bytes = await resp.read()

        primary_error = None
        for idx, model_name in enumerate(self._get_candidate_models(ACTIVE_GROQ_VISION_MODELS, vision_only=True)):
            for _ in range(2):
                try:
                    reply_text = await asyncio.wait_for(
                        asyncio.to_thread(self._sync_generate_image, model_name, image_bytes, mime_type, prompt),
                        timeout=AI_TIMEOUT_SECONDS,
                    )
                    if reply_text:
                        return reply_text
                except Exception as e:
                    err_str = str(e)
                    if idx == 0 or ("404" not in err_str and "model_not_found" not in err_str):
                        primary_error = e
                    if "503" in err_str or "429" in err_str or "rate_limit" in err_str.lower():
                        print(f"[WARN] Image model {model_name} busy (503/429). Retrying in 2s...", flush=True)
                        await asyncio.sleep(2)
                    else:
                        break

        return f"System failed to process the attached image due to error: {primary_error}"
