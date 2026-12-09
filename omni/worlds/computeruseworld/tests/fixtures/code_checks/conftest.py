# keep pytest out of the fixture projects (they are probe inputs, run only inside the stand-in)
collect_ignore_glob = ["proj_*", "world"]
