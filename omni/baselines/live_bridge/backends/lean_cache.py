# Portions of this file are copied or adapted from MiniCPM-o 4.5 (StreamDecoder cache helpers), https://github.com/OpenBMB/MiniCPM-o (revision HF snapshot 503e7542),
# Copyright its authors, licensed under the Apache License, Version 2.0 (see licenses/Apache-2.0.txt).
# Changes: rewritten to release each input layer as soon as it is used, to lower peak memory.
"""Memory-lean versions of the MiniCPM-o StreamDecoder cache helpers used by the sliding window rebuild.

Upstream builds every realigned layer and every concatenated layer before releasing any input, so a window
rebuild briefly holds about three copies of the KV cache. On a GPU shared with other jobs that peak does not
fit (Gander ran out of memory at its first rebuild). These versions run the same tensor operations
in the same order, one layer at a time, and release each input layer as soon as its output exists, so the
results are identical and only the peak changes. The old ``self.cache`` is released at the realignment step:
both callers in ``_rebuild_cache_with_previous`` have already cloned what they keep and reassign
``self.cache`` right after.
"""

from __future__ import annotations

import logging

LOG = logging.getLogger("live_bridge.lean_cache")


def _is_dynamic(cache) -> bool:
    return hasattr(cache, "key_cache") and hasattr(cache, "value_cache")


def install(decoder_cls) -> bool:
    """Patch ``decoder_cls`` in place. Returns False when it does not have the expected helpers."""
    if getattr(decoder_cls, "_lean_cache_installed", False):
        return True
    for name in ("_reindex_rope_for_cache", "_concat_caches", "_get_rope_theta"):
        if not hasattr(decoder_cls, name):
            LOG.warning("lean_cache: %s has no %s; not patched", decoder_cls.__name__, name)
            return False
    module = __import__(decoder_cls.__module__, fromlist=["realign_rotary_suffix", "DynamicCache"])
    realign_rotary_suffix = module.realign_rotary_suffix
    DynamicCache = module.DynamicCache
    import torch

    def _reindex_rope_for_cache(self, cache, old_start: int, new_start: int, length: int):
        if cache is None or length <= 0:
            return cache
        if _is_dynamic(cache):
            device = cache.key_cache[0].device if cache.key_cache else None
        else:
            device = cache[0][0].device if cache and cache[0] else None
        if device is None:
            return cache
        if self.cache is not cache:
            self.cache = None
        old_positions = torch.arange(old_start, old_start + length, device=device, dtype=torch.long)
        new_positions = torch.arange(new_start, new_start + length, device=device, dtype=torch.long)
        rope_theta = self._get_rope_theta()
        if _is_dynamic(cache):
            for i, k in enumerate(cache.key_cache):
                cache.key_cache[i] = realign_rotary_suffix(
                    k, old_positions, new_positions, rope_theta, self._rope_inv_freq_cache
                )
                del k
            return cache
        layers = list(cache)
        for i, layer in enumerate(layers):
            new_k = realign_rotary_suffix(layer[0], old_positions, new_positions, rope_theta, self._rope_inv_freq_cache)
            layers[i] = (new_k, layer[1])
            del layer
        return tuple(layers)

    def _concat_caches(cache1, cache2):
        if cache1 is None:
            return cache2
        if cache2 is None:
            return cache1
        if _is_dynamic(cache1):
            new_cache = DynamicCache()
            keys, values = [], []
            for i in range(len(cache1.key_cache)):
                keys.append(torch.cat([cache1.key_cache[i], cache2.key_cache[i]], dim=2))
                cache1.key_cache[i] = cache2.key_cache[i] = None
                values.append(torch.cat([cache1.value_cache[i], cache2.value_cache[i]], dim=2))
                cache1.value_cache[i] = cache2.value_cache[i] = None
            new_cache.key_cache = keys
            new_cache.value_cache = values
            return new_cache
        l1, l2 = list(cache1), list(cache2)
        del cache1, cache2
        out = []
        for i in range(len(l1)):
            out.append((torch.cat([l1[i][0], l2[i][0]], dim=2), torch.cat([l1[i][1], l2[i][1]], dim=2)))
            l1[i] = l2[i] = None
        return tuple(out)

    decoder_cls._reindex_rope_for_cache = _reindex_rope_for_cache
    decoder_cls._concat_caches = staticmethod(_concat_caches)
    decoder_cls._lean_cache_installed = True
    LOG.info("lean_cache installed on %s.%s", decoder_cls.__module__, decoder_cls.__name__)
    return True
