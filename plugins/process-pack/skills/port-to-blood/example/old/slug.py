import re, sys

words = re.sub(r"[^a-z0-9]+", "-", sys.argv[1].lower()).strip("-")
print(words[:20], end="")
