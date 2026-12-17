"""只核 hosted Windows build 的固定 lock、source 與 codec features；不安裝或執行工具。"""
import json
from pathlib import Path
import sys
import tomllib

root = Path(__file__).resolve().parent
provenance = json.loads((root / "provenance.json").read_text(encoding="utf-8"))
lock = tomllib.loads((root / "Cargo.lock").read_text(encoding="utf-8"))
expected = {p["name"]: p for p in provenance["packages"]}
actual = {p["name"]: p for p in lock["package"] if p["name"] != "cua-rust-probe"}
if actual != expected:
    raise SystemExit("Rust proof lock differs from pinned upstream packages")
metadata = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
packages = {p["name"]: p for p in metadata["packages"] if p["name"] != "cua-rust-probe"}
if len(packages) != len(expected) or set(packages) != set(expected):
    raise SystemExit("Rust proof dependency inventory differs")
for name, package in packages.items():
    if package["version"] != expected[name]["version"] or package["source"] != expected[name]["source"]:
        raise SystemExit("Rust proof dependency source/version differs")
codec = packages["serde_json"]
node = next(n for n in metadata["resolve"]["nodes"] if n["id"] == codec["id"])
if sorted(node["features"]) != provenance["serde_json_features"]:
    raise SystemExit("Rust proof serde_json features differ")
print("CUA_RUST_LOCK_AND_FEATURES_VERIFIED=1")
