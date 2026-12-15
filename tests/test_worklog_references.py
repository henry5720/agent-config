"""工作整理／PMS skill 的本機 reference 必須可讀且 anchor 存在；不代替行為評估。"""
import re
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit


SKILLS = Path(__file__).resolve().parents[1] / "skills"
WORKFLOWS = (SKILLS / "daily-worklog", SKILLS / "pms-workflow")


def markdown_anchors(text):
    """檢查這兩支 skill 使用的 ATX 標題與 HTML anchor；忽略 fenced code。"""
    anchors = set()
    fence = None
    for line in text.splitlines():
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence is not None:
            continue
        anchors.update(re.findall(r'<(?:a|h[1-6])\b[^>]*\b(?:id|name)=[\"\x27]([^\"\x27]+)', line, re.I))
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if heading:
            title = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", heading.group(1))
            slug = re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
            candidate, suffix = slug, 0
            while candidate in anchors:
                suffix += 1
                candidate = f"{slug}-{suffix}"
            anchors.add(candidate)
    return anchors


def local_reference_error(document, target):
    url = urlsplit(target)
    if url.scheme or url.netloc:
        return None
    path = (document.parent / unquote(url.path)).resolve() if url.path else document
    if not path.is_file():
        return f"Missing reference: {path}"
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return f"Empty reference: {path}"
    if url.fragment and unquote(url.fragment) not in markdown_anchors(text):
        return f"Missing anchor: {path}#{unquote(url.fragment)}"
    return None


class WorklogReferencesTest(unittest.TestCase):
    def test_local_markdown_references_exist(self):
        checked = 0
        for workflow in WORKFLOWS:
            for document in workflow.rglob("*.md"):
                text = document.read_text(encoding="utf-8")
                for target in re.findall(r"\[[^\]]*\]\(([^\s)]+)\)", text):
                    url = urlsplit(target)
                    if url.scheme or url.netloc:
                        continue
                    with self.subTest(document=document.relative_to(SKILLS), target=target):
                        self.assertIsNone(local_reference_error(document, target))
                    checked += 1
        self.assertGreater(checked, 0, "No local references were checked")

    def test_missing_file_and_fragment_are_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            document = Path(directory) / "SKILL.md"
            document.write_text("# 連線\n", encoding="utf-8")
            reference = Path(directory) / "reference.md"
            reference.write_text("# 來源\n", encoding="utf-8")
            for target in ("missing.md", "reference.md#不存在", "#不存在"):
                with self.subTest(target=target):
                    self.assertIsNotNone(local_reference_error(document, target))
            for target in ("#連線", "#%E9%80%A3%E7%B7%9A", "reference.md#來源"):
                with self.subTest(target=target):
                    self.assertIsNone(local_reference_error(document, target))

    def test_heading_suffixes_explicit_anchors_and_code_fences(self):
        text = '# Same!\n# Same!\n<a id="manual"></a>\n```md\n# Hidden\n```\n'
        self.assertEqual(markdown_anchors(text), {"same", "same-1", "manual"})


if __name__ == "__main__":
    unittest.main()
