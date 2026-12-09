# the example world's runner, for tests/test_worlds
def run(world, scenario, settings, *, live=False, name=None, **options):
    """The entry contract (README, "How a call is built"): ``live`` False is the offline call; nothing is billed here."""
    return {"world": world.name, "scenario": scenario, "zoom": settings["zoom"]}
