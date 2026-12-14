<div align="center">
  <img src="https://duplexworld.github.io/img/hero.webp" alt="DuplexWorld: travel, healthcare, insurance, banking, logistics and navigation under one glass dome" width="420">
</div>

## DuplexWorld: Live Benchmarks for Full-Duplex Agents

[![License](https://img.shields.io/badge/MIT-4C9A2A?style=for-the-badge&logo=opensourceinitiative&logoColor=white)](LICENSE)

<div align="center">

**Benchmarks for assistants that listen, talk, watch and act at the same time, on live calls.**

</div>

This repository holds the code for **DuplexWorld**, a family of live benchmarks for full-duplex agents. Each benchmark
lives in its own folder with its own guide.

| Benchmark | Folder | What it tests | Guide |
|---|---|---|---|
| **DuplexWorld-Omni** | [`omni/`](omni/) | full-duplex **audio-visual** assistants that watch, listen, talk and use tools at once, on live calls in five simulated worlds | [`omni/README.md`](omni/README.md) |
| **DuplexWorld-Enterprise** | `enterprise/` | coming soon | |

The first benchmark of the family, **DuplexWorld** (full-duplex voice agents across a day of everyday calls), has its own [project page](https://duplexworld.github.io/) and paper ([arXiv 2608.10716](https://arxiv.org/abs/2608.10716)).

## DuplexWorld-Omni

<div align="center">
  <img src="omni/assets/duplexworld_omni.webp" alt="DuplexWorld-Omni: computer use, smart home, pedestrian, Minecraft and in-car worlds" width="320">
</div>

<div align="center">

[![Project Page](https://img.shields.io/badge/Project_Page-6A4CB8?style=for-the-badge&logo=data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZD0iTTQgMTZ2LTRhOCA4IDAgMCAxIDE2IDB2NCIgZmlsbD0ibm9uZSIgc3Ryb2tlPSIjZmZmIiBzdHJva2Utd2lkdGg9IjIuNCIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIi8%2BPHJlY3QgeD0iMS42IiB5PSIxMy42IiB3aWR0aD0iNS4yIiBoZWlnaHQ9IjguNCIgcng9IjIuNiIgZmlsbD0iI2ZmZiIvPjxyZWN0IHg9IjE3LjIiIHk9IjEzLjYiIHdpZHRoPSI1LjIiIGhlaWdodD0iOC40IiByeD0iMi42IiBmaWxsPSIjZmZmIi8%2BPC9zdmc%2B)](https://duplexworld.github.io/omni/) [![Dataset](https://img.shields.io/badge/HF_Dataset-FFD21E?style=for-the-badge&logo=huggingface&logoColor=black)](https://huggingface.co/datasets/CentificResearchLab/duplex-world-omni) [![arXiv](https://img.shields.io/badge/arXiv-2612.14354-B31B1B?style=for-the-badge&logo=arxiv&logoColor=white)](https://arxiv.org/abs/2612.14354) [![Omni code](https://img.shields.io/badge/Omni-code_and_guide-24292F?style=for-the-badge&logo=github&logoColor=white)](omni/README.md)

🎬 [Watch example interactions on the project page](https://duplexworld.github.io/omni/) · 🤗 [Browse every recorded interaction on Hugging Face](https://huggingface.co/datasets/CentificResearchLab/duplex-world-omni)

</div>

DuplexWorld-Omni tests voice assistants the way people use them: live, full-duplex calls where the assistant must
watch, listen, talk and use tools at the same time. A simulated user calls the assistant and asks for three linked
things in a row. Along the way, things happen that the assistant should notice (or ignore): something on screen, a
message, a sound, a change of mind.

**In one line:** 360 three-stage tasks across five simulated worlds, each played as a live call and scored from what the world actually records.

| World | What the assistant does | Final tasks |
|---|---|---|
| 💻 **Computer use** | works a real Ubuntu desktop (office, coding and media apps) while the user shares the screen | 134 |
| 🏠 **Smart home** | runs a 3D home's devices while seeing through the user's smart glasses | 68 |
| ⛏️ **Minecraft** | helps a player build inside a live game | 68 |
| 🚶 **Pedestrian** | guides the user on foot through a 3D Midtown Manhattan | 45 |
| 🚗 **In-car assistance** | helps a driver through San Francisco streets from the dashcam and the car screen | 45 |

### Where to start

- **Run the benchmark:** [`omni/README.md`](omni/README.md) explains every world, the shared harness, the baselines and how scoring works; [`omni/SETUP.md`](omni/SETUP.md) sets up a fresh machine step by step.
- **The task set:** [`omni/tasks/`](omni/tasks/) lists the 360 tasks. The task files and their data live on [Hugging Face](https://huggingface.co/datasets/CentificResearchLab/duplex-world-omni) to keep this repository small: run `python omni/scripts/fetch_tasks.py` once after cloning.
- **Explore results without running anything:** the [Hugging Face dataset](https://huggingface.co/datasets/CentificResearchLab/duplex-world-omni) has all 9,666 recorded interactions (transcripts, tool calls, verdicts, audio and video frames) as ready-to-load tables.

> **Research code.** This is the code as it was run for the paper. Live runs need API keys, and the open-model
> baselines need a large GPU; each world's guide says what it needs. Start with the offline tests, which need
> neither.

## Citation

```bibtex
@misc{bhosale2026duplexworldomni,
  title  = {DuplexWorld-Omni: Live Benchmarking of Full-Duplex Audio-Visual Agents on Everyday Tasks},
  author = {Bhosale, Aryan Vijay and Jayakumar, Kaousheik and Rajgarhia, Harshit and Pothanapalli, Akhil and
            Duraiswami, Ramani and Mukherji, Abhishek and Manocha, Dinesh},
  year          = {2026},
  eprint        = {2612.14354},
  archivePrefix = {arXiv},
  primaryClass  = {cs.CV},
  url           = {https://arxiv.org/abs/2612.14354},
  note          = {Project page: https://duplexworld.github.io/omni/}
}
```

## License

The code in this repository is released under the [MIT License](LICENSE). Some parts come from other projects and keep
their own licenses (for example the harness, a fork of tau2-bench, and OSWorld's VM layer), and the worlds include
media, map data and 3D assets under their own terms. [`omni/THIRD_PARTY_NOTICES.md`](omni/THIRD_PARTY_NOTICES.md)
lists every one of them. Models, datasets and tools you download when running the benchmark keep their own licenses;
check the license of each artifact you use.
