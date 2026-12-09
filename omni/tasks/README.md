# The DuplexWorld-Omni task set

The benchmark is these **360 tasks**. Each line of a world's file is a task id; the task itself is one YAML file in that
world's scenario folder. The task files and their data are not in the git repository: `python scripts/fetch_tasks.py`
(from `omni/`) downloads them from the Hugging Face dataset's `benchmark/` folder and puts them in place.

| World | File | Tasks | Task files |
|---|---|---|---|
| Computer use | [`computer_use.txt`](computer_use.txt) | 134 | `worlds/computeruseworld/config/scenarios/<id>.yaml` |
| Smart home | [`smart_home.txt`](smart_home.txt) | 68 | `worlds/homeworld/config/scenarios/<id>.yaml` |
| Minecraft | [`minecraft.txt`](minecraft.txt) | 68 | `worlds/minecraftworld/config/scenarios/<id>.yaml` |
| Pedestrian | [`pedestrian.txt`](pedestrian.txt) | 45 | `worlds/pedestrianworld/config/scenarios/<id>.yaml` |
| In-car assistance | [`in_car.txt`](in_car.txt) | 45 | `worlds/drivingworld/config/scenarios/<id>.yaml` |

Every task has three **stages** (three linked requests the user makes in turn) and three **cues** (things that happen
during the call that the assistant should act on or leave alone). Task ids carry the level: `e` easy, `m` medium,
`h` hard (for example `calc_e3`, `home_e01_cold_morning`, `dr-e14`).

The Computer use world's scenario folder also holds `port_sheets_task1.yaml`. It is not a benchmark task: the harness
uses it as the base task that every Computer use task is built on, so it must stay in place.
