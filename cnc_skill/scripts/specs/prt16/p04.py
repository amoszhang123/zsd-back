# -*- coding: utf-8 -*-
"""TMC6000SD-76M-A07-006-A 辅助支撑块2 — 由 NX .prt(xtopen→STEP) 几何自动生成的表驱动初稿（prt_build.make_board）"""
import json, os
from prt_build import make_board

_d = json.load(open(os.path.join(os.path.dirname(__file__), "04v2.json")))
SPEC = make_board(_d)
