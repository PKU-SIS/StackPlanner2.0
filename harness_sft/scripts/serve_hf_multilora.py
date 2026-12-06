"""Lightweight OpenAI-Compatible Multi-LoRA Inference Server for Qwen3.5-4B / 9B.

Runs in `/home/qiuzh/work/cache/conda/envs/qwen35/bin/python` (Transformers 5.x + PEFT)
using only Python stdlib `http.server` + `torch` + `transformers` + `peft`:
  - Loads the base Qwen3.5 model once in bfloat16 on GPU.
  - Dynamically attaches any number of role LoRA adapters (`--lora central-lora=/path/...`)
    and switches per-request (`model="Qwen3.5-4B"` -> `disable_adapter()`,
    `model="central-lora"` -> `set_adapter("central-lora")`) with zero extra VRAM.
  - Supports OpenAI `tools` function-calling schema, parsing both Hermes JSON
    (`<tool_call>{"name": ..., "arguments": ...}</tool_call>`) and Qwen3.5/Coder XML
    (`<tool_call><function=name><parameter=k>v</parameter></function></tool_call>`).
"""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)
_XML_FN_RE = re.compile(r"<function=([^\s>]+)>\s*(.*?)\s*</function>", re.DOTALL)
_XML_PARAM_RE = re.compile(r"<parameter=([^\s>]+)>\s?(.*?)\s?</parameter>", re.DOTALL)
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def _coerce_param_value(raw_val: str, prop_schema: dict | None) -> Any:
    ptype = (prop_schema or {}).get("type")
    stripped = raw_val.strip()
    if ptype in ("object", "array"):
        try:
            return json.loads(stripped)
        except Exception:
            return raw_val
    if ptype == "boolean":
        if stripped.lower() in ("true", "false"):
            return stripped.lower() == "true"
    if ptype == "integer":
        try:
            return int(stripped)
        except Exception:
            pass
    if ptype == "number":
        try:
            return float(stripped)
        except Exception:
            pass
    if stripped.startswith(("{", "[")) and ptype != "string":
        try:
            return json.loads(stripped)
        except Exception:
            pass
    return raw_val


def parse_qwen_tool_calls(text: str, tools: list[dict] | None) -> tuple[str, list[dict]]:
    cleaned = _THINK_RE.sub("", text)
    tool_schemas: dict[str, dict] = {}
    for t in tools or []:
        fn = t.get("function") or {}
        if fn.get("name"):
            tool_schemas[fn["name"]] = (fn.get("parameters") or {}).get("properties") or {}

    calls: list[dict] = []

    def _extract_one(body: str) -> bool:
        # 1. Try Hermes JSON format: {"name": "...", "arguments": {...}}
        try:
            obj = json.loads(body)
            if isinstance(obj, dict) and "name" in obj:
                args = obj.get("arguments", {})
                if not isinstance(args, str):
                    args = json.dumps(args, ensure_ascii=False)
                calls.append({
                    "id": f"call_{uuid.uuid4().hex[:16]}",
                    "type": "function",
                    "function": {"name": str(obj["name"]), "arguments": args},
                })
                return True
        except Exception:
            pass
        # 2. Try Qwen3.5 / Qwen3-Coder XML format: <function=name><parameter=k>v</parameter></function>
        m_fn = _XML_FN_RE.search(body)
        if m_fn:
            fn_name = m_fn.group(1).strip()
            fn_body = m_fn.group(2)
            props = tool_schemas.get(fn_name, {})
            args_dict: dict[str, Any] = {}
            for pm in _XML_PARAM_RE.finditer(fn_body):
                pkey = pm.group(1).strip()
                pval = pm.group(2)
                if pval.startswith("\n"):
                    pval = pval[1:]
                if pval.endswith("\n"):
                    pval = pval[:-1]
                args_dict[pkey] = _coerce_param_value(pval, props.get(pkey))
            calls.append({
                "id": f"call_{uuid.uuid4().hex[:16]}",
                "type": "function",
                "function": {"name": fn_name, "arguments": json.dumps(args_dict, ensure_ascii=False)},
            })
            return True
        return False

    remaining_parts = []
    last_end = 0
    for m in _TOOL_CALL_RE.finditer(cleaned):
        if _extract_one(m.group(1)):
            remaining_parts.append(cleaned[last_end : m.start()])
            last_end = m.end()
    remaining_parts.append(cleaned[last_end:])
    visible_content = "".join(remaining_parts).strip()
    return visible_content, calls


def normalize_incoming_messages(messages: list[dict]) -> list[dict]:
    norm = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content")
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
            content = "\n".join(parts)
        content = "" if content is None else str(content)
        out: dict[str, Any] = {"role": role, "content": content}
        if role == "assistant" and m.get("tool_calls"):
            tcs = []
            for tc in m["tool_calls"]:
                fn = dict(tc.get("function") or {})
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                fn["arguments"] = args
                tcs.append({"id": tc.get("id", "call_0"), "type": "function", "function": fn})
            out["tool_calls"] = tcs
        if role == "tool":
            if m.get("tool_call_id"):
                out["tool_call_id"] = m["tool_call_id"]
            if m.get("name"):
                out["name"] = m["name"]
        norm.append(out)
    return norm


