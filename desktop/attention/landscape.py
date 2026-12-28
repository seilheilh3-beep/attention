"""A tiny landscape for the inspector, keyed to the selected branch."""
from functools import lru_cache
from math import sin
from random import Random

from PyQt5.QtCore import Qt, QPointF, QRectF
from PyQt5.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF, QLinearGradient, QRadialGradient

from .theme import mix, tint


@lru_cache(maxsize=16)
def landscape(accent, light, surface):
    rng = Random(83)
    img = QPixmap(990, 495)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(3, 3)
    p.setPen(Qt.NoPen)
    sky = QLinearGradient(0, 0, 0, 120)
    iris = "#5260A4" if not light else "#ACB7F1"
    sky.setColorAt(0, QColor(mix(surface, iris, 0.67 if light else 0.37)))
    sky.setColorAt(0.43, QColor(mix(iris, accent, 0.37)))
    sky.setColorAt(0.91, QColor(mix("#FFDAC0", accent, 0.23)))
    sky.setColorAt(1, QColor("#FFCFAC"))
    p.fillRect(QRectF(0, 0, 330, 165), sky)

    def haze(x, y, r, color, strength):
        grad = QRadialGradient(x, y, r)
        grad.setColorAt(0, tint(color, strength))
        grad.setColorAt(1, tint(color, 0))
        p.fillRect(QRectF(x - r, y - r, 2 * r, 2 * r), grad)

    def line(x, y, X, Y, c, w):
        p.setPen(QPen(c, w, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x, y), QPointF(X, Y))
        p.setPen(Qt.NoPen)

    orb = 221
    haze(90, 58, 145, "#BE92FF", 90)
    haze(orb, 66, 110, "#FFDFB6", 155)
    haze(orb, 59, 60, "#FFF2B4", 115)
    for _ in range(88):
        x, y = rng.uniform(0, 330), rng.uniform(2, 84)
        r = rng.uniform(0.16, 0.74)
        p.setBrush(tint("#FFFFFF", rng.randint(90, 245)))
        p.drawEllipse(QPointF(x, y), r, r)
    # A handful of stars follow the same branching pattern as the canvas.
    stars = [(25, 49), (59, 34), (99, 50), (137, 36), (149, 17)]
    if not light:
        for a, b in zip(stars, stars[1:]):
            line(*a, *b, tint("#E2F6FF", 50), 0.55)
        for x, y in stars:
            haze(x, y, 7, "#DEF5FF", 110)
            p.setBrush(QColor("#EDFCFF"))
            p.drawEllipse(QPointF(x, y), 1.15, 1.15)
        for x, y in [(59, 34), (137, 36), (277, 25)]:
            line(x - 3, y, x + 3, y, tint("#FFFFFF", 205), 0.6)
            line(x, y - 4, x, y + 4, tint("#FFFFFF", 218), 0.65)
    sun = QLinearGradient(0, 38, 0, 83)
    sun.setColorAt(0, QColor("#FFFEF2"))
    sun.setColorAt(1, QColor("#FFE4BA"))
    p.setBrush(sun)
    p.drawEllipse(QPointF(orb, 60), 21, 21)
    for i in range(27):
        y = rng.uniform(59, 86)
        x = rng.uniform(0, 330)
        line(
            x,
            y,
            x + rng.uniform(8, 52),
            y - 1,
            tint("#FFF2DB", rng.randint(12, 75)),
            rng.uniform(0.4, 1.9),
        )

    def contour(points, jitter):
        trace = [points[0]]

        def rough(x, y, X, Y, amp):
            if X - x <= 1.5:
                trace.append((X, Y))
                return
            cx = (x + X) / 2
            cy = (y + Y) / 2 + rng.uniform(-1, 1) * amp
            rough(x, y, cx, cy, amp * 0.64)
            rough(cx, cy, X, Y, amp * 0.64)

        for a, b in zip(points, points[1:]):
            rough(*a, *b, jitter)
        return trace

    def fill(poly, c):
        p.setBrush(QColor(c))
        p.drawPolygon(QPolygonF([QPointF(*q) for q in poly]))

    dark = "#182541" if not light else "#475685"
    far = mix(iris, "#F7CBD2", 0.51)
    for pts, c in [
        (
            [
                (0, 81),
                (41, 77),
                (80, 87),
                (110, 74),
                (144, 89),
                (183, 71),
                (220, 94),
                (254, 76),
                (296, 84),
                (330, 69),
            ],
            far,
        ),
        (
            [
                (0, 70),
                (38, 64),
                (86, 82),
                (114, 88),
                (124, 81),
                (175, 94),
                (208, 90),
                (230, 99),
                (271, 78),
                (289, 82),
                (330, 63),
            ],
            mix(iris, accent, 0.16),
        ),
        (
            [
                (0, 68),
                (31, 81),
                (59, 75),
                (106, 99),
                (142, 91),
                (179, 105),
                (209, 100),
                (226, 107),
                (277, 89),
                (316, 90),
                (330, 79),
            ],
            mix(dark, iris, 0.62),
        ),
    ]:
        fill(contour(pts, 3) + [(330, 114), (0, 114)], c)
    # The distant waterline stays visible between foreground silhouettes.
    water = QLinearGradient(0, 109, 0, 157)
    water.setColorAt(0, QColor(mix("#FFCFAD", accent, 0.23)))
    water.setColorAt(0.25, QColor(mix(iris, accent, 0.58)))
    water.setColorAt(1, QColor(dark))
    p.fillRect(QRectF(0, 109, 330, 56), water)
    for i in range(94):
        y = rng.uniform(109, 151)
        x = orb + rng.gauss(0, 3 + (y - 109) * 0.39)
        line(
            x - rng.uniform(0, 11),
            y,
            x + rng.uniform(0, 11),
            y,
            tint("#FFF5C6", int(183 - (y - 109) * 3)),
            0.65,
        )
    for i in range(74):
        x, y = rng.uniform(0, 325), rng.uniform(109, 148)
        line(x, y, x + rng.uniform(3, 23), y, tint("#F3F6FF", 60), 0.5)

    def hill(pts, c, trees):
        ridge = contour(pts, 2.4)
        fill(ridge + [(pts[-1][0], 168), (pts[0][0], 168)], c)
        for i, (x, y) in enumerate(ridge):
            if rng.random() > 0.60:
                continue
            h = trees * rng.uniform(0.23, 1.1) * (0.32 + 0.68 * abs(2 * x / 330 - 1))
            if h < 1:
                continue
            for j in range(3):
                w = h * (0.083 + j * 0.028)
                fill(
                    [
                        (x, y - h + j * h * 0.22),
                        (x - w, y - h * 0.55 + j * h * 0.35),
                        (x + w, y - h * 0.55 + j * h * 0.35),
                    ],
                    c,
                )

    hill(
        [(0, 77), (50, 93), (93, 105), (157, 116), (184, 123), (201, 144)],
        mix(dark, iris, 0.34),
        10,
    )
    hill([(226, 151), (247, 120), (286, 108), (324, 86), (330, 84)], mix(dark, iris, 0.26), 10)
    hill(
        [
            (0, 102),
            (49, 114),
            (73, 112),
            (105, 125),
            (178, 133),
            (219, 153),
            (251, 145),
            (297, 126),
            (330, 115),
        ],
        dark,
        20,
    )
    hill(
        [
            (0, 124),
            (12, 114),
            (61, 133),
            (144, 151),
            (186, 154),
            (210, 166),
            (254, 153),
            (292, 141),
            (330, 121),
        ],
        "#3D4A75" if light else surface,
        34,
    )
    fade = QLinearGradient(0, 114 if light else 139, 0, 165)
    fade.setColorAt(0, tint(surface, 0))
    fade.setColorAt(1, QColor(surface))
    p.fillRect(QRectF(0, 0, 330, 165), fade)
    p.end()
    return img
