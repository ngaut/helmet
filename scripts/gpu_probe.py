"""Read-only probe: how busy the GPU is while Splash generates, and whether more parallel work
gets more tokens out of it (if it does, a single answer is limited by memory bandwidth, not by
GPU cores).

GPU busy % comes from `ioreg` (IOAccelerator "Device Utilization %"), which needs no sudo.
Nothing is saved except the printed report.
"""
import json
import re
import statistics
import subprocess
import sys
import threading
import time
import urllib.request

URL = "http://127.0.0.1:8000"
PROMPTS = [
    "Explain in about 200 words how a bicycle gear system works.",
    "Explain in about 200 words why the sky is blue.",
    "Explain in about 200 words how a refrigerator keeps food cold.",
    "Explain in about 200 words how noise-cancelling headphones work.",
]


def gpu_busy():
    out = subprocess.run(["ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"],
                         capture_output=True, text=True).stdout
    m = re.search(r'"Device Utilization %"=(\d+)', out)
    return int(m.group(1)) if m else None


class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.samples = []  # (time, busy%)
        self.stop = False

    def run(self):
        while not self.stop:
            v = gpu_busy()
            if v is not None:
                self.samples.append((time.monotonic(), v))
            time.sleep(0.1)

    def between(self, t0, t1):
        return [v for t, v in self.samples if t0 <= t <= t1]


def model_id():
    with urllib.request.urlopen(URL + "/v1/models", timeout=5) as r:
        return json.load(r)["data"][0]["id"]


def ask(model, prompt, out, i):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 700,
        "temperature": 0.7,
        "reasoning_effort": "none",
    }).encode()
    req = urllib.request.Request(URL + "/v1/chat/completions", body,
                                 {"Content-Type": "application/json"})
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=300) as r:
        data = json.load(r)
    out[i] = {"wall_s": time.monotonic() - t0,
              "tokens": data.get("usage", {}).get("completion_tokens", 0),
              "timings": data.get("timings", {})}


def phase(name, model, prompts, sampler):
    out = [None] * len(prompts)
    threads = [threading.Thread(target=ask, args=(model, p, out, i)) for i, p in enumerate(prompts)]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    t1 = time.monotonic()
    busy = sampler.between(t0, t1)
    tokens = sum(o["tokens"] for o in out)
    print(f"\n== {name}: {len(prompts)} request(s) at once")
    for i, o in enumerate(out):
        tm = o["timings"]
        extra = ""
        if tm:
            keys = ("predicted_per_second", "draft_n", "draft_n_accepted", "prompt_n", "predicted_n")
            extra = "  " + ", ".join(f"{k}={tm[k]:.1f}" if isinstance(tm.get(k), float) else f"{k}={tm.get(k)}"
                                     for k in keys if k in tm)
        print(f"  request {i + 1}: {o['tokens']} tokens in {o['wall_s']:.2f} s "
              f"= {o['tokens'] / o['wall_s']:.1f} tok/s{extra}")
    print(f"  total: {tokens} tokens in {t1 - t0:.2f} s = {tokens / (t1 - t0):.1f} tok/s")
    if busy:
        print(f"  GPU busy: median {statistics.median(busy)}%, max {max(busy)}%, {len(busy)} samples")
    return tokens / (t1 - t0)


def main():
    sampler = Sampler()
    sampler.start()
    time.sleep(2)
    idle = [v for _, v in sampler.samples]
    print("== idle GPU busy:", f"median {statistics.median(idle)}%" if idle else "no reading from ioreg")
    model = model_id()
    print("model:", model)
    phase("warm-up", model, PROMPTS[:1], sampler)
    one = phase("one answer", model, PROMPTS[1:2], sampler)
    four = phase("four answers in parallel", model, PROMPTS, sampler)
    print(f"\n== parallel gain: {four / one:.2f}x the tokens per second of a single answer")
    sampler.stop = True


if __name__ == "__main__":
    sys.exit(main())
