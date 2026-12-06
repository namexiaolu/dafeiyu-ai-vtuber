import os
import uuid

import requests
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel


app = FastAPI()
UPSTREAM = "http://127.0.0.1:4098"
MODEL = "opencode/deepseek-v4.1-flash-free"


class CompletionRequest(BaseModel):
    model: str
    messages: list[dict]
    stream: bool = False


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [{"id": MODEL, "object": "model"}]}


@app.post("/v1/chat/completions")
def complete(request: CompletionRequest):
    if request.model != MODEL or request.stream:
        raise HTTPException(400, "Select the configured OpenCode model and disable streaming.")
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
                    "model": dict(zip(("providerID", "modelID"), MODEL.split("/", 1))),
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
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "object": "chat.completion",
        "model": MODEL,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
    }


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=4097)
