# -*- coding: utf-8 -*-
"""NX .prt → STEP 转换（依赖 pip install xtopen，纯 Python 解析 SPLMSSTR/内嵌 Parasolid）。

用法：
    python3 prt_import.py <in.prt> <out.step> [--stream N] [--list]

注意（2026-12-22 实测 12.16 批 14 件）：
  * 一个 NX .prt 的 XT 流/实体不止一个：成品体、毛坯盒、布尔工具体（负体）、重复件都会
    作为独立 body 出现；--stream 只选序号，**不代表一定是成品**。
  * 必须先 `--list` 看各 stream 的面数/体积/包围盒，结合图纸/视图/标准单尺寸挑出成品体：
    （a）bbox 与工件尺寸一致且含全部孔/台阶/槽特征 → 直接选；
    （b）stock 盒 + 多块单元体（03/04）→ stock 是毛坯，单元体按 pitch 排布组成成品；
    （c）一板多件（02）→ 取全部成品子体按 stock 坐标组成；
    （d）只有 stock 盒 + 布尔负体 → FreeCAD stock.cut(负体) 求差后校验；
    禁止默认 stream0，最终体积/bbox 必须与图纸/标准单一致（详见 references/spec-reference.md）。
  * xtopen 导出的 STEP 属性里可能带中文（如“六角头螺栓”），STEP 写入只接受 ASCII，
    这里统一把非 ASCII 字符替换为 '?'。
"""
import os
import sys


def convert(prt_path, step_path, stream=None):
    import xtopen
    data = open(prt_path, 'rb').read()
    n = None
    try:
        n = len(xtopen.extract_prt(data).streams)
    except Exception:
        pass
    pr = xtopen.parse_prt(data, stream_index=stream)
    txt = xtopen.dumps_step(pr, schema='AP214', units='mm',
                            name='P' + os.path.splitext(os.path.basename(step_path))[0][:20])
    txt = ''.join(ch if ord(ch) < 128 else '?' for ch in txt)
    with open(step_path, 'w') as fh:
        fh.write(txt)
    return n, len(txt)


def main():
    a = sys.argv[1:]
    if len(a) < 2 or '--list' in a:
        if len(a) < 1:
            print(__doc__)
            sys.exit(1)
        import xtopen
        data = open(a[0], 'rb').read()
        arcs = xtopen.extract_prt(data)
        print('streams:', len(arcs.streams))
        for k, s in enumerate(arcs.streams):
            print(k, getattr(s, 'kind', '?'), 'faces', getattr(s, 'face_count', '?'),
                  'bodies', getattr(s, 'body_count', '?'), 'schema', getattr(s, 'schema_name', '?'))
        return
    inp, out = a[0], a[1]
    stream = int(a[a.index('--stream') + 1]) if '--stream' in a else 0
    n, ln = convert(inp, out, stream)
    print('prt→step stream %s (%s streams) %d bytes → %s' % (stream, n, ln, out))


if __name__ == '__main__':
    main()
