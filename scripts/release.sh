#!/usr/bin/env bash
# Commit current changes, push main, tag the version from Cargo.toml, and watch the release workflow.
set -euo pipefail

usage() {
    cat <<'HELP'
Usage: scripts/release.sh [OPTIONS]

Commits all current changes as "Release v<version>", pushes main, creates and
pushes the matching Git tag, and watches the GitHub Actions release workflow.
The version and tag come from Cargo.toml; RELEASE_NOTES.md supplies the release notes.

Options:
  -y, --yes       Skip the confirmation prompt
      --no-watch  Push the tag but do not wait for the workflow run
  -h, --help      Show this help

Requirements: git, GitHub CLI (authenticated with gh auth login), a clean or
reviewable working tree on main, and an accessible origin remote.
HELP
}

die() {
    printf 'release: %s\n' "$*" >&2
    exit 1
}

assume_yes=false
watch=true
while [ "$#" -gt 0 ]; do
    case "$1" in
        -y|--yes) assume_yes=true ;;
        --no-watch) watch=false ;;
        -h|--help) usage; exit 0 ;;
        *) die "unknown option: $1 (use --help)" ;;
    esac
    shift
done

script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$script_dir/.."
[ -f Cargo.toml ] && [ -f RELEASE_NOTES.md ] && [ -f .github/workflows/release.yml ] || \
    die "run this from an ffcompress checkout"
[ -s RELEASE_NOTES.md ] || die "RELEASE_NOTES.md is missing or empty"
command -v git >/dev/null 2>&1 || die "git is required"
[ -s .github/workflows/release.yml ] || die "release workflow is missing or empty"
command -v gh >/dev/null 2>&1 || die "GitHub CLI (gh) is required"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "not inside a Git repository"

version=$(awk -F'"' '
    /^[[:space:]]*\[/ { in_package = ($0 ~ /^[[:space:]]*\[package\][[:space:]]*$/); next }
    in_package && /^[[:space:]]*version[[:space:]]*=/ { print $2; exit }
' Cargo.toml)
[ -n "$version" ] || die "could not read package.version from Cargo.toml"
printf '%s\n' "$version" | LC_ALL=C grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$' || \
    die "Cargo.toml version is not a valid release version: $version"
tag="v$version"

branch=$(git symbolic-ref --quiet --short HEAD) || die "HEAD is detached; check out main first"
[ "$branch" = main ] || die "release from main, not $branch"
git remote get-url origin >/dev/null 2>&1 || die "no origin remote is configured"

gh auth status >/dev/null 2>&1 || die "GitHub CLI is not authenticated; run: gh auth login"
gh repo view >/dev/null 2>&1 || die "GitHub CLI cannot access the origin repository"

git fetch --quiet origin main || die "could not fetch origin/main"
if ! git merge-base --is-ancestor origin/main HEAD; then
    die "local main is behind or diverged from origin/main; integrate origin/main before releasing"
fi
if git rev-parse -q --verify "refs/tags/$tag" >/dev/null; then
    die "local tag $tag already exists"
fi
if [ -n "$(git ls-remote --tags origin "refs/tags/$tag")" ]; then
    die "remote tag $tag already exists"
fi
if gh release view "$tag" --json isDraft --jq .isDraft >/dev/null 2>&1; then
    die "GitHub Release $tag already exists; publish a new version instead"
fi
if [ -n "$(git status --porcelain)" ]; then
    printf 'Changes to include in Release %s:\n' "$tag"
    git status --short
    if [ "$assume_yes" != true ]; then
        printf 'Commit all changes and release %s? [y/N] ' "$tag"
        IFS= read -r answer || answer=
        case "$answer" in y|Y|yes|YES) ;; *) echo "Aborted."; exit 1 ;; esac
    fi
else
    if [ "$assume_yes" != true ]; then
        printf 'Push %s at %s and release? [y/N] ' "$(git rev-parse --short HEAD)" "$tag"
        IFS= read -r answer || answer=
        case "$answer" in y|Y|yes|YES) ;; *) echo "Aborted."; exit 1 ;; esac
    fi
fi

if [ -n "$(git status --porcelain)" ]; then
    git add -A
    git commit -m "Release $tag"
fi
[ -z "$(git status --porcelain)" ] || die "working tree is still dirty after committing; commit or clean it before releasing"
git ls-files --error-unmatch RELEASE_NOTES.md >/dev/null 2>&1 || die "RELEASE_NOTES.md must be tracked before releasing"
git ls-files --error-unmatch .github/workflows/release.yml >/dev/null 2>&1 || die "the release workflow must be tracked"

sha=$(git rev-parse HEAD)
git tag -a "$tag" -m "ffcompress $tag"
echo "Pushing main and $tag..."
if ! git push --atomic origin main "refs/tags/$tag"; then
    git tag -d "$tag" >/dev/null
    die "push failed; removed local tag $tag. No release workflow was started."
fi

if [ "$watch" != true ]; then
    echo "Pushed $tag. Workflow runs: gh run list --workflow=release.yml"
    exit 0
fi

echo "Waiting for the release workflow run..."
run_id=
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do
    run_id=$(gh run list --workflow=release.yml --event push --commit "$sha" --limit 1 \
        --json databaseId --jq '.[0].databaseId // empty' 2>/dev/null || true)
    if [ -n "$run_id" ] && [ "$run_id" != null ]; then
        break
    fi
    sleep 2
done
[ -n "$run_id" ] && [ "$run_id" != null ] || die "workflow run did not appear; check: gh run list --workflow=release.yml"

echo "Watching release workflow run $run_id..."
if ! gh run watch "$run_id" --exit-status --compact; then
    gh run view "$run_id" --log-failed >&2 || true
    die "release workflow failed (run $run_id)"
fi
echo "Release $tag workflow completed successfully."
