import json
import os
from pathlib import Path
import uuid

import requests
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel


app = FastAPI()
UPSTREAM = "http://127.0.0.1:4098"
MODEL = "opencode/deepseek-v4.1-flash-free"
CONFIG = Path(__file__).resolve().parents[1] / "config.json"
BRIDGE_URLS = {"http://127.0.0.1:4097/v1", "http://localhost:4097/v1"}


def configured_models():
    try:
        settings = json.loads(CONFIG.read_text(encoding="utf-8"))["chatgpt"]
        slots = settings.get("fallback_endpoints")
        if isinstance(slots, list):
            backups = [
                slot.get("model") or "" for slot in slots[:3]
                if isinstance(slot, dict) and (slot.get("api") or "").rstrip("/") in BRIDGE_URLS
            ]
        else:
            backups = (settings.get("fallback_models") or "").splitlines()
        candidates = [settings.get("model") or MODEL, *backups]
    except (OSError, ValueError, KeyError):
        candidates = [MODEL]
    return list(dict.fromkeys(
        model.strip() for model in candidates if all(model.strip().partition("/")[::2]) and "/" in model
    ))


class CompletionRequest(BaseModel):
    model: str
    messages: list[dict]
    stream: bool = False


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [{"id": model, "object": "model"} for model in configured_models()]}


@app.post("/v1/chat/completions")
def complete(request: CompletionRequest):
    if request.model not in configured_models():
        raise HTTPException(400, "Select a configured OpenCode model.")
    auth = None
    if password := os.environ.get("OPENCODE_SERVER_PASSWORD"):
        auth = (os.environ.get("OPENCODE_SERVER_USERNAME") or "opencode", password)
    with requests.Session() as client:
        client.trust_env = False
        client.auth = auth
        session_id = None
        try:
            response = client.post(
                f"{UPSTREAM}/session",
                json={
                    "title": "Live chat",
                    "permission": [{"permission": "*", "pattern": "*", "action": "ask"}],
                },
                timeout=5,
            )
            response.raise_for_status()
            session_id = response.json()["id"]
            system = "\n".join([
                "Reply only with text. Do not use tools.",
                *(str(m["content"]) for m in request.messages if m.get("role") == "system"),
            ])
            dialogue = "\n".join(
                f"{m['role']}: {m['content']}" for m in request.messages if m.get("role") != "system"
            )
            response = client.post(
                f"{UPSTREAM}/session/{session_id}/message",
                json={
                    "model": dict(zip(("providerID", "modelID"), request.model.split("/", 1))),
                    "agent": "live-reply",
                    "system": system,
                    "parts": [{"type": "text", "text": dialogue}],
                },
                timeout=45,
            )
            response.raise_for_status()
            result = response.json()
            answer = "".join(part["text"] for part in result["parts"] if part.get("type") == "text")
            if result["info"].get("error") or not answer.strip():
                raise HTTPException(502, "OpenCode returned no reply.")
        except requests.Timeout as exc:
            if session_id:
                try:
                    client.post(f"{UPSTREAM}/session/{session_id}/abort", timeout=3)
                except requests.RequestException:
                    pass
            raise HTTPException(504, "OpenCode timed out.") from exc
        except (requests.RequestException, KeyError, ValueError) as exc:
            raise HTTPException(502, "OpenCode request failed.") from exc
        finally:
            if session_id:
                try:
                    client.delete(f"{UPSTREAM}/session/{session_id}", timeout=3).raise_for_status()
                except requests.RequestException:
                    pass
    completion_id = f"chatcmpl-{uuid.uuid4().hex}"
    if request.stream:
        def events():
            for delta, finish_reason in (({"role": "assistant", "content": answer}, None), ({}, "stop")):
                chunk = {
                    "id": completion_id, "object": "chat.completion.chunk", "model": request.model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
                }
                yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(events(), media_type="text/event-stream")
    return {
        "id": completion_id,
        "object": "chat.completion",
        "model": request.model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
    }


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=4097)
