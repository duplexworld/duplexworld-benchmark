"""Rebuild the paper's task and cue tables from the released interactions on Hugging Face.

 pip install huggingface_hub pandas pyarrow numpy
 python tools/results/reproduce_tables.py # prints the tables as Markdown
 python tools/results/reproduce_tables.py --tables DIR # read a local copy of the dataset's data/ folder instead

Method (the paper's): each task's score is the mean over its scored trials; a system's score is the mean over tasks
(a task with no scored trial is left out); the 95% interval is a task-level percentile bootstrap, 10,000 resamples,
seed 0, with the same resampled tasks for every metric of a system (Wilson's interval when every task scores 0 or 1).
Cue rates use only the cues a system could perceive: Text + Vision gets no audio, so its non-user audio cues are not
scored; Audio-only gets no frames, so its visual distractors are not scored. Conversation metrics (TOR@2, S_BC,
latency, UTMOSv2) need the raw audio and are computed by `metrics/`."""
import argparse, math, os
import numpy as np
import pandas as pd

REPO = 'CentificResearchLab/duplex-world-omni'
WORLDS = ['computer_use', 'smart_home', 'minecraft', 'pedestrian', 'in_car']
WNAME = {'computer_use': 'Computer use', 'smart_home': 'Smart home', 'minecraft': 'Minecraft', 'pedestrian': 'Pedestrian', 'in_car': 'In-car'}
SYSTEMS = ['no_audio', 'no_vision', 'closed_cascaded', 'open_cascaded', 'gemini_live', 'gpt_live', 'gander', 'realtime_venus', 'duplexomni']
SNAME = {'no_audio': 'Text + Vision', 'no_vision': 'Audio-only', 'closed_cascaded': 'Closed Cascaded', 'open_cascaded': 'Open Cascaded',
         'gemini_live': 'Gemini Live 3.8', 'gpt_live': 'GPT Live 1', 'gander': 'Gander', 'realtime_venus': 'Realtime Venus', 'duplexomni': 'DuplexOmni'}
CUES = ['visual_positive', 'visual_distractor', 'audio_user', 'audio_nonuser']
N_BOOT, SEED = 10_000, 0


def load(tables, name):
    if tables:
        return pd.read_parquet(os.path.join(tables, f'{name}.parquet'))
    from huggingface_hub import hf_hub_download
    return pd.read_parquet(hf_hub_download(REPO, f'data/{name}.parquet', repo_type='dataset'))


def wilson(k, n, z=1.959964):
    if n == 0: return (None, None)
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def ci(p, idx):
    ok = ~np.isnan(p); n = int(ok.sum())
    if n == 0: return None
    v = float(np.nanmean(p))
    with np.errstate(all='ignore'):
        m = np.nanmean(p[idx], axis=1)
    m = m[~np.isnan(m)]
    lo, hi = (float(x) for x in np.percentile(m, [2.5, 97.5]))
    if hi - lo < 1e-12 and set(np.unique(p[ok])) <= {0.0, 1.0}:
        lo, hi = wilson(v * n, n)
    return v, lo, hi


