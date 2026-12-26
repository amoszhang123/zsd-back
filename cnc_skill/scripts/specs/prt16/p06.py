# -*- coding: utf-8 -*-
"""TMC6000SDT-76M-C01-001-003-A ┴бощ2 — 由 NX .prt(xtopen→STEP) 几何自动生成的表驱动初稿（prt_build.make_board）"""
import json, os
from prt_build import make_board

_d = json.load(open(os.path.join(os.path.dirname(__file__), "06.json")))
SPEC = make_board(_d)
