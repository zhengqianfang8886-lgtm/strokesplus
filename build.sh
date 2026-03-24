#!/bin/bash

# ⚠️ 注意：Debian 包名不能有括号和全大写字母，已微调为合法名称，否则 dpkg-deb 会报错崩溃
APP_NAME="strokesplus-linux-x11"
VERSION="1.3"

BUILD_DIR="${APP_NAME}_${VERSION}_all"

rm -rf "$BUILD_DIR"

mkdir -p "$BUILD_DIR/DEBIAN"
mkdir -p "$BUILD_DIR/usr/bin"
mkdir -p "$BUILD_DIR/opt/$APP_NAME"
mkdir -p "$BUILD_DIR/usr/share/applications"
# 🌟 1. 新增：创建系统图标存放目录
mkdir -p "$BUILD_DIR/usr/share/pixmaps"

# ===== control =====
cat <<EOF > "$BUILD_DIR/DEBIAN/control"
Package: $APP_NAME
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Depends: python3
Maintainer: User <user@email.com>
Description: Ultra-fast Mouse Gesture Engine
 一款极速鼠标手势工具（自带运行环境）
EOF

# ===== 复制程序 =====
cp main.py "$BUILD_DIR/opt/$APP_NAME/"
cp config.json "$BUILD_DIR/opt/$APP_NAME/"

# 🌟 2. 新增：判断并复制图标文件
ICON_SETTING="input-mouse" # 默认回退图标
if [ -f "strokesplus.png" ]; then
    # 复制给程序内部使用（如托盘）
    cp strokesplus.png "$BUILD_DIR/opt/$APP_NAME/"
    # 复制给系统使用（如启动器、任务栏、应用列表）
    cp strokesplus.png "$BUILD_DIR/usr/share/pixmaps/$APP_NAME.png"
    ICON_SETTING="$APP_NAME"
fi

# 🚀 关键：复制整个 venv
cp -r .venv "$BUILD_DIR/opt/$APP_NAME/venv"

# ===== 启动脚本（用 venv 运行）=====
cat <<EOF > "$BUILD_DIR/usr/bin/$APP_NAME"
#!/bin/bash
exec /opt/$APP_NAME/venv/bin/python /opt/$APP_NAME/main.py "\$@"
EOF

chmod 755 "$BUILD_DIR/usr/bin/$APP_NAME"

# ===== desktop =====
cat <<EOF > "$BUILD_DIR/usr/share/applications/$APP_NAME.desktop"
[Desktop Entry]
Name=StrokesPlus Linux
Exec=$APP_NAME
Icon=$ICON_SETTING
Terminal=false
Type=Application
Categories=Utility;
EOF

# 权限
chmod 755 "$BUILD_DIR/DEBIAN"
chmod 644 "$BUILD_DIR/DEBIAN/control"

# 打包
dpkg-deb --build "$BUILD_DIR"

rm -rf "$BUILD_DIR"

echo "✅ 打包完成"