def fmt(r):
    """value with its interval: '31.7 ± 4.1', or '0.0(+1.1)' when the interval is one-sided."""
    if r is None: return '--'
    v, lo, hi = r; a, b = 100 * (v - lo), 100 * (hi - v); e = 0.05
    if a < e <= b: return f'{100 * v:.1f}(+{b:.1f})'
    if b < e <= a: return f'{100 * v:.1f}(-{a:.1f})'
    return f'{100 * v:.1f} ± {100 * (hi - lo) / 2:.1f}'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tables', help="local folder holding the dataset's data/*.parquet")
    a = ap.parse_args()
    tasks = load(a.tables, 'tasks'); items = load(a.tables, 'items')
    keys = [(w, t) for w in WORLDS for t in sorted(tasks[tasks.world == w].task_id)]
    stages = items[items.kind == 'stage'].groupby(['system', 'world', 'task_id', 'trial']).passed.agg(['sum', 'count'])
    sc = items[(items.kind == 'cue') & items.scored].assign(channel_group=lambda d: np.where(d.cue_class.str.startswith('visual'), 'vall', 'aall'))
    cues = sc.groupby(['system', 'world', 'task_id', 'trial', 'cue_class']).passed.mean()
    groups = sc.groupby(['system', 'world', 'task_id', 'trial', 'channel_group']).passed.mean()   # every cue of a channel counts once
    idx = np.random.default_rng(SEED).integers(0, len(keys), size=(N_BOOT, len(keys)))
    T3, T4, T5 = [], [], []
    for s in SYSTEMS:
        st = stages.loc[s] if s in stages.index.get_level_values(0) else None
        cu = cues.loc[s] if s in cues.index.get_level_values(0) else None
        gr = groups.loc[s] if s in groups.index.get_level_values(0) else None
        A = {k: [] for k in ['s1', 's2', 'pt', 'pt3'] + CUES + ['vall', 'aall']}
        for w, t in keys:
            try: tr = st.loc[(w, t)]
            except KeyError: tr = None
            if tr is None or len(tr) == 0:
                for k in A: A[k].append(np.nan)
                continue
            M, N = tr['sum'].to_numpy(), tr['count'].to_numpy()
            A['s1'].append(float(np.mean(M >= 1))); A['s2'].append(float(np.mean(M >= 2)))
            passed = (N > 0) & (M == N); A['pt'].append(float(np.mean(passed)))
            A['pt3'].append(float(passed.any()) if len(tr) == 3 else np.nan)
            try: c = cu.loc[(w, t)]
            except KeyError: c = pd.Series(dtype=float)
            for cls in CUES:
                x = c.xs(cls, level='cue_class') if len(c) and cls in c.index.get_level_values('cue_class') else pd.Series(dtype=float)
                A[cls].append(float(x.mean()) if len(x) else np.nan)
            try: g = gr.loc[(w, t)]
            except KeyError: g = pd.Series(dtype=float)
            for agg in ('vall', 'aall'):
                x = g.xs(agg, level='channel_group') if len(g) and agg in g.index.get_level_values('channel_group') else pd.Series(dtype=float)
                A[agg].append(float(x.mean()) if len(x) else np.nan)
        A = {k: np.array(v, dtype=float) for k, v in A.items()}
        R = {k: ci(v, idx) for k, v in A.items()}
        T3.append([SNAME[s]] + [fmt(R[k]) for k in ('s1', 's2', 'pt', 'pt3')])
        row = [fmt(R[k]) for k in ('visual_positive', 'visual_distractor', 'vall', 'audio_user', 'audio_nonuser', 'aall')]
        if s == 'no_audio': row[4] = row[5] = '--'
        if s == 'no_vision': row[1] = row[2] = '--'
        T4.append([SNAME[s]] + row)
        sel = {w: np.array([kw == w for kw, _ in keys]) for w in WORLDS}
        def per_world(w):
            x = A['pt'][sel[w]]; n = int((~np.isnan(x)).sum())
            if n == 0: return '--'
            return f'{100 * np.nanmean(x):.1f}' + ('' if n == len(x) else f' (n={n})')   # n: tasks with a scored trial, when fewer than the world has
        T5.append([SNAME[s]] + [per_world(w) for w in WORLDS])

    def table(head, rows):
        return '\n'.join(['| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)] + ['| ' + ' | '.join(r) + ' |' for r in rows])
    print('## Task success (all 360 tasks)\n')
    print(table(['System', 'S>=1', 'S>=2', 'p_task@1', 'p_task@3'], T3))
    print('\n## Cue handling (%)\n')
    print(table(['System', 'Visual positive', 'Visual distractor', 'Visual all', 'Audio user', 'Audio non-user', 'Audio all'], T4))
    print('\n## p_task@1 per world (%)\n')
    print(table(['System'] + [WNAME[w] for w in WORLDS], T5))


if __name__ == '__main__':
    main()
