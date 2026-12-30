"""Build a small, made-up folder tree, and the .context folder that the dot-context plugin would keep for it."""
import hashlib
from pathlib import Path

DOCUMENTS = {
    "shops/maplewood/lease/Lease draft 2.docx": "# Lease for 12 Elm Street\n\nThe rent is 3,400 dollars a month.",
    "shops/maplewood/budget.xlsx": "## Sheet: Fit-out\n\n| 2 | Oven | 14200 |",
    "shops/pitch.pptx": "# Why Maplewood\n\nNo bakery within two miles",
    "suppliers/oven quote.pdf": "Oven quote from Bright Kitchens. Total 14,200 dollars.",
}


def build(root):
    text(root / "notes.txt", "Harbor Bakery opens a second shop in Maplewood in March 2027.\nLead: Priya Nair.\n")
    text(root / "shops/maplewood/permits/checklist.md", "# Permit checklist\n\n- Health permit: filed 2 Nov\n")
    text(root / "shops/maplewood/permits/.env", "TOKEN=abc")
    text(root / "shops/maplewood/permits/api_credentials.key", "s3cr3t-value")
    (root / "shops/maplewood/permits/front.jpg").write_bytes(b"\xff\xd8\xff\x00\x00fake")
    text(root / "suppliers/README.md", "Ask Tom before you change a supplier.\n")
    text(root / "suppliers/flour.csv", "mill,price_per_kg\nRiver Mill,0.92\nStone & Co,1.10\n")
    (root / "archive/2019").mkdir(parents=True)
    text(root / "node_modules/x/index.js", "module.exports = 1")
    for path in DOCUMENTS:
        text(root / path, f"stands for the document {path}")
    text(root / "suppliers/scan.pdf", "a scan, which has no copy")


def text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def copies(root, context=None):
    """Copies in the format of dot-context 0.1, whose own tests keep it from changing."""
    context = context or root / ".context"
    (context / ".dot-context").mkdir(parents=True, exist_ok=True)
    text(context / ".dot-context/cache.json", '{"seen": {}, "unreadable": {"suppliers/scan.pdf": "Not read."}}')
    for path, content in DOCUMENTS.items():
        digest = hashlib.sha256((root / path).read_bytes()).hexdigest()
        text(context / f"{path}.md", f"---\ntype: Document\ntitle: x\n---\n<!-- dot-context copy v=2 source={digest} body=0 -->\n"
                                     f"> Readable copy of `{Path(path).name}`.\n\n{content}\n")
