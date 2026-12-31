@AGENTS.md

# fleet-audit: notes for Claude Code

- **The pre-push hook.** `.claude/settings.json` runs `hooks/prepush_scrub_hook.py` before every Bash command. On a
  `git push` it scrubs what the push sends with the patterns file in `$FLEET_AUDIT_PATTERNS` (keep it outside every
  repository; the fallback is `.fleet-audit/scrub-patterns.txt`, which git ignores) and blocks the push on a match,
  naming the pattern number and the file or the commit. It reads the session folder's repository and the one that the
  command names (`cd`, `-C`, `--git-dir`): the tree at HEAD and at every branch or tag that the push names, and the
  lines, file names and message of each commit that this remote does not have yet, without the lines that say who signed
  it. So a new commit that takes the text out does not open the push: make the old one again without it. With no patterns file it lets the push through. A push
  that passes is not proof of a clean repository: the hook does not read lock files, binary files, the message of a tag or
  a commit that this remote already has, and it does not see a push that a script, an alias or `gh` runs. Of a push through `xargs` it reads HEAD only.
  When a shell variable holds the branch name it reads every branch and tag. The plugin ships the same hook in
  `hooks/hooks.json`, but not the two guards in `.claude/hooks/`.
- **The MCP server.** `.mcp.json` runs the server from GitHub through `uvx`. To try your local changes, start Claude
  Code with `claude --mcp-config .mcp.dev.json`, which runs it from `src/`.
- **Sub-agents.** Hand an audit to `readiness-auditor` (it changes nothing) and agreed fixes to `surface-fixer`.
- **Before you finish:** run every command under "Verify a change" in AGENTS.md. A person reviews every change
  before it is merged (CONTRIBUTING.md), so push a branch, not main.
