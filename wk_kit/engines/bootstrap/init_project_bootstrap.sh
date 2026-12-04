#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: init_project_bootstrap.sh [--force] [--dry-run] <target-dir>

Create a minimal AGENTS-style governance scaffold from assets/files.manifest,
assets/dirs.manifest, and assets/gitignore.manifest.

Options:
  --force     Overwrite existing regular governed files (symlinks are skipped)
  --dry-run   Report planned actions without creating or modifying any files
  -h, --help  Show this help message

By default, existing files are preserved. Symlinks are never overwritten.
Existing .gitignore content is always preserved; missing patterns are appended.
EOF
}

emit() {
  local action=$1
  local target=$2
  local reason=${3:-}
  if [[ -n "$reason" ]]; then
    printf '%-9s %s (%s)\n' "$action" "$target" "$reason"
  else
    printf '%-9s %s\n' "$action" "$target"
  fi
}

force=0
dry_run=0
target_dir=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    --force)
      force=1
      shift
      ;;
    --dry-run)
      dry_run=1
      shift
      ;;
    --)
      shift
      while [[ $# -gt 0 ]]; do
        if [[ -n "$target_dir" ]]; then
          usage >&2
          exit 1
        fi
        target_dir=$1
        shift
      done
      ;;
    -*)
      usage >&2
      exit 1
      ;;
    *)
      if [[ -n "$target_dir" ]]; then
        usage >&2
        exit 1
      fi
      target_dir=$1
      shift
      ;;
  esac
done

if [[ -z "$target_dir" ]]; then
  usage >&2
  exit 1
fi

if [[ ! -d "$target_dir" ]]; then
  printf 'error target directory does not exist: %s\n' "$target_dir" >&2
  exit 1
fi

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
assets_dir=$(cd "$script_dir/../../templates/bootstrap" && pwd)

target_dir=$(cd "$target_dir" && pwd)

while IFS= read -r rel_dir || [[ -n "$rel_dir" ]]; do
  rel_dir=${rel_dir%$'\r'}
  [[ -z "$rel_dir" || "$rel_dir" == \#* ]] && continue
  if [[ $dry_run -ne 1 ]]; then
    mkdir -p "$target_dir/$rel_dir"
  fi
done < "$assets_dir/dirs.manifest"

copy_template() {
  local src=$1
  local rel=$2
  local dst="$target_dir/$rel"

  if [[ -L "$dst" ]]; then
    local link_target
    link_target=$(readlink "$dst" || printf '?')
    emit "skip" "$rel" "symlink -> $link_target"
    return
  fi

  if [[ -e "$dst" ]]; then
    if [[ $force -ne 1 ]]; then
      emit "skip" "$rel" "exists"
      return
    fi
    if [[ $dry_run -ne 1 ]]; then
      cp "$src" "$dst"
    fi
    emit "overwrite" "$rel"
    return
  fi

  if [[ $dry_run -ne 1 ]]; then
    mkdir -p "$(dirname "$dst")"
    cp "$src" "$dst"
  fi
  emit "create" "$rel"
}

governed_files=()
while IFS= read -r entry || [[ -n "$entry" ]]; do
  entry=${entry%$'\r'}
  entry="${entry#"${entry%%[![:space:]]*}"}"
  [[ -z "$entry" || "$entry" == \#* ]] && continue
  read -r src_rel dst_rel _extra <<< "$entry"
  if [[ -z "${src_rel:-}" || -z "${dst_rel:-}" ]]; then
    printf 'error invalid files.manifest line: %s\n' "$entry" >&2
    exit 1
  fi
  governed_files+=("$dst_rel")
  copy_template "$assets_dir/$src_rel" "$dst_rel"
done < "$assets_dir/files.manifest"

normalize_ignore_pattern() {
  local pattern=$1
  pattern=${pattern%$'\r'}
  pattern="${pattern#"${pattern%%[![:space:]]*}"}"
  pattern="${pattern%"${pattern##*[![:space:]]}"}"
  pattern=${pattern#/}
  pattern=${pattern%/}
  printf '%s' "$pattern"
}

has_ignore_pattern() {
  local gitignore_file=$1
  local wanted=$2
  local wanted_normalized
  local line
  local trimmed
  local normalized

  wanted_normalized=$(normalize_ignore_pattern "$wanted")
  while IFS= read -r line || [[ -n "$line" ]]; do
    line=${line%$'\r'}
    trimmed="${line#"${line%%[![:space:]]*}"}"
    [[ -z "$trimmed" || "$trimmed" == \#* ]] && continue
    normalized=$(normalize_ignore_pattern "$trimmed")
    if [[ "$normalized" == "$wanted_normalized" ]]; then
      return 0
    fi
  done < "$gitignore_file"
  return 1
}

ensure_gitignore_patterns() {
  local pattern
  local missing=()
  local gitignore_file="$target_dir/.gitignore"
  local marker="# Local agent plans and reports (managed by project-bootstrap-from-agents)"

  if [[ -L "$gitignore_file" ]]; then
    emit "warn" ".gitignore" "symlink, not modified"
    return
  fi

  while IFS= read -r pattern || [[ -n "$pattern" ]]; do
    pattern=${pattern%$'\r'}
    [[ -z "$pattern" || "$pattern" == \#* ]] && continue
    if [[ ! -f "$gitignore_file" ]] || ! has_ignore_pattern "$gitignore_file" "$pattern"; then
      missing+=("$pattern")
    fi
  done < "$assets_dir/gitignore.manifest"

  if [[ ${#missing[@]} -eq 0 ]]; then
    emit "skip" ".gitignore" "patterns present"
    return
  fi

  if [[ ! -f "$gitignore_file" ]]; then
    if [[ $dry_run -ne 1 ]]; then
      printf '%s\n' "$marker" > "$gitignore_file"
    fi
    emit "create" ".gitignore"
  else
    if [[ $dry_run -ne 1 ]]; then
      if [[ -s "$gitignore_file" ]] && [[ $(tail -c 1 "$gitignore_file" | wc -l) -eq 0 ]]; then
        printf '\n' >> "$gitignore_file"
      fi
      if ! grep -Fqx "$marker" "$gitignore_file" && ! grep -Fqx "${marker}"$'\r' "$gitignore_file"; then
        printf '\n%s\n' "$marker" >> "$gitignore_file"
      fi
    fi
    emit "update" ".gitignore"
  fi

  if [[ $dry_run -ne 1 ]]; then
    for pattern in "${missing[@]}"; do
      printf '%s\n' "$pattern" >> "$gitignore_file"
    done
  fi
}

warn_ignored_governed_files() {
  if ! command -v git >/dev/null 2>&1; then
    return
  fi
  if ! git -C "$target_dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    return
  fi

  local rel
  local check_out
  local rule_desc
  for rel in "${governed_files[@]}"; do
    if check_out=$(git -C "$target_dir" check-ignore -v --no-index -- "$rel" 2>/dev/null); then
      check_out=${check_out%%$'\n'*}
      rule_desc=${check_out%%$'\t'*}
      emit "warn" "$rel" "ignored by $rule_desc"
    fi
  done
}

ensure_gitignore_patterns
warn_ignored_governed_files

if [[ $dry_run -eq 1 ]]; then
  emit "done" "dry-run $target_dir"
else
  emit "done" "initialized $target_dir"
fi
