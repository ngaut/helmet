"""Generates every line with Qwen3-TTS-12Hz-0.6B-CustomVoice (the helmet's own speech model)."""
import json, time, torch, soundfile as sf
from qwen_tts import Qwen3TTSModel
torch.set_num_threads(2)
torch.manual_seed(1)
m = Qwen3TTSModel.from_pretrained("Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", device_map="cpu", dtype=torch.float32)
for line in json.load(open("lines.json")):
    t = time.time()
    wavs, sr = m.generate_custom_voice(text=line["text"], speaker=line["speaker"], language=line["lang"])
    sf.write(f"audio/{line['id']}.wav", wavs[0], sr)
    print(line["id"], round(len(wavs[0]) / sr, 2), "s audio in", round(time.time() - t, 1), "s", flush=True)
