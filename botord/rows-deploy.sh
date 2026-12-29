#!/usr/bin/env bash
# BotRows 网页包部署草稿（阶段 1）。只换网页包，不重编、不重启 BotOrd。
#   rows-deploy.sh install <发布标签>   从 GOXF/BotOrd Releases 拉 botrows-web-<sha7>.tar.gz，校验 sha256，
#                                        解到 <WEB_ROOT>/botrows-<sha7>，把 <WEB_ROOT>/current 软链切过去
#   rows-deploy.sh rollback [sha7]      软链切回上一版（或指定版本）
#   rows-deploy.sh status               显示 current 指向与已有版本
# WEB_ROOT 必填（环境变量）；BotOrd 服务的 BOTORD_WEB_DIR 指向 <WEB_ROOT>/current，每次请求都重新解析软链。
# 公开仓库的发布附件不需要令牌；本脚本不读、不写任何凭据。
set -euo pipefail
REPO=${REPO:-GOXF/BotOrd}
: "${WEB_ROOT:?需要设置 WEB_ROOT（网页包根目录）}"
api() { curl -fsSL -H 'Accept: application/vnd.github+json' "https://api.github.com/repos/$REPO/$1"; }
switch() { # 原子切换 current，并记下上一版
  local target=$1 old
  [ -f "$WEB_ROOT/$target/index.html" ] || { echo "没有 $WEB_ROOT/$target/index.html，不切换" >&2; exit 1; }
  old=$(readlink "$WEB_ROOT/current" 2>/dev/null || true)
  ln -sfn "$target" "$WEB_ROOT/current.new"
  mv -T "$WEB_ROOT/current.new" "$WEB_ROOT/current"
  [ -n "$old" ] && [ "$old" != "$target" ] && echo "$old" > "$WEB_ROOT/previous"
  echo "current -> $target（上一版：${old:-无}）"
}
case "${1:-}" in
install)
  tag=${2:?用法：rows-deploy.sh install <发布标签>}
  mkdir -p "$WEB_ROOT"
  rel=$(api "releases/tags/$tag")
  url=$(jq -r '.assets[] | select(.name|test("^botrows-web-[0-9a-f]{7}\\.tar\\.gz$")) | .browser_download_url' <<<"$rel" | head -1)
  [ -n "$url" ] || { echo "发布 $tag 里没有 botrows-web-<sha7>.tar.gz" >&2; exit 1; }
  name=${url##*/}; sha7=${name#botrows-web-}; sha7=${sha7%.tar.gz}
  dest="botrows-$sha7"
  [ -e "$WEB_ROOT/$dest" ] && { echo "$dest 已存在，直接切换"; switch "$dest"; exit 0; }
  tmp=$(mktemp -d "$WEB_ROOT/.incoming.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
  curl -fsSL -o "$tmp/$name" "$url"
  curl -fsSL -o "$tmp/$name.sha256" "$url.sha256"
  want=$(awk '{print $1; exit}' "$tmp/$name.sha256")
  have=$(sha256sum "$tmp/$name" | awk '{print $1}')
  [ "$want" = "$have" ] || { echo "sha256 不符：期望 $want，实际 $have" >&2; exit 1; }
  # 只接受相对路径的普通文件和目录，不接受链接、绝对路径或 ..
  if tar -tvzf "$tmp/$name" | awk '{print substr($1,1,1)}' | grep -qv '^[-d]$' \
     || tar -tzf "$tmp/$name" | grep -qE '(^/|(^|/)\.\.(/|$))'; then
    echo "包里有链接、绝对路径或 ..，拒绝" >&2; exit 1
  fi
  mkdir "$tmp/out"
  tar -xzf "$tmp/$name" -C "$tmp/out" --no-same-owner --no-same-permissions
  [ -f "$tmp/out/index.html" ] || { echo "包根目录没有 index.html" >&2; exit 1; }
  chmod -R u=rwX,go=rX "$tmp/out"
  mv "$tmp/out" "$WEB_ROOT/$dest"
  switch "$dest"
  ;;
rollback)
  target=${2:+botrows-$2}
  target=${target:-$(cat "$WEB_ROOT/previous" 2>/dev/null || true)}
  [ -n "$target" ] || { echo "没有记录上一版，请指定 sha7" >&2; exit 1; }
  switch "$target"
  ;;
status)
  echo "current -> $(readlink "$WEB_ROOT/current" 2>/dev/null || echo 无)"
  echo "previous: $(cat "$WEB_ROOT/previous" 2>/dev/null || echo 无)"
  ls -1d "$WEB_ROOT"/botrows-* 2>/dev/null || true
  ;;
*) sed -n '2,8p' "$0"; exit 2 ;;
esac
