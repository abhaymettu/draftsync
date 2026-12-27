from pathlib import Path

expected = "total 42"
receipt = Path("receipt.txt").read_text().strip()
if receipt != expected:
    raise SystemExit(f"expected {expected!r}, got {receipt!r}")
print(receipt)
