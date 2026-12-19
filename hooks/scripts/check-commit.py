#!/usr/bin/env python3
"""Commit checks for agent hooks; exit 2 sends stderr back to the agent.

pre  (PreToolUse on Bash): block `git commit` when screenshots/videos are staged.
post (PostToolUse on Bash): after `git commit`, require this agent's co-author trailer, exactly once.
Rules come from ~/.config/agent-commit/instructions.md and the global AGENTS.md (evidence stays out of git).
"""
import json, os, re, shlex, subprocess, sys, time

MEDIA = re.compile(r"\.(png|jpe?g|gif|webp|bmp|mp4|webm|mov|mkv|avi)$", re.I)
TRAILERS = {
    "claude": "Co-authored-by: Claude Code <noreply@anthropic.com>",
    "codex": "Co-authored-by: Codex <noreply@openai.com>",
}
COMMIT = re.compile(r"(^|[;&|(\s])git(\s+-C\s+\S+)?\s+commit\b")


def repo_dir(cmd, cwd):
    # shortcut: only understands a leading `cd X &&` or `git -C X`; other shapes fall back to cwd.
    m = re.search(r"git\s+-C\s+(\S+)", cmd) or re.match(r"\s*cd\s+(\S+)\s*&&", cmd)
    path = os.path.expanduser(shlex.split(m.group(1))[0]) if m else ""
    return os.path.join(cwd, path) if path else cwd


def git(d, *args):
    r = subprocess.run(["git", "-C", d, *args], capture_output=True, text=True, timeout=5)
    return r.stdout if r.returncode == 0 else None


def check_pre(cmd, d):
    if os.environ.get("ALLOW_MEDIA_COMMIT") == "1" or "ALLOW_MEDIA_COMMIT=1" in cmd:
        return None
    staged = git(d, "diff", "--cached", "--name-only", "--diff-filter=AM") or ""
    media = [f for f in staged.splitlines() if MEDIA.search(f)]
    if media:
        return ("Staged screenshots/videos: " + ", ".join(media) + ". Evidence goes to the PR/issue "
                "as an attachment, not into git: `git restore --staged <file>` and attach it instead. "
                "If it is a real project asset (icon, docs image), rerun the commit prefixed with ALLOW_MEDIA_COMMIT=1.")
    return None


def check_post(cmd, d, agent):
    want = TRAILERS[agent]
    out = git(d, "log", "-1", "--format=%ct%n%B")
    if out is None:
        return None
    ct, _, body = out.partition("\n")
    # `git commit` may only appear as text (a prompt, a grep); a HEAD this old wasn't made by this command.
    if time.time() - int(ct) > 120:
        return None
    n = sum(1 for line in body.splitlines() if line.strip().lower() == want.lower())
    if n != 1:
        return (f"Last commit has {n} `{want}` trailer(s); it needs exactly one. "
                "Fix it with `git commit --amend` (keep other trailers), then check `git show -s --format=%B HEAD`.")
    return None


def main():
    mode, agent = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "claude")
    data = json.load(sys.stdin)
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if not COMMIT.search(cmd):
        return 0
    d = repo_dir(cmd, data.get("cwd") or os.getcwd())
    resp = data.get("tool_response")  # Codex sends the output as a plain string, with no exit code
    if mode == "post" and isinstance(resp, dict) and resp.get("exit_code", 0) not in (0, None):
        return 0
    msg = check_pre(cmd, d) if mode == "pre" else check_post(cmd, d, agent)
    if msg:
        print(msg, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # a broken check must never block the agent's work
