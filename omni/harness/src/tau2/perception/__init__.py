# world-agnostic perception helpers (X9: model-directed inspection of archived frames, off by default)
"""World-agnostic perception helpers.

``tau2.perception.inspect``: a lossless archive of the frames sent to the agent and an ``inspect`` handler that
returns exact, enlarged crops of them (VISTA-style model-directed inspection, ``docs/INSPECT_TOOL.md``). Nothing
here is wired into any world's tool list; ``InspectSettings.enabled`` is False by default.
"""