class MultiLoRAEngine:
    def __init__(self, base_model_path: str, served_name: str, lora_specs: list[tuple[str, str]], max_ctx: int) -> None:
        self.served_name = served_name
        self.max_ctx = max_ctx
        self.lock = threading.Lock()
        self.adapter_names: set[str] = set()

        print(f"[server] Loading tokenizer & base model from {base_model_path} ...", flush=True)
        self.tokenizer = AutoTokenizer.from_pretrained(base_model_path, trust_remote_code=True)
        if self.tokenizer.pad_token_id is None:
            self.tokenizer.pad_token_id = self.tokenizer.eos_token_id

        attn_impl = "flash_attention_2"
        try:
            import flash_attn  # noqa: F401
        except Exception:
            attn_impl = "sdpa"

        base = AutoModelForCausalLM.from_pretrained(
            base_model_path,
            torch_dtype=torch.bfloat16,
            attn_implementation=attn_impl,
            trust_remote_code=True,
        )
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        base.to(self.device)
        base.eval()

        if lora_specs:
            first_name, first_path = lora_specs[0]
            self.model = PeftModel.from_pretrained(base, first_path, adapter_name=first_name)
            self.adapter_names.add(first_name)
            for name, path in lora_specs[1:]:
                self.model.load_adapter(path, adapter_name=name)
                self.adapter_names.add(name)
            self.model.to(self.device)
            self.model.eval()
            self.is_peft = True
        else:
            self.model = base
            self.is_peft = False
        print(f"[server] Ready! Base={served_name}, Adapters={sorted(self.adapter_names)}", flush=True)

    def chat_completion(self, payload: dict) -> dict:
        req_model = str(payload.get("model") or self.served_name)
        messages = normalize_incoming_messages(payload.get("messages") or [])
        tools = payload.get("tools") or None
        max_new = int(payload.get("max_tokens") or payload.get("max_completion_tokens") or 4096)
        temperature = float(payload.get("temperature") or 0.0)

        eb = payload.get("extra_body") or {}
        ckw = payload.get("chat_template_kwargs") or eb.get("chat_template_kwargs") or {}
        enable_thinking = bool(ckw.get("enable_thinking", False))

        rendered = self.tokenizer.apply_chat_template(
            messages,
            tools=tools,
            tokenize=True,
            add_generation_prompt=True,
            enable_thinking=enable_thinking,
        )
        if isinstance(rendered, dict) or hasattr(rendered, "input_ids"):
            in_ids = list(rendered["input_ids"])
        else:
            in_ids = list(rendered)

        if len(in_ids) >= self.max_ctx - 64:
            in_ids = in_ids[-(self.max_ctx - 1024) :]
        max_new = max(64, min(max_new, self.max_ctx - len(in_ids)))

        input_tensor = torch.tensor([in_ids], dtype=torch.long, device=self.device)
        attn_mask = torch.ones_like(input_tensor)

        gen_kwargs: dict[str, Any] = {
            "input_ids": input_tensor,
            "attention_mask": attn_mask,
            "max_new_tokens": max_new,
            "pad_token_id": self.tokenizer.pad_token_id,
            "eos_token_id": self.tokenizer.eos_token_id,
            "use_cache": True,
        }
        if temperature > 1e-5:
            gen_kwargs.update(do_sample=True, temperature=temperature, top_p=float(payload.get("top_p") or 0.95))
        else:
            gen_kwargs.update(do_sample=False)

        with self.lock, torch.inference_mode():
            if self.is_peft:
                if req_model in self.adapter_names:
                    self.model.set_adapter(req_model)
                    out = self.model.generate(**gen_kwargs)
                else:
                    with self.model.disable_adapter():
                        out = self.model.generate(**gen_kwargs)
            else:
                out = self.model.generate(**gen_kwargs)

        gen_ids = out[0, input_tensor.size(1) :].tolist()
        raw_text = self.tokenizer.decode(gen_ids, skip_special_tokens=True)
        content, tool_calls = parse_qwen_tool_calls(raw_text, tools)

        finish_reason = "tool_calls" if tool_calls else ("length" if len(gen_ids) >= max_new else "stop")
        msg_obj: dict[str, Any] = {"role": "assistant", "content": content if not tool_calls else (content or None)}
        if tool_calls:
            msg_obj["tool_calls"] = tool_calls

        return {
            "id": f"chatcmpl-{uuid.uuid4().hex[:16]}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": req_model,
            "choices": [{"index": 0, "message": msg_obj, "finish_reason": finish_reason}],
            "usage": {
                "prompt_tokens": len(in_ids),
                "completion_tokens": len(gen_ids),
                "total_tokens": len(in_ids) + len(gen_ids),
            },
        }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", required=True, help="Path to base HuggingFace model")
    p.add_argument("--served-model-name", default="Qwen3.5-4B")
    p.add_argument("--lora", action="append", default=[], help="name=/path/to/adapter")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8015)
    p.add_argument("--max-model-len", type=int, default=65536)
    args = p.parse_args()

    lora_specs = []
    for spec in args.lora:
        name, path = spec.split("=", 1)
        lora_specs.append((name.strip(), str(Path(path.strip()).resolve())))

    engine = MultiLoRAEngine(args.model, args.served_model_name, lora_specs, args.max_model_len)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *a: Any) -> None:
            return

        def _send_json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path.startswith("/v1/models") or self.path == "/health":
                models = [{"id": engine.served_name, "object": "model"}] + [
                    {"id": name, "object": "model"} for name in sorted(engine.adapter_names)
                ]
                self._send_json(200, {"object": "list", "data": models})
            else:
                self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self.path.startswith("/v1/chat/completions"):
                self._send_json(404, {"error": "not found"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
                resp = engine.chat_completion(payload)
                self._send_json(200, resp)
            except Exception as exc:
                self._send_json(500, {"error": {"message": f"{type(exc).__name__}: {exc}"}})

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[server] Listening on http://{args.host}:{args.port}/v1", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
