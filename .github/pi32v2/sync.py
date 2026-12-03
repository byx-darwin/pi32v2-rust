import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path


FORK = "byx-darwin/pi32v2-rust"
COMMUNITY = "jvitkauskas/pi32v2-rust"
RUST = "rust-lang/rust"
DEFAULT = "pi32v2"


def request(path, method="GET", body=None):
    command = ["gh", "api", "--method", method, path]
    if body is not None:
        command.extend(["--input", "-"])
    result = subprocess.run(command, input=json.dumps(body) if body is not None else None,
                            stdout=subprocess.PIPE, text=True, check=True)
    return json.loads(result.stdout) if result.stdout.strip() else None


class Fork:
    def head(self, branch):
        return request(f"repos/{FORK}/git/ref/heads/{branch}")["object"]["sha"]

    def contains(self, descendant, ancestor):
        comparison = request(f"repos/{FORK}/compare/{ancestor}...{descendant}?per_page=1&page=2")
        return comparison["status"] in ("identical", "ahead")

    def version(self, sha):
        content = request(f"repos/{FORK}/contents/src/version?ref={sha}")["content"]
        return base64.b64decode(content).decode().strip()

    def create(self, branch, sha):
        request(f"repos/{FORK}/git/refs", "POST", {"ref": f"refs/heads/{branch}", "sha": sha})

    def merge(self, branch, sha):
        request(f"repos/{FORK}/merges", "POST", {"base": branch, "head": sha})

    def remove(self, branch):
        if not re.fullmatch(r"fork-sync/\d+-\d+", branch):
            raise ValueError(f"Unexpected temporary branch: {branch}")
        matches = request(f"repos/{FORK}/git/matching-refs/heads/{branch}")
        if any(ref["ref"] == f"refs/heads/{branch}" for ref in matches):
            request(f"repos/{FORK}/git/refs/heads/{branch}", "DELETE")

    def advance(self, branch, sha):
        request(f"repos/{FORK}/git/refs/heads/{branch}", "PATCH", {"sha": sha, "force": False})


def prepare(api, base, port, stable, version, branch):
    missing = [sha for sha in dict.fromkeys((port, stable)) if not api.contains(base, sha)]
    if missing:
        api.create(branch, base)
    try:
        for sha in missing:
            print(f"Merging {sha} into {branch}", flush=True)
            api.merge(branch, sha)
        candidate = api.head(branch) if missing else base
        actual = api.version(candidate)
        if actual != version:
            raise RuntimeError(f"Candidate src/version is {actual}, expected Rust {version}")
        return candidate
    except Exception:
        if missing:
            api.remove(branch)
        raise


def promote(api, base, tested):
    current = api.head(DEFAULT)
    if current == tested:
        return
    if current != base:
        raise RuntimeError(f"{DEFAULT} moved from {base} to {current}; rerun with the new base")
    api.advance(DEFAULT, tested)


def report(message):
    print(message, flush=True)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as summary:
        print(message, file=summary)


def main():
    api = Fork()
    phase = sys.argv[1]
    if phase == "promote":
        promote(api, os.environ["BASE_SHA"], os.environ["TESTED_SHA"])
        report(f"Verified and promoted `{os.environ['TESTED_SHA']}` to `{DEFAULT}`.")
        return
    if phase == "clean":
        api.remove(os.environ["SCRATCH_BRANCH"])
        return
    if phase != "prepare":
        raise ValueError(phase)
    base = api.head(DEFAULT)
    if base != os.environ["GITHUB_SHA"]:
        raise RuntimeError(f"{DEFAULT} advanced before the run started; rerun on its latest commit")
    port = request(f"repos/{COMMUNITY}/git/ref/heads/{DEFAULT}")["object"]["sha"]
    release = request(f"repos/{RUST}/releases/latest")
    version = release["tag_name"]
    if release["draft"] or release["prerelease"] or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError(f"Unexpected stable release tag: {version!r}")
    stable = request(f"repos/{RUST}/commits/{version}?per_page=1")["sha"]
    branch = f"fork-sync/{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    report(f"Fork `{base}` · Community `{port}` · Rust {version} `{stable}`")
    candidate = prepare(api, base, port, stable, version, branch)
    changed = candidate != base
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        for key, value in {"base": base, "candidate": candidate, "version": version,
                           "branch": branch if changed else ""}.items():
            print(f"{key}={value}", file=output)
    report(f"Testing candidate `{candidate}`." if changed else "Both upstream commits are already included.")


if __name__ == "__main__":
    main()
