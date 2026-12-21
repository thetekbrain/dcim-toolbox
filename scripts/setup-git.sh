#!/bin/sh
# Enable the repository hooks and a GitHub noreply address for this clone.
# Usage: sh scripts/setup-git.sh [noreply-address]
set -eu
cd "$(dirname "$0")/.."

if [ "$#" -gt 0 ]; then
  email=$1
else
  email=$(gh api user --jq '"\(.id)+\(.login)@users.noreply.github.com"') || {
    echo 'Sign in with gh or pass your noreply address from GitHub > Settings > Emails.' >&2
    exit 1
  }
fi

case $email in
  ?*@users.noreply.github.com) ;;
  *) echo 'Expected an address ending in @users.noreply.github.com.' >&2; exit 1 ;;
esac

git config --local core.hooksPath .githooks
git config --local user.email "$email"
echo "Hooks enabled. Commits in this clone use $email"
