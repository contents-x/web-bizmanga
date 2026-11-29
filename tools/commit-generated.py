#!/usr/bin/env python3
"""Commit only declared generated paths, and retry a normal push after rebasing.

For GitHub Actions only; concurrent generator workflows share one concurrency
group. A conflicting human edit fails the job for review rather than overwriting it.
"""
import argparse
import os
import subprocess
import time

# push をやり直すまでの待ち時間（秒）。間を置かずに3回続けると、GitHub 側の数秒の一時エラー
# （2026-11-05 の "remote rejected (fatal error in commit_refs_rules)" は約3秒）で3回とも失敗し、
# その夜の生成物が丸1日公開されなかった
PUSH_RETRY_DELAYS = (10, 30)


def git(*args, check=True):
    return subprocess.run(["git", *args], check=check)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--message", required=True)
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        parser.error("This publishing command is restricted to GitHub Actions")
    branch = os.environ["GITHUB_REF_NAME"]
    git("check-ref-format", "--branch", branch)
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    git("add", "--", *args.paths)
    diff = git("diff", "--cached", "--quiet", check=False)
    if diff.returncode == 0:
        print("No generated changes to commit.")
        return
    if diff.returncode != 1:
        raise RuntimeError("Could not inspect staged changes")
    git("commit", "-m", args.message)
    for attempt in range(len(PUSH_RETRY_DELAYS) + 1):
        if attempt:
            time.sleep(PUSH_RETRY_DELAYS[attempt - 1])
        git("fetch", "origin", branch)
        git("rebase", "FETCH_HEAD")
        if git("push", "origin", f"HEAD:refs/heads/{branch}", check=False).returncode == 0:
            return
    raise RuntimeError(f"Push failed after {len(PUSH_RETRY_DELAYS) + 1} attempts")


if __name__ == "__main__":
    main()
