"""Formula rendering must preserve the input in notes and the clipboard."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QUrl
from PyQt5.QtGui import QTextDocument
from attention.session_ui import TurnText
from attention.window import QApplication, application


class FormulaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.body = TurnText()
        self.addCleanup(self.body.close)

    def test_inline_block_math_and_copy(self):
        source = (
            r"能量 $E=mc^2$ 和 \(\boldsymbol{\omega}_i\)"
            "\n\n" r"\[\frac{a}{b}=\sqrt{x}\]"
            "\n\n" r"$$\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}$$"
            "\n\n" r"\begin{aligned}x&=1\\y&=\text{未知}\end{aligned}"
        )
        self.body.display(source, markdown=True)
        self.assertEqual(self.body.toPlainText().count("\ufffc"), 5)
        doc = self.body.document()
        for i in range(5):
            image = doc.resource(QTextDocument.ImageResource, QUrl(f"attention-math:{i}"))
            self.assertFalse(image.isNull())
            self.assertTrue(any(image.pixelColor(x, y).alpha() for x in range(image.width())
                                for y in range(image.height())))
        self.body.selectAll()
        self.assertEqual(self.body.createMimeDataFromSelection().text(), source.replace("\n\n", "\n"))
        second = doc.find("\ufffc", doc.find("\ufffc").position())
        self.body.setTextCursor(second)
        self.assertEqual(self.body.selected_source(), r"\(\boldsymbol{\omega}_i\)")

    def test_code_prices_and_literal_math(self):
        source = (
            "价格 $5 到 $10。\x60$x_i$\x60\n\n"
            "\x60\x60\x60python\nprint('$x_1$')\n\x60\x60\x60\n\n"
            "\x60\x60\x60math\nx^2 + y^2\n\x60\x60\x60\n\n"
            r"另有 \$8 和 $z^3$。"
        )
        self.body.display(source, markdown=True)
        text = self.body.toPlainText()
        self.assertEqual(text.count("\ufffc"), 2)
        for item in ("$5 到 $10", "$x_i$", "print('$x_1$')"):
            self.assertIn(item, text)

    def test_invalid_unsupported_and_missing_engine_preserve_tex(self):
        for source in (r"\[\frac{x}\]", r"$\notACommand{x_1}$", r"\[x", r"$\href{https://example.com}{x}$"):
            self.body.display(source, markdown=True)
            self.assertEqual(self.body.toPlainText(), source)
        with patch("attention.formulas._renderer", side_effect=ImportError):
            self.body.display(r"$unavailable_{100}$", markdown=True)
            self.assertEqual(self.body.toPlainText(), r"$unavailable_{100}$")

    def test_narrow_and_wide_views(self):
        self.body.resize(290, 240)
        self.body.show()
        self.body.display(r"\[" + "x+" * 11 + r"y\]")
        self.app.processEvents()
        def width():
            return self.body.document().find("\ufffc").charFormat().toImageFormat().width()
        small = width()
        self.body.resize(840, 240)
        self.app.processEvents()
        self.assertGreater(width(), small)
        self.body.display("没有公式", markdown=True)
        self.assertEqual(self.body.toPlainText(), "没有公式")
