# Privacy: Pi-hole and a local LLM

Two things that keep data at home:

- [pihole/](pihole): network-wide ad and tracker blocking on the same Pi as the hub, plus keeping smart plugs and the wall frame off the internet entirely.
- [local-llm/](local-llm): a coding model running on your own GPU, so anything sensitive never leaves your PC.

## Pi-hole

### What it does

- Blocks ads and trackers for every device on the network, including the TV and phone apps.
- Puts the smart plugs and bulbs in an `iot-offline` group that gets no DNS answers (except time servers), so they only work locally through the Pi hub. They can't phone home.
- Puts the wall frame in a group where every lookup is blocked.

### What you need

- A Raspberry Pi (it runs fine next to the [Pi hub](../pi-hub) on a **Pi Zero 2 W**).
- A router where you can set the DNS server handed out by DHCP and reserve IPs.

### Setup

1. Install Pi-hole v6: `curl -sSL https://install.pi-hole.net | bash`. Pick your interface and upstream DNS.
2. Settings I changed from the defaults:
   ```bash
   sudo pihole-FTL --config dns.rateLimit.count 2000    # an iPhone hits the default 1000 in bursts and gets refused
   sudo pihole-FTL --config database.maxDBdays 7        # keeps the database small on an SD card
   ```
3. Add the blocklists from `pihole/adlists.txt` and the allow/deny rules from `pihole/domains.tsv` (web UI, or `pihole allow` / `pihole deny`). Then `pihole reloadlists`.
4. Make the groups in `pihole/groups-clients.md` and move your plugs and frame into them.
5. Apply the SD card friendly settings in `pihole/system.md` (logs in RAM, capped journal).
6. Optional: update Pi-hole core, web and FTL weekly with the timer in `pihole/`:
   ```bash
   sudo cp pihole/pihole-update.service pihole/pihole-update.timer /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now pihole-update.timer
   ```
7. In your router, set the DHCP DNS server to the Pi's IP.

`pihole/ftl-config.txt` is my full FTL config (credentials removed) if you want to compare.

Notes:
- If you have an LG TV, keep `us.nextlgsdp.com` allowed. Blocking it breaks the LG store, sign in and the clock on webOS 10.
- After changing rules, some devices cache DNS for a while. Unplugging them for 30 seconds clears it.
- A Teleporter export works as a backup, but it has your password hash in it. Keep it out of git.

## Local LLM

### What it does

Runs a coding model on your own GPU with [llama.cpp](https://github.com/ggml-org/llama.cpp), served on `127.0.0.1:8081` as an OpenAI-compatible API, and hooks it up to [OpenCode](https://opencode.ai). I use it for anything with secrets or personal data, and Claude for the rest. The model loads on the first request and unloads after 10 idle minutes, so it doesn't hold the GPU when you're not using it.

### What you need

- An NVIDIA GPU with 8 GB or more. Tested on an **RTX 3070 (8 GB)** with 32 GB of system RAM.
- A mixture-of-experts model in GGUF format. I use a Qwen 35B-A3B distill at about 3.4 bits per weight (about 15 GB). With all the expert weights kept in system RAM it only uses about 3.6 GB of VRAM, reads prompts at about 570 tokens/s and writes code at about 30 tokens/s.

### What I tried and did not switch to

- **A reasoning-compressed finetune** (Swift-Qwen4-35B-A3B, same size and quant). On five checked prompts it matched the base model 5/5, used about 24% fewer output tokens for the same answers (1086 vs 1433), and ran at the same speed per token (45.4 vs 47.2 tokens/s on identical flags). Fewer tokens helps on long reasoning chains, but it is not worth swapping a working model for, and the base model here is uncensored.

### Setup

1. Download a llama.cpp CUDA release from [its GitHub releases](https://github.com/ggml-org/llama.cpp/releases), plus the matching cudart pack, and unpack both under `~/.local/opt/llama.cpp/<build>/`.
2. Put your model in `~/.local/share/llm/` and set its path in `local-llm/llama-models.ini` (full path, llama.cpp doesn't expand `~`).
3. Edit the build number in `local-llm/llama-server.service`, then:
   ```bash
   cp local-llm/llama-server.service ~/.config/systemd/user/
   systemctl --user daemon-reload && systemctl --user enable --now llama-server
   ```
4. OpenCode: copy `local-llm/opencode.json` to `~/.config/opencode/opencode.json`. Sharing is turned off in it.
5. Optional: `local-llm/ollama-override.conf` has the Ollama settings I used before switching, if you'd rather use Ollama.

The comments in `llama-models.ini` explain each setting and what I measured. The short version: keep the experts on the CPU (`n-cpu-moe`), use n-gram drafting (about 2x faster on file edits for free), and don't bother with a separate draft model on 8 GB.

If it fails with `out of memory` in `journalctl --user -u llama-server`, something else is using VRAM (browsers can take up to 1 GB). Lower the context or batch size.

## Using Claude Code

- "Set up Pi-hole on my Pi with the lists and groups from privacy/pihole, and put my two Kasa plugs in iot-offline."
- "Something on my network broke after adding the blocklists. Help me find what Pi-hole is blocking."
- "I have a 12 GB RTX 4070. Pick a model and llama.cpp settings for it, based on llama-models.ini."
- "Hook my local model into Claude Code so it handles files with secrets in them."
