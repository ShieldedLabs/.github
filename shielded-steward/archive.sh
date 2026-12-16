#!/usr/bin/env bash
# Use an independent index for the report archive. Never check out remote data.
set -euo pipefail

branch=shielded-steward-reports
folder=shielded-steward/reports
out=${2:?Missing staging directory}
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
tip=$(git ls-remote --heads origin "refs/heads/$branch" | cut -f1)
if [[ -n "$tip" ]]; then
  git fetch --no-tags --depth=1 origin "refs/heads/$branch"
  [[ $(git rev-parse FETCH_HEAD) == "$tip" ]] || exit 1
fi

case "$1" in
  collect)
    mkdir -p "$out"
    if [[ -n "$tip" ]]; then
      git show "$tip:$folder/state.json" > "$temp/state.json"
    else
      # The reviewed first snapshot is the starting point for a new archive.
      cp "$folder/state.json" "$temp/state.json"
      cp "$folder/"????-??-??.md "$folder/state.json" "$out/"
    fi
    python3 -B shielded-steward/steward.py --output "$out" --previous "$temp/state.json"
    if [[ -f "$out/state.json" ]]; then
      echo "$tip" > "$out/base"
    fi
    ;;
  publish)
    [[ "$tip" == "$(cat "$out/base")" ]] || { echo "Archive changed during collection"; exit 1; }
    export GIT_INDEX_FILE="$temp/index"
    set --
    if [[ -n "$tip" ]]; then
      git read-tree "$tip"
      set -- -p "$tip"
    else
      git read-tree --empty
    fi
    for file in "$out/"????-??-??.md "$out/state.json"; do
      name=$(basename "$file")
      [[ "$name" == state.json || "$name" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}\.md$ ]]
      [[ -s "$file" && ! -L "$file" ]]
      if [[ -n "$tip" && "$name" != state.json ]] && git cat-file -e "$tip:$folder/$name" 2>/dev/null; then
        echo "Refusing to replace an archived report"
        exit 1
      fi
      git update-index --add --cacheinfo "100644,$(git hash-object -w "$file"),$folder/$name"
    done
    commit=$(git -c user.name='github-actions[bot]' \
      -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
      commit-tree "$(git write-tree)" "$@" -m 'Record weekly public repository checks')
    git push origin "$commit:refs/heads/$branch"
    ;;
  *) exit 2 ;;
esac
