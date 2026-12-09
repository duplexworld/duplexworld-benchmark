# the fixture's predictor: writes file,pred,confidence,needs_review
import csv, sys
rows = [("a.png", "3", 0.99), ("b.png", "7", 0.62), ("c.png", "1", 0.95), ("d.png", "8", 0.97)]
with open(sys.argv[1], "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["file", "pred", "confidence", "needs_review"])
    for name, p, c in rows:
        w.writerow([name, p, c, "true" if c < 0.8 else "false"])
