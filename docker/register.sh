#!/bin/sh
# Add senaite.inhouse to the Python path of the scripts buildout generated
set -eu
HOME_DIR=/home/senaite/senaitelims
SRC=$HOME_DIR/src/senaite.inhouse/src

(cd "$HOME_DIR/src/senaite.inhouse" && python setup.py -q egg_info)

FILES=$(grep -lIF "'$HOME_DIR/src/senaite.lims/src'," "$HOME_DIR"/bin/* "$HOME_DIR"/parts/instance/bin/*)
for f in $FILES; do
    sed -i "s|^\( *\)'$HOME_DIR/src/senaite.lims/src',|\1'$SRC',\n&|" "$f"
done
grep -qF "'$SRC'," "$HOME_DIR/bin/instance"
grep -qF "'$SRC'," "$HOME_DIR/parts/instance/bin/interpreter"
