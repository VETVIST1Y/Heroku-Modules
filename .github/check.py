"""Check modules and README links without importing userbot code."""
from pathlib import Path
import re
import sys

files = sorted(Path(".").glob("*.py"))
errors = []
if not files:
    errors.append("No Python modules found")
for path in files:
    try:
        compile(path.read_bytes(), str(path), "exec")
    except (SyntaxError, ValueError) as error:
        errors.append(f"{path}: {error}")
for doc in Path(".").glob("README*.md"):
    for link in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
        target = link.split("#")[0]
        if target and "://" not in target and not Path(target).is_file():
            errors.append(f"{doc}: missing {target}")
print(f"Checked {len(files)} Python files")
if errors:
    sys.exit("\n".join(errors))
