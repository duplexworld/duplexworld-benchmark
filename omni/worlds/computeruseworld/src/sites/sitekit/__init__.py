# sitekit, the shared stdlib helpers for ComputerUseWorld's local sites (owner the owner; see../README.md)
"""sitekit: what every local site needs and nothing more, standard library only (python3.10 in the VM).

Plain words: each fake company's website is a small Python program; this package holds the parts they share, so
each site file can be about its own pages: the request loop, sign-in, the database built from the seed, the
checker's read-out door (/__state), HTML helpers, a PDF writer and SVG charts.
"""
VERSION = "sitekit-1"
