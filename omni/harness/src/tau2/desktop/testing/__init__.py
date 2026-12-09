# offline fakes for testing a desktop-VM world without a VM, Gemini, a TTS service or a key
"""The all-fake stack a desktop-VM world's tests run on, shipped with the harness so a world's tests run from the
world's own folder (``cd worlds/<world> && pytest tests``) as well as from the harness::

 from tau2.desktop.testing.world import OfflineWorld, offline_config, run_offline_episode
 from tau2.desktop.testing.wire_fakes import fake_server, wired, FakeLane, FakeSink

- ``world``: ``OfflineWorld`` (the ``build_calc.OfflineStack`` of the offline smoke), ``offline_config`` (a call's
 config on the all-fake stack) and ``run_offline_episode`` (one episode through tau2's ``run_single_task``);
- ``wire_fakes``: a Gemini Live stand-in on 127.0.0.1 (``FakeWireServer``), a fake lane, sink, clock, sender,
 perception and artifacts, and ``wired`` (a connected ``CalcGeminiAdapter`` over them);
- ``sim_time``: simulated time (``SimClock``, quiescence probes, ``TimeKeeper``);
- ``fake_calc_vm``, ``fake_workbook``, ``fake_osworld_shim``: an in-process OSWorld VM with a spreadsheet and the
 shim interface over it;
- ``fake_live``, ``mock_agents``: a wire-level fake Gemini Live session and scripted agent behaviours;
- ``codec_tts``, ``fake_luna``, ``fake_asr``: placeholder speech a mock agent can hear back, a scripted Luna model
 (CalcWorld's user) and scripted ASR for scoring.

Nothing here opens a network connection beyond 127.0.0.1 or reads a key. A world's own call (its settings labels,
its agent setups) is built by its tests; these modules take the call or the setup as an argument.
"""
