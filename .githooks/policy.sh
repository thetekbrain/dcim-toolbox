# Shared checks, sourced by the hooks. POSIX sh.

agent_names='claude|anthropic|codex|openai|chatgpt|copilot|cursor|cursoragent|gemini|devin|aider|windsurf|amazon q'
agent_word="(^|[^[:alnum:]])($agent_names)([^[:alnum:]]|\$)"

fail() {
  printf 'git policy: %s\n' "$1" >&2
  exit 1
}

# check_email <email> <context>
check_email() {
  case $1 in
    *@users.noreply.github.com | noreply@github.com) ;;
    *) fail "$2 does not use a GitHub noreply address. Run: sh scripts/setup-git.sh" ;;
  esac
}

# check_identity <name> <email> <context>
check_identity() {
  check_email "$2" "$3"
  if printf '%s %s\n' "$1" "$2" | grep -Eiq "$agent_word"; then
    fail "$3 names an agent. Commits belong to the human author."
  fi
}

# check_message <context>, message on stdin
check_message() {
  if grep -Ei \
    -e "^[[:space:]]*[a-z-]+-by:.*$agent_word" \
    -e "(generated|created|written|made) (with|by) .{0,3}($agent_names)([^[:alnum:]]|\$)" \
    -e '^[[:space:]]*(claude|codex|cursor)-[a-z-]+:' >/dev/null; then
    fail "$1 contains agent attribution. Remove it."
  fi
}
