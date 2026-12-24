"""README is also the PyPI page, so it can't embed files: check its samples by hand."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "examples" / "docs" / "quickstart"


def test_readme_python_samples_are_tested_quickstart_code():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)```", readme, flags=re.DOTALL)
    tested = "\n".join(path.read_text(encoding="utf-8") for path in sorted(SAMPLES.glob("*.py")))
    assert blocks
    for block in blocks:
        assert block.strip() in tested, f"README sample is not in {SAMPLES}:\n{block}"


def test_readme_links_and_images_are_absolute():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)]+)\)", readme) + re.findall(r'src="([^"]+)"', readme)
    relative = [target for target in targets if not target.startswith("https://")]
    assert relative == []
