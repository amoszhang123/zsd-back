#!/usr/bin/env bash
# 独立部署：装依赖 + 把 cnc 命令放进 PATH。服务器上直接 bash install.sh 即可。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3}"

echo "== 1/3 检查 Python =="
"$PY" - <<'PY'
import sys
print("Python", sys.version.split()[0])
if sys.version_info < (3, 8):
    raise SystemExit("需要 Python 3.8+")
PY

echo "== 2/3 安装 Python 依赖 =="
if "$PY" -m pip install --user -r "$HERE/requirements.txt"; then
  :
else
  echo "  --user 安装失败，改试虚拟环境"
  "$PY" -m venv "$HERE/.venv"
  "$HERE/.venv/bin/pip" install -r "$HERE/requirements.txt"
  PY="$HERE/.venv/bin/python"
fi

echo "== 3/3 安装 cnc 命令 =="
chmod +x "$HERE/bin/cnc" "$HERE/scripts/cnc.py"
BIN="${CNC_BIN_DIR:-$HOME/.local/bin}"
mkdir -p "$BIN"
cat > "$BIN/cnc" <<EOF
#!/usr/bin/env bash
exec "$PY" "$HERE/scripts/cnc.py" "\$@"
EOF
chmod +x "$BIN/cnc"
echo "已安装：$BIN/cnc"
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) echo "!! 把 $BIN 加进 PATH：echo 'export PATH=\"$BIN:\$PATH\"' >> ~/.bashrc" ;;
esac

echo
"$PY" "$HERE/scripts/cnc.py" doctor || true
echo
echo "完成。试跑：cd $HERE && cnc run scripts/specs/c06.py /tmp/cnc_out"
