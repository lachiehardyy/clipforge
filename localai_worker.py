"""Helper process for ClipForge's built-in AI. Runs with data/ai/venv's Python, never ClipForge's own.

  localai_worker.py download <repo>        download a model into $HF_HOME
  localai_worker.py serve [--one-model]    answer requests: one JSON object per line on stdin, one per line on stdout
      request:  {"kind": "text"|"vision", "repo": "...", "prompt": "...", "images": [paths], "max_tokens": 400, "temperature": 0.2}
      reply:    {"text": "..."} or {"error": "..."}
"""
import gc
import json
import sys


def download(repo):
    try:
        from huggingface_hub import snapshot_download
        snapshot_download(repo)
    except Exception as e:      # one clear last line for ClipForge to show
        print(f"\nCLIPFORGE_ERROR: {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"[:400], flush=True)
        sys.exit(1)


class Models:
    def __init__(self, one_model):
        self.one_model = one_model
        self.loaded = {}          # repo -> (repo, model, tokenizer_or_processor)

    def get(self, kind, repo):
        have = self.loaded.get(repo)
        if have:
            return have
        if self.one_model or len(self.loaded) >= 2:      # low memory: one model at a time; otherwise at most two
            self.loaded.clear()
            gc.collect()
            import mlx.core as mx
            mx.clear_cache()
        if kind == "text":
            from mlx_lm import load
            model, tok = load(repo)
        else:
            from mlx_vlm import load
            model, tok = load(repo)
        self.loaded[repo] = (repo, model, tok)
        return self.loaded[repo]

    def text(self, req):
        from mlx_lm import generate
        from mlx_lm.sample_utils import make_sampler
        _, model, tok = self.get("text", req["repo"])
        msgs = [{"role": "user", "content": req["prompt"]}]
        if getattr(tok, "chat_template", None):
            try:      # Qwen3 thinks out loud first unless told not to; other templates ignore the flag
                prompt = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False,
                                                 enable_thinking=not req.get("no_think"))
            except TypeError:
                prompt = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)
        else:
            prompt = req["prompt"]
        return generate(model, tok, prompt=prompt, max_tokens=int(req.get("max_tokens") or 400),
                        sampler=make_sampler(temp=float(req.get("temperature") or 0.0)))

    def vision(self, req):
        from mlx_vlm import apply_chat_template, generate
        _, model, proc = self.get("vision", req["repo"])
        images = req.get("images") or []
        prompt = apply_chat_template(proc, model.config, req["prompt"], num_images=len(images))
        r = generate(model, proc, prompt, image=images or None, max_tokens=int(req.get("max_tokens") or 400),
                     temperature=float(req.get("temperature") or 0.0), verbose=False)
        return r if isinstance(r, str) else getattr(r, "text", str(r))


def serve(one_model):
    import mlx.core  # noqa: F401  (fail here, before saying ready, if the engine is broken)
    models = Models(one_model)
    out = sys.stdout
    sys.stdout = sys.stderr           # libraries that print must not corrupt the replies
    out.write(json.dumps({"ready": True}) + "\n")
    out.flush()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            text = models.vision(req) if req.get("kind") == "vision" else models.text(req)
            reply = {"text": text}
        except Exception as e:
            reply = {"error": f"{type(e).__name__}: {e}"[:500]}
        out.write(json.dumps(reply) + "\n")
        out.flush()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "download":
        download(sys.argv[2])
    elif len(sys.argv) >= 2 and sys.argv[1] == "serve":
        serve("--one-model" in sys.argv)
    else:
        sys.exit(__doc__)
