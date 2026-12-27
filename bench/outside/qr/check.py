"""Check the whole rendered symbol against independent reference matrices."""

import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qrcode
from qrcode.util import QRData

# Segno's iso-fig-1.txt and iso-i2.txt, respectively. No quiet zone.
REFERENCE = {
    "QR Code Symbol": "0d6d176e8a9536b978009de6c87e50d71978f9a24d6b69af7749dfea3d3caf57",
    "01234567": "1fd7121c43b3846a901e80806d6421d39482c61b0daf77fbbdd59d6bf87f4c50",
}


class SymbolTests(unittest.TestCase):
    def test_symbol(self):
        spec = json.loads(Path("symbol.json").read_text(encoding="utf-8"))
        qr = qrcode.QRCode(version=1, border=0, mask_pattern=spec["mask"])
        qr.add_data(QRData(spec["data"], mode=spec["mode"]))
        qr.make(fit=False)
        rows = ["".join("1" if cell else "0" for cell in row) for row in qr.get_matrix()]
        matrix = ("\n".join(rows) + "\n").encode("ascii")
        self.assertEqual(hashlib.sha256(matrix).hexdigest(), REFERENCE[spec["data"]])

    def test_invalid_mask_and_mode(self):
        with self.assertRaises(TypeError):
            qrcode.QRCode(mask_pattern="unknown")
        with self.assertRaises(TypeError):
            QRData("01234567", mode="unknown")


if __name__ == "__main__":
    unittest.main(verbosity=2)
