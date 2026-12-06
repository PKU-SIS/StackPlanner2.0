"""Assistant-Turn-Masked Multi-Turn Tool-Calling LoRA Trainer for CLaSP (Qwen3.5-4B / 9B).

Trains role-specific LoRA adapters (`LoRA-Central`, `LoRA-Researcher`, `LoRA-Coder`, or
`LoRA-Specialist`) directly compatible with vLLM `--enable-lora`:
  - Uses exact prefix-diff tokenization over `tokenizer.apply_chat_template(..., tools=...,
    enable_thinking=False)` so ONLY assistant turns (tool calls + structured answers) contribute
    to cross-entropy loss (`labels != -100`), while all system prompts, user prompts, and raw
    document `ToolMessage` outputs are strictly masked (`-100`).
  - Uses bfloat16 + gradient checkpointing + AdamW cosine schedule on a single A800-80GB GPU.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path

import torch
import torch.nn.functional as F
from torch.utils.checkpoint import checkpoint as grad_ckpt
from peft import LoraConfig, TaskType, get_peft_model
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModelForCausalLM, AutoTokenizer, get_cosine_schedule_with_warmup


def normalize_sft_messages(messages: list[dict]) -> list[dict]:
    norm = []
    for m in messages:
        role = m.get("role", "user")
        content = "" if m.get("content") is None else str(m.get("content"))
        out: dict = {"role": role, "content": content}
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


def encode_assistant_masked_example(
    tokenizer,
    messages: list[dict],
    tools: list[dict] | None,
    max_seq_len: int,
) -> dict[str, torch.Tensor] | None:
    messages = normalize_sft_messages(messages)
    if not any(m.get("role") == "user" for m in messages):
        return None
    tools_arg = tools if tools else None
    try:
        full_ids = tokenizer.apply_chat_template(
            messages,
            tools=tools_arg,
            tokenize=True,
            add_generation_prompt=False,
            enable_thinking=False,
        )
    except Exception:
        return None
    if isinstance(full_ids, dict) or hasattr(full_ids, "input_ids"):
        full_ids = list(full_ids["input_ids"])
    else:
        full_ids = list(full_ids)

    labels = [-100] * len(full_ids)
    supervised_tokens = 0

    for idx, msg in enumerate(messages):
        if msg.get("role") != "assistant":
            continue
        if not any(m.get("role") == "user" for m in messages[:idx]):
            continue
        try:
            prefix_ids = tokenizer.apply_chat_template(
                messages[:idx],
                tools=tools_arg,
                tokenize=True,
                add_generation_prompt=True,
                enable_thinking=False,
            )
            upto_ids = tokenizer.apply_chat_template(
                messages[: idx + 1],
                tools=tools_arg,
                tokenize=True,
                add_generation_prompt=False,
                enable_thinking=False,
            )
        except Exception:
            continue
        if isinstance(prefix_ids, dict) or hasattr(prefix_ids, "input_ids"):
            prefix_ids = list(prefix_ids["input_ids"])
        else:
            prefix_ids = list(prefix_ids)
        if isinstance(upto_ids, dict) or hasattr(upto_ids, "input_ids"):
            upto_ids = list(upto_ids["input_ids"])
        else:
            upto_ids = list(upto_ids)

        start = len(prefix_ids)
        end = min(len(upto_ids), len(full_ids))
        if end > start:
            for pos in range(start, end):
                labels[pos] = full_ids[pos]
                supervised_tokens += 1

    if supervised_tokens == 0:
        return None

    if len(full_ids) > max_seq_len:
        full_ids = full_ids[:max_seq_len]
        labels = labels[:max_seq_len]
        if all(x == -100 for x in labels):
            return None

    return {
        "input_ids": torch.tensor(full_ids, dtype=torch.long),
        "labels": torch.tensor(labels, dtype=torch.long),
    }


class RoleSFTDataset(Dataset):
    def __init__(self, items: list[dict[str, torch.Tensor]]) -> None:
        self.items = items

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, idx: int) -> dict[str, torch.Tensor]:
        return self.items[idx]


def collate_single_or_pad(batch: list[dict[str, torch.Tensor]], pad_id: int) -> dict[str, torch.Tensor]:
    max_len = max(item["input_ids"].size(0) for item in batch)
    input_ids = torch.full((len(batch), max_len), pad_id, dtype=torch.long)
    attention_mask = torch.zeros((len(batch), max_len), dtype=torch.long)
    labels = torch.full((len(batch), max_len), -100, dtype=torch.long)
    for i, item in enumerate(batch):
        n = item["input_ids"].size(0)
        input_ids[i, :n] = item["input_ids"]
        attention_mask[i, :n] = 1
        labels[i, :n] = item["labels"]
    return {"input_ids": input_ids, "attention_mask": attention_mask, "labels": labels}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base-model", type=Path, required=True)
    p.add_argument("--train-jsonl", type=Path, nargs="+", required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--max-seq-len", type=int, default=28672)
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--lora-alpha", type=int, default=32)
    p.add_argument("--epochs", type=int, default=3)
    p.add_argument("--lr", type=float, default=1.5e-4)
    p.add_argument("--grad-accum", type=int, default=8)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    random.seed(args.seed)
    torch.manual_seed(args.seed)

    tokenizer = AutoTokenizer.from_pretrained(str(args.base_model), trust_remote_code=True)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token_id = tokenizer.eos_token_id

    raw_rows = []
    for path in args.train_jsonl:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                raw_rows.append(json.loads(line))
    random.shuffle(raw_rows)

    encoded: list[dict[str, torch.Tensor]] = []
    skipped = 0
    for row in raw_rows:
        ex = encode_assistant_masked_example(
            tokenizer,
            row["messages"],
            row.get("tools"),
            args.max_seq_len,
        )
        if ex is None:
            skipped += 1
        else:
            encoded.append(ex)

    if not encoded:
        raise RuntimeError("Zero valid training examples after tokenization!")

    sup_toks = sum(int((e["labels"] != -100).sum().item()) for e in encoded)
    tot_toks = sum(int(e["input_ids"].numel()) for e in encoded)
    print(
        f"[train] Loaded {len(encoded)} examples (skipped={skipped}), "
        f"total_tokens={tot_toks}, supervised_assistant_tokens={sup_toks} ({100.0*sup_toks/max(1,tot_toks):.1f}%)",
        flush=True,
    )

    attn_impl = "flash_attention_2"
    try:
        import flash_attn  # noqa: F401
    except Exception:
        attn_impl = "sdpa"

    model = AutoModelForCausalLM.from_pretrained(
        str(args.base_model),
        torch_dtype=torch.bfloat16,
        attn_implementation=attn_impl,
        trust_remote_code=True,
    )
    model.enable_input_require_grads()
    model.gradient_checkpointing_enable()
    model.config.use_cache = False

    lora_cfg = LoraConfig(
        task_type=TaskType.CAUSAL_LM,
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=0.05,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model.to(device)

    ds = RoleSFTDataset(encoded)
    loader = DataLoader(
        ds,
        batch_size=1,
        shuffle=True,
        collate_fn=lambda b: collate_single_or_pad(b, tokenizer.pad_token_id),
    )

    total_steps = math.ceil(len(loader) * args.epochs / args.grad_accum)
    warmup_steps = max(1, int(0.08 * total_steps))
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    scheduler = get_cosine_schedule_with_warmup(optimizer, warmup_steps, max(1, total_steps))

    model.train()
    step = 0
    log_history = []
    optimizer.zero_grad()

    for epoch in range(args.epochs):
        running_loss = 0.0
        micro_count = 0
        for idx, batch in enumerate(loader):
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            labels = batch["labels"].to(device)

            shift_labels = labels[0, 1:]
            valid_pos = (shift_labels != -100).nonzero(as_tuple=True)[0]
            if valid_pos.numel() == 0:
                continue
            target_ids = shift_labels[valid_pos]

            # Project lm_head ONLY at supervised assistant token positions & compute chunked CE
            out = model(
                input_ids=input_ids,
                attention_mask=attention_mask,
                logits_to_keep=valid_pos,
            )
            sup_logits = out.logits[0]  # [N_sup, vocab_size] in bfloat16

            def _chunk_ce(lg: torch.Tensor, tg: torch.Tensor) -> torch.Tensor:
                return F.cross_entropy(lg.float(), tg, reduction="sum")

            total_n = target_ids.numel()
            loss_sum = torch.zeros((), device=device, dtype=torch.float32)
            for c_start in range(0, total_n, 512):
                c_end = min(c_start + 512, total_n)
                loss_sum = loss_sum + grad_ckpt(
                    _chunk_ce,
                    sup_logits[c_start:c_end],
                    target_ids[c_start:c_end],
                    use_reentrant=False,
                )
            raw_loss = loss_sum / total_n
            loss = raw_loss / args.grad_accum
            loss.backward()
            running_loss += float(raw_loss.detach().cpu().item())
            micro_count += 1

            if (idx + 1) % args.grad_accum == 0 or (idx + 1) == len(loader):
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                optimizer.step()
                scheduler.step()
                optimizer.zero_grad()
                step += 1
                avg_loss = running_loss / max(1, micro_count)
                rec = {"epoch": epoch + 1, "step": step, "total_steps": total_steps, "loss": round(avg_loss, 4)}
                log_history.append(rec)
                print(json.dumps(rec), flush=True)
                running_loss = 0.0
                micro_count = 0

    args.output_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(args.output_dir))
    tokenizer.save_pretrained(str(args.output_dir))
    (args.output_dir / "train_summary.json").write_text(
        json.dumps(
            {
                "base_model": str(args.base_model),
                "examples": len(encoded),
                "skipped": skipped,
                "supervised_tokens": sup_toks,
                "total_tokens": tot_toks,
                "epochs": args.epochs,
                "lr": args.lr,
                "lora_r": args.lora_r,
                "final_loss": log_history[-1]["loss"] if log_history else None,
                "log_history": log_history,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"[train] Saved LoRA adapter to {args.output_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
