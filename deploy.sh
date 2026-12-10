#!/bin/sh
# Publish midascode.ai: push the approved main branch to GitHub, which rebuilds the site.
#
# The founder approves a local preview (python3 scripts/preview.py) of exactly these
# changes before anything is published. This script cannot check that approval; the
# person running it must. Without it, nothing is pushed and nothing reaches the live site.
#
# What it does, in order, stopping at the first problem:
#   1. refuses unless the current branch is main and the working tree is clean
#      (git status --porcelain prints nothing: no changes and no untracked files);
#   2. refuses unless html-validate is available (HTML_VALIDATE, or on PATH), then
#      runs scripts/check.sh with no options, so it fails while any unconfirmed
#      claim (data-confirm), any invalid HTML or any other FAIL remains;
#   3. fetches origin and refuses unless main already contains everything on
#      origin/main, so the push is a plain fast-forward;
#   4. lists the commits that would be pushed (git log origin/main..main --oneline),
#      and refuses if any of them has a data-confirm claim in a page, or a name
#      from scripts/private-terms.txt in any file: a push publishes every commit;
#   5. if the push changes a page the founder must read first (/legal/, /work-with-us/,
#      /portfolio/, /infrastructure/, either bench or the shared footer in
#      _partials/footer.html), asks you to type "yes" to confirm that the founder has read
#      those pages exactly as they will be published;
#   6. asks you to type "yes" in the terminal, then runs git push origin main.
# It never runs git add, git commit, merge, rebase, reset or a forced push.
#
# Usage: ./deploy.sh   (it works on the repository it lives in, wherever it is run from)

set -eu

fail() {
    printf 'deploy.sh: %s\n' "$*" >&2
    exit 1
}

command -v git >/dev/null 2>&1 || fail "git is not installed."
cd "$(dirname -- "$0")" || fail "cannot enter the folder this script lives in."
top=$(git rev-parse --show-toplevel 2>/dev/null) || fail "this script is not inside a git repository."
cd "$top"

# 1. main, and a clean working tree
branch=$(git symbolic-ref --quiet --short HEAD) || fail "HEAD is detached. Check out main first."
[ "$branch" = "main" ] || fail "the current branch is $branch. Publish only from main."
status=$(git status --porcelain) || fail "git status failed."
if [ -n "$status" ]; then
    git status --short
    fail "the working tree is not clean (above). This script never adds or commits files: commit the approved changes, or remove the rest, first."
fi

# 2. the pre-publish check, with HTML validation
if [ -n "${HTML_VALIDATE:-}" ]; then
    [ -x "$HTML_VALIDATE" ] || fail "HTML_VALIDATE is \"$HTML_VALIDATE\", which is not executable."
else
    command -v html-validate >/dev/null 2>&1 || fail "html-validate not found. Set HTML_VALIDATE to its binary (README.md, Check) so the check validates the HTML before publishing."
fi
echo "Running scripts/check.sh ..."
sh scripts/check.sh || fail "scripts/check.sh failed. Fix every FAIL line above, then preview and get approval again."

# 3. main must contain everything already on origin/main
git remote get-url origin >/dev/null 2>&1 || fail "there is no remote called origin."
echo "Fetching origin/main ..."
git fetch --quiet origin main || fail "could not fetch origin/main. Check the connection and try again."
behind=$(git rev-list --count main..origin/main) || fail "cannot compare main with origin/main."
[ "$behind" -eq 0 ] || fail "origin/main has $behind commit(s) that main does not. Bring them into main, preview again and get approval before publishing."
ahead=$(git rev-list --count origin/main..main) || fail "cannot compare main with origin/main."
if [ "$ahead" -eq 0 ]; then
    echo "main is the same as origin/main: nothing to publish."
    exit 0
fi

# 4. what would be published
echo
echo "These $ahead commit(s) on main would be pushed to origin/main and published on midascode.ai:"
git --no-pager log origin/main..main --oneline
echo

# Every commit listed becomes public, not only the last: refuse one with a claim in a page
# (_partials/ and _og/ are never published) or with a private name in any file.
[ -f scripts/private-terms.txt ] || fail "scripts/private-terms.txt is missing (README.md, Content rules)."
terms=$(mktemp) || fail "cannot create a temporary file."
trap 'rm -f "$terms"' EXIT
grep -v -e '^[[:space:]]*$' -e '^[[:space:]]*#' scripts/private-terms.txt | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' >"$terms" || true
for c in $(git rev-list origin/main..main); do
    sha=$(git rev-parse --short "$c")
    rc=0; git grep -q -I -e 'data-confirm' "$c" -- '*.html' ':(exclude)_*' || rc=$?
    [ "$rc" -le 1 ] || fail "git grep failed on commit $sha."
    [ "$rc" -eq 1 ] || fail "commit $sha has a data-confirm claim. Squash the approved branch into one commit on main (README.md, Publish), so no claim reaches public history."
    if [ -s "$terms" ]; then
        rc=0; git grep -q -I -i -w -F -f "$terms" "$c" || rc=$?
        [ "$rc" -le 1 ] || fail "git grep failed on commit $sha."
        [ "$rc" -eq 1 ] || fail "commit $sha contains a name from scripts/private-terms.txt. Remove it from every commit before publishing."
    fi
done

# 5. and 6. typed answers, from a person at a terminal
[ -t 0 ] || fail "no terminal to confirm on. Run ./deploy.sh in a terminal and type the answer yourself."

# These pages carry the legal text and what MidasCode.AI does and doesn't do for clients, so
# the founder reads each one as it will be published: check.sh cannot tell a page that was
# read from one whose claims were answered without reading it. The footer partial carries
# the risk block on every page.
read_paths="legal/index.html work-with-us/index.html portfolio/index.html infrastructure/index.html compounding-bench/index.html diversification-bench/index.html _partials/footer.html"
# Word splitting of $read_paths is intended: one path per word.
read_rc=0; git diff --quiet origin/main main -- $read_paths || read_rc=$?
[ "$read_rc" -le 1 ] || fail "cannot compare the pages the founder reads with origin/main."
if [ "$read_rc" -eq 1 ]; then
    changed=$(git diff --name-only origin/main main -- $read_paths | tr '\n' ' ')
    printf 'These commits change pages the founder must read first: %s\nHas the founder read them exactly as they will be published? Type yes: ' "$changed"
    read -r reviewed || reviewed=""
    [ "$reviewed" = "yes" ] || fail "the founder has not read these pages. Nothing was pushed."
fi

echo "Publish only if the founder has approved a local preview of exactly these commits."
printf 'Type yes to push them to origin/main: '
read -r answer || answer=""
if [ "$answer" != "yes" ]; then
    echo "Not published."
    exit 1
fi

git push origin main
echo "Pushed. GitHub Pages now rebuilds midascode.ai from main; check the live site once the build has finished."
