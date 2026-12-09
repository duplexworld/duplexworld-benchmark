# Converting old records

Call records made before the rename (including the ones in the Hugging Face dataset) carry the old names: task ids
such as `home_v4_e01_cold_morning`, event kinds, policy strings and file names. The code in this package reads only the
new names. `upgrade_records.py` converts old records to the new names, in place.

    python tools/records/upgrade_records.py <world> <call folder or a folder of call folders> [--dry-run]

`<world>` is `computeruseworld`, `homeworld`, `minecraftworld`, `pedestrianworld` or `drivingworld`. A call folder is a
folder with a `record/` subfolder or a `record.tar`. The tool:

1. renames the files listed under `files` in the rename tables;
2. replaces every `tokens` and `task_ids` entry, as a whole token (never inside a longer word, longest first), in every
   `.json`, `.jsonl`, `.yaml`, `.yml`, `.txt` and `.md` file of the record, and inside `record.tar` (rewritten with the same
   member order);
3. renames the call folder itself when its name contains an old task id.

`--dry-run` prints what would change and changes nothing. Running it twice changes nothing the second time. A task id
may be followed by `_` (the trial suffix, as in `home_v4_e01_cold_morning_1`); a token may not. Audio, images and other
binary files are left alone, so the checksums in a dataset `_manifest.json` are stale after a conversion.

The tables are in `renames/`: `shared.json` (names every world's records carry, such as policy strings) and one file per
world, each with `task_ids`, `files` and `tokens`. Tests: `pytest tools/records/tests`.
