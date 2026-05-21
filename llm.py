import json
import os
import re
from dataclasses import dataclass
from typing import Any

from dotenv import load_dotenv
from logging_utils import log_call, logger, pretty_log

load_dotenv()

@log_call
def extract_json(text: str) -> Any:
    text = text.strip()
    text = re.sub(r"^```json|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"(\[.*\]|\{.*\})", text, re.DOTALL)
        if match:
            return json.loads(match.group(1))
        raise


@dataclass
class GeminiClient:
    model: str = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")

    @log_call
    def generate_json(self, prompt: str, fallback: Any) -> Any:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            logger.info("Gemini API key missing; using JSON fallback")
            pretty_log("LLM JSON fallback response", fallback)
            return fallback
        try:
            from google import genai

            logger.info("Asking Gemini for JSON using model=%s", self.model)
            client = genai.Client(api_key=api_key)
            response = client.models.generate_content(model=self.model, contents=prompt)
            raw_text = response.text or ""
            pretty_log("LLM raw JSON response", raw_text)
            parsed = extract_json(raw_text)
            pretty_log("LLM parsed JSON response", parsed)
            return parsed
        except Exception as exc:
            pretty_log("LLM JSON error, using fallback", str(exc))
            pretty_log("LLM JSON fallback response", fallback)
            return fallback

    @log_call
    def generate_text(self, prompt: str, fallback: str) -> str:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            logger.info("Gemini API key missing; using text fallback")
            pretty_log("LLM text fallback response", fallback)
            return fallback
        try:
            from google import genai

            logger.info("Asking Gemini for text using model=%s", self.model)
            client = genai.Client(api_key=api_key)
            response = client.models.generate_content(model=self.model, contents=prompt)
            pretty_log("LLM raw text response", response.text or "")
            text = (response.text or "").strip()
            result = text.strip("\"'") or fallback
            pretty_log("LLM parsed text response", result)
            return result
        except Exception as exc:
            pretty_log("LLM text error, using fallback", str(exc))
            pretty_log("LLM text fallback response", fallback)
            return fallback
